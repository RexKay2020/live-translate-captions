"""Desktop interface: a small control window plus an always-on-top caption bar."""

from __future__ import annotations

import logging
import os
import queue
import sys
import threading
import time
import tkinter as tk
from collections import deque
from tkinter import filedialog, messagebox, ttk

from . import __version__
from . import languages as L
from .audio import list_devices
from .engine import Engine, config_from_settings
from .models import ASR_MODELS, AUTO_ASR_LABEL, data_dir
from .pipeline import Caption
from .settings import Settings
from .subtitles import to_srt

log = logging.getLogger(__name__)

IS_WIN = sys.platform == "win32"
IS_MAC = sys.platform == "darwin"
APP_TITLE = "Live Translate Captions"
OVERLAY_TITLE = "Live Translate Captions - caption bar"
UI_FONT = "Helvetica Neue" if IS_MAC else "Segoe UI"


def _fs(size: int) -> int:
    """Tk on a Mac draws point sizes smaller than Windows does; keep the text readable."""
    return size + 3 if IS_MAC else size


# --------------------------------------------------------------------------- Windows helpers
def enable_dpi_awareness():
    if IS_WIN:
        try:
            import ctypes

            ctypes.windll.shcore.SetProcessDpiAwareness(1)
        except Exception:
            pass


def _ns_window(win: tk.Toplevel, title: str):
    """The macOS window (NSWindow) behind a Tk window, found by its title."""
    try:
        from AppKit import NSApp

        app = NSApp()
        for w in list(app.windows() if app is not None else []):
            if str(w.title()) == title:
                return w
    except Exception as e:
        log.warning("Could not reach the Mac window: %s", e)
    return None


def mac_float_window(win: tk.Toplevel, title: str) -> bool:
    """Keep the caption bar above every other window on a Mac, also over full-screen videos,
    on every desktop (Space), without taking the keyboard away from the video player."""
    w = _ns_window(win, title)
    if w is None:
        return False
    try:
        import AppKit

        level = getattr(AppKit, "NSStatusWindowLevel", 25)
        w.setLevel_(level)
        behaviour = (getattr(AppKit, "NSWindowCollectionBehaviorCanJoinAllSpaces", 1)
                     | getattr(AppKit, "NSWindowCollectionBehaviorFullScreenAuxiliary", 256)
                     | getattr(AppKit, "NSWindowCollectionBehaviorStationary", 16)
                     | getattr(AppKit, "NSWindowCollectionBehaviorIgnoresCycle", 64))
        w.setCollectionBehavior_(behaviour)
        w.setHidesOnDeactivate_(False)
        w.setCanHide_(False)
        return True
    except Exception as e:
        log.warning("Could not float the caption bar: %s", e)
        return False


def set_click_through(win: tk.Toplevel, enabled: bool) -> bool:
    """Let mouse clicks pass through the caption bar to the video underneath (Windows and Mac)."""
    if IS_MAC:
        w = _ns_window(win, OVERLAY_TITLE)
        if w is None:
            return False
        try:
            w.setIgnoresMouseEvents_(bool(enabled))
            return True
        except Exception as e:
            log.warning("click-through failed: %s", e)
            return False
    if not IS_WIN:
        return False
    try:
        import ctypes

        user32 = ctypes.windll.user32
        hwnd = user32.GetParent(win.winfo_id()) or win.winfo_id()
        GWL_EXSTYLE = -20
        WS_EX_LAYERED, WS_EX_TRANSPARENT, WS_EX_TOOLWINDOW = 0x80000, 0x20, 0x80
        style = user32.GetWindowLongW(hwnd, GWL_EXSTYLE) | WS_EX_LAYERED | WS_EX_TOOLWINDOW
        style = (style | WS_EX_TRANSPARENT) if enabled else (style & ~WS_EX_TRANSPARENT)
        user32.SetWindowLongW(hwnd, GWL_EXSTYLE, style)
        win.attributes("-alpha", win.attributes("-alpha"))
        return True
    except Exception as e:
        log.warning("click-through failed: %s", e)
        return False


# --------------------------------------------------------------------------- caption bar
class CaptionOverlay(tk.Toplevel):
    BG = "#101010"
    DEFAULT_WIDTH = 0.8   # of the screen
    MIN_W = 320
    EDGE = 10             # px: grab the left or right edge to make the bar wider or narrower

    def __init__(self, master, settings: Settings):
        super().__init__(master)
        self.s = settings
        self.title(OVERLAY_TITLE)
        self.overrideredirect(True)
        self.attributes("-topmost", True)
        self.configure(bg=self.BG)
        self.apply_opacity()
        sw, sh = self.winfo_screenwidth(), self.winfo_screenheight()
        # 0 = not set yet: most of the screen's width, so long lines fit on one row
        w = self.s.overlay_w if self.s.overlay_w > 0 else int(sw * self.DEFAULT_WIDTH)
        w = max(self.MIN_W, min(w, sw))
        h = self.s.overlay_h
        x = self.s.overlay_x if self.s.overlay_x >= 0 else (sw - w) // 2
        y = self.s.overlay_y if self.s.overlay_y >= 0 else sh - h - 90
        x = min(max(0, x), sw - 100)
        y = min(max(0, y), sh - 60)
        self.geometry(f"{w}x{h}+{x}+{y}")

        self.body = tk.Frame(self, bg=self.BG)
        self.body.pack(fill="both", expand=True, padx=14, pady=(8, 4))
        self.body.pack_propagate(False)
        self.text = tk.Label(self.body, bg=self.BG, fg=self.s.text_color, justify="center",
                             anchor="s", font=self._font())
        self.text.pack(side="bottom", fill="x")
        self.orig = tk.Label(self.body, bg=self.BG, fg="#A8A8A8", justify="center", anchor="s",
                             font=self._font(small=True))
        # Both side edges stretch the bar sideways; the corner also changes its height.
        side_cursor = "sb_h_double_arrow"
        self.edge_l = tk.Frame(self, bg=self.BG, width=self.EDGE, cursor=side_cursor)
        self.edge_l.place(x=0, y=0, relheight=1.0, width=self.EDGE)
        self.edge_r = tk.Frame(self, bg=self.BG, width=self.EDGE, cursor=side_cursor)
        self.edge_r.place(relx=1.0, y=0, relheight=1.0, width=self.EDGE, anchor="ne")
        self.grip = tk.Label(self, text="◢", bg=self.BG, fg="#777777", font=(UI_FONT, _fs(12)),
                             cursor="size_nw_se" if IS_WIN else "bottom_right_corner")
        self.grip.place(relx=1.0, rely=1.0, anchor="se")
        self.on_resized = None   # the main window keeps its width slider in step
        self.lang_tag = tk.Label(self, text="", bg=self.BG, fg="#777777", font=(UI_FONT, _fs(9)))
        self.lang_tag.place(x=6, y=2)

        self.history: deque[tuple[str, str]] = deque(maxlen=max(1, self.s.lines))
        self.partial: tuple[str, str] | None = None
        self.text.configure(text="Captions will appear here")

        for w_ in (self, self.body, self.text, self.orig, self.lang_tag):
            w_.bind("<ButtonPress-1>", self._start_move)
            w_.bind("<B1-Motion>", self._on_move)
            w_.bind("<ButtonRelease-1>", self._end_drag)
        for w_, mode in ((self.grip, "corner"), (self.edge_r, "right"), (self.edge_l, "left")):
            w_.bind("<ButtonPress-1>", lambda e, m=mode: self._start_resize(e, m))
            w_.bind("<B1-Motion>", self._on_resize)
            w_.bind("<ButtonRelease-1>", self._end_drag)
        self.bind("<Configure>", lambda e: self._rewrap())
        self.after(300, lambda: set_click_through(self, self.s.click_through))
        self._mac_floating = False
        if IS_MAC:
            self.after(250, self._mac_float)
        self._keep_on_top()

    def _mac_float(self):
        self.update_idletasks()
        self._mac_floating = mac_float_window(self, OVERLAY_TITLE)
        log.info("Caption bar floats over full-screen apps: %s", self._mac_floating)

    def _font(self, small=False):
        size = self.s.font_size if not small else max(10, int(self.s.font_size * 0.6))
        return (self.s.font_family, size, "bold" if not small else "normal")

    def apply_opacity(self):
        try:
            self.attributes("-alpha", float(self.s.bg_opacity))
        except tk.TclError:
            pass

    def apply_style(self):
        self.text.configure(font=self._font(), fg=self.s.text_color)
        self.orig.configure(font=self._font(small=True))
        self.history = deque(self.history, maxlen=max(1, self.s.lines))
        self.apply_opacity()
        self._render()

    def _keep_on_top(self):
        # Full-screen video players also ask to be on top; re-assert ours periodically.
        try:
            self.attributes("-topmost", True)
            if not self._mac_floating:   # a floating Mac window stays on top by itself; lift() would steal focus
                self.lift()
        except tk.TclError:
            return
        self.after(1500, self._keep_on_top)

    def _rewrap(self):
        wl = max(200, self.winfo_width() - 40)
        self.text.configure(wraplength=wl)
        self.orig.configure(wraplength=wl)

    # drag / resize
    def _start_move(self, e):
        self._dx, self._dy = e.x_root - self.winfo_x(), e.y_root - self.winfo_y()

    def _on_move(self, e):
        self.geometry(f"+{e.x_root - self._dx}+{e.y_root - self._dy}")

    def _start_resize(self, e, mode="corner"):
        self._rmode = mode
        self._rw, self._rh, self._rx, self._ry = self.winfo_width(), self.winfo_height(), e.x_root, e.y_root
        self._x0, self._y0 = self.winfo_x(), self.winfo_y()

    def _on_resize(self, e):
        dx, dy = e.x_root - self._rx, e.y_root - self._ry
        sw = self.winfo_screenwidth()
        if self._rmode == "left":
            w = max(self.MIN_W, min(self._rw - dx, self._x0 + self._rw))
            self.geometry(f"{w}x{self._rh}+{self._x0 + self._rw - w}+{self._y0}")
            return
        w = max(self.MIN_W, min(self._rw + dx, sw - self._x0))
        h = self._rh if self._rmode == "right" else max(70, self._rh + dy)
        self.geometry(f"{w}x{h}+{self._x0}+{self._y0}")

    def _end_drag(self, _e=None):
        self.update_idletasks()
        self.s.overlay_x, self.s.overlay_y = self.winfo_x(), self.winfo_y()
        self.s.overlay_w, self.s.overlay_h = self.winfo_width(), self.winfo_height()
        if self.on_resized:
            self.on_resized(self.width_fraction())

    def width_fraction(self) -> float:
        return self.winfo_width() / max(1, self.winfo_screenwidth())

    def set_width_fraction(self, f: float):
        """Make the bar this share of the screen's width, keeping it centred where it is."""
        sw = self.winfo_screenwidth()
        w = max(self.MIN_W, min(sw, int(sw * f)))
        centre = self.winfo_x() + self.winfo_width() // 2
        x = min(max(0, centre - w // 2), sw - w)
        self.geometry(f"{w}x{self.winfo_height()}+{x}+{self.winfo_y()}")
        self.s.overlay_x, self.s.overlay_w = x, w

    # content
    def show_caption(self, cap: Caption):
        if cap.extra.get("dropped"):
            if self.partial and self.partial[2] == cap.seg_id:  # type: ignore[index]
                self.partial = None
                self._render()
            return
        if not cap.text:
            return
        if cap.kind == "partial":
            self.partial = (cap.text, cap.source_text, cap.seg_id)  # type: ignore[assignment]
        else:
            self.history.append((cap.text, cap.source_text))
            self.partial = None
        if cap.source_lang:
            self.lang_tag.configure(text=f"{L.language_name(cap.source_lang)} → "
                                         f"{L.language_name(cap.target_lang)}")
        self._render()

    def show_message(self, msg: str):
        self.history.clear()
        self.partial = None
        self.text.configure(text=msg)
        self.orig.pack_forget()

    def clear(self):
        self.history.clear()
        self.partial = None
        self.text.configure(text="")
        self.orig.configure(text="")

    def _render(self):
        lines = [t for t, _ in self.history]
        origs = [o for _, o in self.history]
        if self.partial:
            lines.append(self.partial[0])
            origs.append(self.partial[1])
        lines = lines[-max(1, self.s.lines):]
        show_orig = self.s.show_original and bool(origs and origs[-1])
        if show_orig:
            self.orig.configure(text=origs[-1])
            if not self.orig.winfo_ismapped():
                self.orig.pack(side="bottom", fill="x", after=self.text)
        else:
            self.orig.pack_forget()
        # Drop older lines until the newest caption fits in the bar.
        avail = max(40, self.body.winfo_height())
        while True:
            self.text.configure(text="\n".join(lines))
            self.update_idletasks()
            need = self.text.winfo_reqheight() + (self.orig.winfo_reqheight() if show_orig else 0)
            if need <= avail or len(lines) <= 1:
                break
            lines = lines[1:]
        # A single long caption still doesn't fit: make the bar taller (bottom edge stays put),
        # up to 40% of the screen.
        if need > avail:
            h = self.winfo_height()
            new_h = min(int(self.winfo_screenheight() * 0.4), h + need - avail + 8)
            if new_h > h:
                y = max(0, self.winfo_y() - (new_h - h))
                self.geometry(f"{self.winfo_width()}x{new_h}+{self.winfo_x()}+{y}")
                self.update_idletasks()
                avail = max(40, self.body.winfo_height())
        # Still too tall with the original words shown: shorten the original from the front,
        # so the translation always stays fully visible.
        if show_orig and need > avail:
            words = origs[-1].split()
            while need > avail and len(words) > 3:
                words = words[2:]
                self.orig.configure(text="… " + " ".join(words))
                self.update_idletasks()
                need = self.text.winfo_reqheight() + self.orig.winfo_reqheight()
            if need > avail:
                self.orig.pack_forget()


# --------------------------------------------------------------------------- control window
class App(tk.Tk):
    def __init__(self, smoketest: dict | None = None):
        enable_dpi_awareness()
        super().__init__()
        self.title(APP_TITLE)
        self.resizable(False, False)
        self.s = Settings.load()
        self.events: queue.Queue = queue.Queue()
        self.engine = Engine(on_caption=lambda c: self.events.put(("cap", c)),
                             on_status=lambda m: self.events.put(("status", m)))
        self.transcript: list[Caption] = []
        self.smoketest = smoketest
        self._busy = False
        self._devices = []
        self._mode = None   # "live" or "conv" while the engine runs
        self._build()
        self.overlay = CaptionOverlay(self, self.s)
        self.overlay.on_resized = lambda f: self.v_width.set(round(f, 2))
        self.after(400, lambda: self.v_width.set(round(self.overlay.width_fraction(), 2)))
        self.protocol("WM_DELETE_WINDOW", self._quit)
        if IS_MAC:
            try:   # the app menu's Quit (Cmd-Q) saves settings too
                self.createcommand("tk::mac::Quit", self._quit)
            except Exception:
                pass
        self.after(40, self._poll)
        self._dl_running = False
        self._dl_max = 0.0
        self._dl_shown = False
        self.after(200, self._first_start_download)
        if smoketest:
            self.after(500, self._run_smoketest)

    # ---------------------------------------------------------------- layout
    def _build(self):
        pad = dict(padx=10, pady=4)
        root = ttk.Frame(self, padding=12)
        root.grid(sticky="nsew")
        r = 0
        ttk.Label(root, text=APP_TITLE, font=(UI_FONT, _fs(14), "bold")).grid(row=r, column=0, columnspan=3,
                                                                            sticky="w")
        r += 1
        ttk.Label(root, text="Translates what you hear, say, type or open, into any language. Works offline.",
                  foreground="#555").grid(row=r, column=0, columnspan=3, sticky="w", pady=(0, 8))

        r += 1
        # first start of the small download: the models come down once, with a progress bar
        self.dl_frame = ttk.Frame(root)
        self.dl_frame.grid(row=r, column=0, columnspan=3, sticky="we", padx=10, pady=(0, 8))
        self.dl_label = ttk.Label(self.dl_frame, text="", wraplength=430)
        self.dl_label.grid(row=0, column=0, columnspan=2, sticky="w")
        self.dl_bar = ttk.Progressbar(self.dl_frame, maximum=1.0, length=330, mode="determinate")
        self.dl_bar.grid(row=1, column=0, sticky="we", pady=(4, 0))
        self.dl_retry = ttk.Button(self.dl_frame, text="Try again", command=self._first_start_download)
        self.dl_retry.grid(row=1, column=1, padx=(8, 0), pady=(4, 0))
        self.dl_frame.columnconfigure(0, weight=1)
        self.dl_frame.grid_remove()
        r += 1
        nb = self.nb = ttk.Notebook(root)
        nb.grid(row=r, column=0, columnspan=3, sticky="nsew", pady=(0, 4))
        live = ttk.Frame(nb, padding=(2, 6))
        nb.add(live, text="Live captions")
        top_r = r
        r = 0
        ttk.Label(live, text="Listen to").grid(row=r, column=0, sticky="w", **pad)
        self.src_kind = tk.StringVar(value=self.s.audio_source)
        kind_box = ttk.Combobox(live, state="readonly", width=34, values=[
            "System audio (what you hear)", "Microphone"])
        kind_box.current(0 if self.s.audio_source == "loopback" else 1)
        kind_box.bind("<<ComboboxSelected>>", lambda e: self._on_kind(kind_box.current()))
        kind_box.grid(row=r, column=1, columnspan=2, sticky="we", **pad)

        r += 1
        ttk.Label(live, text="Device").grid(row=r, column=0, sticky="w", **pad)
        self.dev_box = ttk.Combobox(live, state="readonly", width=34)
        self.dev_box.grid(row=r, column=1, columnspan=2, sticky="we", **pad)
        self._refresh_devices()

        r += 1
        ttk.Label(live, text="Spoken language").grid(row=r, column=0, sticky="w", **pad)
        self._src_choices = L.source_choices()
        self.src_box = ttk.Combobox(live, state="readonly", width=34,
                                    values=[n for _, n in self._src_choices])
        self.src_box.current(self._index(self._src_choices, self.s.source_lang))
        self.src_box.grid(row=r, column=1, columnspan=2, sticky="we", **pad)

        r += 1
        ttk.Label(live, text="Captions in").grid(row=r, column=0, sticky="w", **pad)
        self._tgt_choices = L.target_choices()
        self.tgt_box = ttk.Combobox(live, state="readonly", width=34,
                                    values=[n for _, n in self._tgt_choices])
        self.tgt_box.current(self._index(self._tgt_choices, self.s.target_lang))
        self.tgt_box.grid(row=r, column=1, columnspan=2, sticky="we", **pad)

        r += 1
        opts = ttk.Frame(live)
        opts.grid(row=r, column=0, columnspan=3, sticky="w", padx=6, pady=(6, 0))
        self.v_orig = tk.BooleanVar(value=self.s.show_original)
        self.v_partial = tk.BooleanVar(value=self.s.show_partials)
        self.v_click = tk.BooleanVar(value=self.s.click_through)
        self.v_lock = tk.BooleanVar(value=self.s.lock_language)
        self.v_direct = tk.BooleanVar(value=self.s.whisper_direct_english)
        ttk.Checkbutton(opts, text="Also show the original words", variable=self.v_orig,
                        command=self._apply_style).grid(row=0, column=0, sticky="w")
        ttk.Checkbutton(opts, text="Let clicks pass through the caption bar", variable=self.v_click,
                        command=self._apply_click).grid(row=1, column=0, sticky="w")
        self.v_speak = tk.BooleanVar(value=self.s.speak_captions)
        ttk.Checkbutton(opts, text="Read the captions aloud (voice-over; turn the film down a little)",
                        variable=self.v_speak).grid(row=2, column=0, sticky="w")

        # Advanced: the app picks the fastest settings for this PC by itself; these override it.
        r += 1
        self.adv_btn = ttk.Button(live, text="Advanced settings ▸", command=self._toggle_advanced)
        self.adv_btn.grid(row=r, column=0, columnspan=3, sticky="w", padx=10, pady=(6, 0))
        r += 1
        adv = self.adv = ttk.Frame(live)
        adv.grid(row=r, column=0, columnspan=3, sticky="we")
        ttk.Label(adv, text="Speech model").grid(row=0, column=0, sticky="w", **pad)
        self._asr_keys = ["auto"] + list(ASR_MODELS)
        self.asr_box = ttk.Combobox(adv, state="readonly", width=34,
                                    values=[AUTO_ASR_LABEL] + [ASR_MODELS[k].label for k in ASR_MODELS])
        self.asr_box.current(self._asr_keys.index(self.s.asr_model) if self.s.asr_model in self._asr_keys else 0)
        self.asr_box.grid(row=0, column=1, columnspan=2, sticky="we", **pad)
        ttk.Label(adv, text="Processor").grid(row=1, column=0, sticky="w", **pad)
        self._dev_opts = [("auto", "Automatic (use NVIDIA GPU if present)"), ("cpu", "CPU only"),
                          ("cuda", "NVIDIA GPU")]
        self.cpu_box = ttk.Combobox(adv, state="readonly", width=34, values=[n for _, n in self._dev_opts])
        self.cpu_box.current(self._index(self._dev_opts, self.s.compute_device))
        self.cpu_box.grid(row=1, column=1, columnspan=2, sticky="we", **pad)
        ttk.Checkbutton(adv, text="Show words while the sentence is still being spoken",
                        variable=self.v_partial).grid(row=2, column=0, columnspan=3, sticky="w", padx=6)
        ttk.Checkbutton(adv, text="Keep the detected language once sure (steadier for films)",
                        variable=self.v_lock).grid(row=3, column=0, columnspan=3, sticky="w", padx=6)
        ttk.Checkbutton(adv, text="English captions: speech model translates by itself (faster)",
                        variable=self.v_direct).grid(row=4, column=0, columnspan=3, sticky="w", padx=6)
        self.v_quick = tk.BooleanVar(value=self.s.quick_partials)
        ttk.Checkbutton(adv, text="Quick model for the words in progress (sooner words, uses more CPU)",
                        variable=self.v_quick).grid(row=5, column=0, columnspan=3, sticky="w", padx=6)
        adv.grid_remove()

        r += 1
        sl = ttk.Frame(live)
        sl.grid(row=r, column=0, columnspan=3, sticky="we", padx=10, pady=(8, 0))
        ttk.Label(sl, text="Text size").grid(row=0, column=0, sticky="w")
        self.v_font = tk.IntVar(value=self.s.font_size)
        ttk.Scale(sl, from_=12, to=60, variable=self.v_font, length=220,
                  command=lambda v: self._apply_style()).grid(row=0, column=1, padx=8)
        ttk.Label(sl, text="Background").grid(row=1, column=0, sticky="w")
        self.v_alpha = tk.DoubleVar(value=self.s.bg_opacity)
        ttk.Scale(sl, from_=0.3, to=1.0, variable=self.v_alpha, length=220,
                  command=lambda v: self._apply_style()).grid(row=1, column=1, padx=8)
        ttk.Label(sl, text="Bar width").grid(row=2, column=0, sticky="w")
        self.v_width = tk.DoubleVar(value=0.8)
        ttk.Scale(sl, from_=0.3, to=1.0, variable=self.v_width, length=220,
                  command=lambda v: self._apply_width()).grid(row=2, column=1, padx=8)
        lines = ttk.Frame(sl)
        lines.grid(row=3, column=0, columnspan=2, sticky="w", pady=(2, 0))
        ttk.Label(lines, text="Lines").grid(row=0, column=0, sticky="w")
        self.v_lines = tk.IntVar(value=self.s.lines)
        ttk.Spinbox(lines, from_=1, to=4, textvariable=self.v_lines, width=4,
                    command=self._apply_style).grid(row=0, column=1, sticky="w", padx=(38, 12))
        ttk.Button(lines, text="Full width", command=lambda: self._apply_width(1.0)).grid(row=0, column=2)

        r += 1
        btns = ttk.Frame(live)
        btns.grid(row=r, column=0, columnspan=3, sticky="we", pady=(12, 4))
        self.start_btn = ttk.Button(btns, text="▶  Start live captions", command=self.toggle)
        self.start_btn.grid(row=0, column=0, sticky="we", ipady=6, padx=(10, 6))
        ttk.Button(btns, text="Save transcript…", command=self._save_transcript).grid(row=0, column=1, padx=6)
        files = ttk.Frame(live)
        files.grid(row=r + 1, column=0, columnspan=3, sticky="we", pady=(2, 4))
        ttk.Label(files, text="For a film on disk:").grid(row=0, column=0, padx=(10, 6))
        ttk.Button(files, text="Make subtitle file…", command=self._make_srt).grid(row=0, column=1, padx=4)
        ttk.Button(files, text="Make voice-over track…", command=self._make_voiceover).grid(row=0, column=2,
                                                                                         padx=4)
        btns.columnconfigure(0, weight=1)

        r = top_r
        self._build_speak(nb)
        self._build_conversation(nb)
        self._build_documents(nb)
        self._build_about(nb)
        r += 1
        self.status = ttk.Label(root, text="Pick your languages, then press Start.", foreground="#333",
                                wraplength=430)
        self.status.grid(row=r, column=0, columnspan=3, sticky="w", padx=10, pady=(6, 0))
        r += 1
        ttk.Label(root, text=f"v{__version__} · models are saved in {data_dir()}", foreground="#888",
                  font=(UI_FONT, _fs(8)), wraplength=430).grid(row=r, column=0, columnspan=3, sticky="w",
                                                             padx=10, pady=(4, 0))

    def _toggle_advanced(self):
        if self.adv.winfo_ismapped():
            self.adv.grid_remove()
            self.adv_btn.configure(text="Advanced settings ▸")
        else:
            self.adv.grid()
            self.adv_btn.configure(text="Advanced settings ▾")

    # ---------------------------------------------------------------- other tabs
    VOICE_OPTS = [("auto", "Automatic"), ("offline", "Offline voice (Meta MMS)"),
                  ("windows", "Mac voice" if IS_MAC else "Windows voice")]

    def _lang_box(self, parent, choices, code, width=30):
        box = ttk.Combobox(parent, state="readonly", width=width, values=[n for _, n in choices])
        box.current(self._index(choices, code))
        return box

    def _build_speak(self, nb):
        pad = dict(padx=8, pady=4)
        f = ttk.Frame(nb, padding=(2, 6))
        nb.add(f, text="Speak text")
        ttk.Label(f, text="Type or paste text. It is translated and read aloud.").grid(
            row=0, column=0, columnspan=4, sticky="w", **pad)
        self.say_in = tk.Text(f, width=56, height=6, wrap="word", font=(UI_FONT, _fs(10)))
        self.say_in.grid(row=1, column=0, columnspan=4, sticky="we", **pad)
        self._from_choices = [(L.AUTO, "Detect automatically")] + L.target_choices()
        ttk.Label(f, text="From").grid(row=2, column=0, sticky="w", **pad)
        self.say_from = self._lang_box(f, self._from_choices, self.s.speak_from, 22)
        self.say_from.grid(row=2, column=1, sticky="w", **pad)
        ttk.Label(f, text="To").grid(row=2, column=2, sticky="w", **pad)
        self.say_to = self._lang_box(f, self._tgt_choices, self.s.target_lang, 22)
        self.say_to.grid(row=2, column=3, sticky="w", **pad)
        ttk.Label(f, text="Voice").grid(row=3, column=0, sticky="w", **pad)
        self.voice_box = self._lang_box(f, self.VOICE_OPTS, self.s.voice_engine, 22)
        self.voice_box.grid(row=3, column=1, sticky="w", **pad)
        ttk.Label(f, text="Speed").grid(row=3, column=2, sticky="w", **pad)
        self.v_rate = tk.DoubleVar(value=self.s.speech_rate)
        ttk.Scale(f, from_=0.6, to=1.6, variable=self.v_rate, length=150).grid(row=3, column=3, sticky="w", **pad)
        b = ttk.Frame(f)
        b.grid(row=4, column=0, columnspan=4, sticky="we", pady=(6, 2))
        self.say_btn = ttk.Button(b, text="▶  Translate and speak", command=lambda: self._speak_text(True))
        self.say_btn.grid(row=0, column=0, padx=8, ipady=4)
        ttk.Button(b, text="Save as audio…", command=lambda: self._speak_text(False)).grid(row=0, column=1, padx=4)
        ttk.Button(b, text="Stop", command=self._stop_speaking).grid(row=0, column=2, padx=4)
        ttk.Label(f, text="Translation").grid(row=5, column=0, columnspan=4, sticky="w", **pad)
        self.say_out = tk.Text(f, width=56, height=5, wrap="word", font=(UI_FONT, _fs(10)), state="disabled",
                               background="#f4f4f4")
        self.say_out.grid(row=6, column=0, columnspan=4, sticky="we", **pad)
        self._say_player = None

    def _build_conversation(self, nb):
        pad = dict(padx=8, pady=4)
        f = ttk.Frame(nb, padding=(2, 6))
        nb.add(f, text="Conversation")
        ttk.Label(f, text="Two people, two languages, one microphone. Each person speaks in turn;\n"
                          "the app shows and says it in the other person's language.",
                  justify="left").grid(row=0, column=0, columnspan=4, sticky="w", **pad)
        ttk.Label(f, text="Person A speaks").grid(row=1, column=0, sticky="w", **pad)
        self.pair_a = self._lang_box(f, self._tgt_choices, self.s.pair_a, 24)
        self.pair_a.grid(row=1, column=1, sticky="w", **pad)
        ttk.Label(f, text="Person B speaks").grid(row=2, column=0, sticky="w", **pad)
        self.pair_b = self._lang_box(f, self._tgt_choices, self.s.pair_b, 24)
        self.pair_b.grid(row=2, column=1, sticky="w", **pad)
        self.v_conv_speak = tk.BooleanVar(value=True)
        ttk.Checkbutton(f, text="Say each translation aloud", variable=self.v_conv_speak).grid(
            row=3, column=0, columnspan=2, sticky="w", padx=6)
        self.conv_btn = ttk.Button(f, text="▶  Start conversation", command=self._toggle_conversation)
        self.conv_btn.grid(row=4, column=0, columnspan=2, sticky="w", padx=8, pady=8, ipady=4)
        self.conv_log = tk.Text(f, width=56, height=11, wrap="word", font=(UI_FONT, _fs(10)), state="disabled",
                                background="#f4f4f4")
        self.conv_log.grid(row=5, column=0, columnspan=4, sticky="we", **pad)
        self.conv_log.tag_configure("orig", foreground="#666")
        self.conv_log.tag_configure("tr", font=(UI_FONT, _fs(11), "bold"))

    def _build_documents(self, nb):
        pad = dict(padx=8, pady=4)
        f = ttk.Frame(nb, padding=(2, 6))
        nb.add(f, text="Documents")
        ttk.Label(f, text="Translate a text file (.txt), Word document (.docx) or subtitle file\n"
                          "(.srt, .vtt). The translated copy is saved next to the original.",
                  justify="left").grid(row=0, column=0, columnspan=3, sticky="w", **pad)
        self.doc_path = tk.StringVar()
        ttk.Entry(f, textvariable=self.doc_path, width=44).grid(row=1, column=0, columnspan=2, sticky="we", **pad)
        ttk.Button(f, text="Choose…", command=self._pick_doc).grid(row=1, column=2, **pad)
        ttk.Label(f, text="From").grid(row=2, column=0, sticky="w", **pad)
        self.doc_from = self._lang_box(f, self._from_choices, L.AUTO, 30)
        self.doc_from.grid(row=2, column=1, sticky="w", **pad)
        ttk.Label(f, text="To").grid(row=3, column=0, sticky="w", **pad)
        self.doc_to = self._lang_box(f, self._tgt_choices, self.s.doc_target, 30)
        self.doc_to.grid(row=3, column=1, sticky="w", **pad)
        self.doc_btn = ttk.Button(f, text="▶  Translate document", command=self._translate_doc)
        self.doc_btn.grid(row=4, column=0, columnspan=2, sticky="w", padx=8, pady=8, ipady=4)
        self.doc_prog = ttk.Progressbar(f, length=380, maximum=1.0)
        self.doc_prog.grid(row=5, column=0, columnspan=3, sticky="we", **pad)

    def _build_about(self, nb):
        from .credits import licenses_text

        f = ttk.Frame(nb, padding=(2, 6))
        nb.add(f, text="About")
        ttk.Label(f, text=f"{APP_TITLE} {__version__}", font=(UI_FONT, _fs(11), "bold")).grid(
            row=0, column=0, sticky="w", padx=8, pady=(4, 0))
        ttk.Label(f, text="Free for personal, non-commercial use. Built on these models and libraries:").grid(
            row=1, column=0, sticky="w", padx=8, pady=(0, 4))
        t = tk.Text(f, width=60, height=17, wrap="word", font=(UI_FONT, _fs(9)), background="#f4f4f4")
        t.insert("1.0", licenses_text())
        t.configure(state="disabled")
        sb = ttk.Scrollbar(f, orient="vertical", command=t.yview)
        t.configure(yscrollcommand=sb.set)
        t.grid(row=2, column=0, sticky="nsew", padx=(8, 0))
        sb.grid(row=2, column=1, sticky="ns")

    @staticmethod
    def _set_text(widget, text):
        widget.configure(state="normal")
        widget.delete("1.0", "end")
        widget.insert("1.0", text)
        widget.configure(state="disabled")

    # ---------------------------------------------------------------- speak text
    def _speak_text(self, play: bool):
        text = self.say_in.get("1.0", "end").strip()
        if not text:
            self.set_status("Type some text first.")
            return
        if self._busy:
            return
        src = self._from_choices[self.say_from.current()][0]
        tgt = self._tgt_choices[self.say_to.current()][0]
        voice = self.VOICE_OPTS[self.voice_box.current()][0]
        rate = round(float(self.v_rate.get()), 2)
        self.s.speak_from, self.s.voice_engine, self.s.speech_rate = src, voice, rate
        path = None
        if not play:
            path = filedialog.asksaveasfilename(defaultextension=".wav", filetypes=[("Audio", "*.wav")])
            if not path:
                return
        self._busy = True
        self.set_status("Translating…")

        def work():
            from .documents import detect_language
            from .tts import Player, write_wav

            try:
                s_lang = src if src != L.AUTO else detect_language(text)
                out = text
                if s_lang and s_lang != tgt:
                    out = self.engine.load_translator(self.s.compute_device).translate(text, s_lang, tgt)
                self.events.put(("say_text", out))
                self.events.put(("status", f"Getting the voice ready ({self.engine.get_tts().voice_name(tgt, voice)})…"))
                sp = self.engine.get_tts().synth(out, tgt, voice, rate)
                if path:
                    write_wav(path, sp.audio, sp.rate)
                    self.events.put(("say_done", f"Saved {path}"))
                    return
                if self._say_player is None:
                    self._say_player = Player(device_id=self.s.speech_device or None)
                    self._say_player.start()
                self._say_player.say(sp)
                self.events.put(("say_done", f"Speaking {L.language_name(tgt)} ({sp.voice})."))
            except Exception as e:
                log.exception("speak failed")
                self.events.put(("say_done", f"Could not speak: {e}"))

        threading.Thread(target=work, daemon=True).start()

    def _stop_speaking(self):
        if self._say_player is not None:
            self._say_player.stop()
            self._say_player = None

    # ---------------------------------------------------------------- conversation
    def _toggle_conversation(self):
        if self._busy:
            return
        if self.engine.running:
            self.engine.stop()
            self._mode = None
            self.conv_btn.configure(text="▶  Start conversation")
            self.start_btn.configure(text="▶  Start live captions")
            self.set_status("Stopped.")
            return
        a = self._tgt_choices[self.pair_a.current()][0]
        b = self._tgt_choices[self.pair_b.current()][0]
        if a == b:
            self.set_status("Pick two different languages.")
            return
        self.s.pair_a, self.s.pair_b = a, b
        self._collect()
        self.s.save()
        self._mode = "conv"
        self._busy = True
        self.conv_btn.configure(text="Starting…")
        self._set_text(self.conv_log, "")
        s, speak = self.s, self.v_conv_speak.get()

        def work():
            try:
                self.engine.load_models(s.asr_model, s.compute_device, need_mt=True)
                cfg = config_from_settings(s)
                cfg.pair, cfg.show_partials, cfg.lock_language = (a, b), False, False
                cfg.source_lang = L.AUTO
                opts = None
                if speak:
                    for lang in (a, b):
                        self.engine.get_tts().prepare(lang, s.voice_engine)
                    opts = {"voice": s.voice_engine, "rate": s.speech_rate, "output": s.speech_device or None}
                mic = next((d.id for d in self._mic_devices() if d.id == s.device_id), None)
                self.engine.start(cfg, "microphone", device_id=mic, speak=opts)
                self.events.put(("conv_started", None))
            except Exception as e:
                log.exception("conversation failed")
                self.events.put(("conv_failed", str(e)))

        threading.Thread(target=work, daemon=True).start()

    def _mic_devices(self):
        try:
            return [d for d in list_devices() if d.kind == "microphone"]
        except Exception:
            return []

    def _conv_line(self, cap):
        self.conv_log.configure(state="normal")
        who = "A" if cap.source_lang == self.s.pair_a else "B"
        self.conv_log.insert("end", f"{who}: {cap.source_text}\n", "orig")
        self.conv_log.insert("end", f"→ {cap.text}\n\n", "tr")
        self.conv_log.see("end")
        self.conv_log.configure(state="disabled")

    # ---------------------------------------------------------------- documents
    def _pick_doc(self):
        p = filedialog.askopenfilename(title="Choose a document", filetypes=[
            ("Documents", "*.txt *.docx *.srt *.vtt"), ("All files", "*.*")])
        if p:
            self.doc_path.set(p)

    def _translate_doc(self):
        path = self.doc_path.get().strip()
        if not path or not os.path.isfile(path):
            self.set_status("Choose a document first.")
            return
        if self._busy:
            return
        src = self._from_choices[self.doc_from.current()][0]
        tgt = self._tgt_choices[self.doc_to.current()][0]
        self.s.doc_target = tgt
        self._busy = True
        self.doc_btn.configure(state="disabled")
        self.set_status("Translating the document…")

        def work():
            from .documents import translate_document

            try:
                tr = self.engine.load_translator(self.s.compute_device)
                out, _ = translate_document(tr, path, tgt, src, progress=lambda f, *_: self.events.put(("doc_prog", f)))
                self.events.put(("doc_done", out))
            except Exception as e:
                log.exception("document failed")
                self.events.put(("doc_done", f"!{e}"))

        threading.Thread(target=work, daemon=True).start()

    # ---------------------------------------------------------------- voice-over track
    def _make_voiceover(self):
        path = filedialog.askopenfilename(title="Choose a video or audio file",
                                          filetypes=[("Media", "*.mp4 *.mkv *.avi *.mov *.webm *.mp3 *.wav "
                                                                "*.m4a *.flac *.ogg"), ("All files", "*.*")])
        if not path or self._busy:
            return
        self._collect()
        self.s.save()
        s = self.s
        self._busy = True

        def work():
            from .dub import make_voiceover

            try:
                self.engine.load_models(s.asr_model, s.compute_device, need_mt=True)
                out = make_voiceover(self.engine.asr, self.engine.translator, self.engine.get_tts(), path,
                                     s.target_lang, s.source_lang, voice=s.voice_engine,
                                     progress=lambda f, t: self.events.put(
                                         ("status", f"Making the voice-over… {int(f * 100)}%  {t[:50]}")))
                self.events.put(("vo_done", out))
            except Exception as e:
                log.exception("voice-over failed")
                self.events.put(("vo_done", f"!{e}"))

        self.set_status("Making the voice-over track…")
        threading.Thread(target=work, daemon=True).start()

    @staticmethod
    def _index(choices, code):
        for i, (c, _) in enumerate(choices):
            if c == code:
                return i
        return 0

    def _on_kind(self, idx):
        self.s.audio_source = "loopback" if idx == 0 else "microphone"
        self.s.device_id = ""
        self._refresh_devices()

    def _refresh_devices(self):
        try:
            self._devices = [d for d in list_devices() if d.kind == self.s.audio_source]
        except Exception:
            self._devices = []
        names = ["Default device"] + [d.name for d in self._devices]
        self.dev_box.configure(values=names)
        idx = 0
        for i, d in enumerate(self._devices, 1):
            if d.id == self.s.device_id:
                idx = i
        self.dev_box.current(idx)

    # ---------------------------------------------------------------- settings
    def _collect(self):
        s = self.s
        s.source_lang = self._src_choices[self.src_box.current()][0]
        s.target_lang = self._tgt_choices[self.tgt_box.current()][0]
        s.asr_model = self._asr_keys[self.asr_box.current()]
        s.compute_device = self._dev_opts[self.cpu_box.current()][0]
        di = self.dev_box.current()
        s.device_id = self._devices[di - 1].id if di > 0 and di - 1 < len(self._devices) else ""
        s.show_original = self.v_orig.get()
        s.show_partials = self.v_partial.get()
        s.quick_partials = self.v_quick.get()
        s.click_through = self.v_click.get()
        s.lock_language = self.v_lock.get()
        s.whisper_direct_english = self.v_direct.get()
        s.speak_captions = self.v_speak.get()
        s.font_size = int(self.v_font.get())
        s.bg_opacity = round(float(self.v_alpha.get()), 2)
        try:
            s.lines = int(self.v_lines.get())
        except (tk.TclError, ValueError):
            pass

    def _apply_style(self):
        self._collect()
        self.overlay.apply_style()

    def _apply_width(self, value: float | None = None):
        if value is not None:
            self.v_width.set(value)
        self.overlay.set_width_fraction(float(self.v_width.get()))

    def _apply_click(self):
        self._collect()
        set_click_through(self.overlay, self.s.click_through)

    # ---------------------------------------------------------------- start / stop
    def toggle(self):
        if self._busy:
            return
        if self.engine.running:
            self.engine.stop()
            self._mode = None
            self.start_btn.configure(text="▶  Start live captions")
            self.conv_btn.configure(text="▶  Start conversation")
            self.set_status("Stopped.")
            return
        self._collect()
        self.s.save()
        self.start_live()

    def start_live(self, file_path: str | None = None, speed: float = 1.0):
        self._busy = True
        self._mode = "live"
        self.start_btn.configure(text="Starting…")
        self.transcript.clear()
        self.overlay.clear()
        self.overlay.deiconify()
        s = self.s

        def work():
            try:
                need_mt = not (s.whisper_direct_english and s.target_lang == "eng_Latn")
                self.engine.load_models(s.asr_model, s.compute_device, need_mt=need_mt)
                self.engine.prepare_partials(s.asr_model, s.compute_device, s.show_partials and s.quick_partials)
                cfg = config_from_settings(s)
                kind = "file" if file_path else s.audio_source
                speak = None
                if s.speak_captions:
                    self.engine.get_tts().prepare(s.target_lang, s.voice_engine)
                    speak = {"voice": s.voice_engine, "rate": s.speech_rate, "output": s.speech_device or None}
                self.engine.start(cfg, kind, device_id=s.device_id, path=file_path, speed=speed, speak=speak)
                self.events.put(("started", None))
            except Exception as e:
                log.exception("start failed")
                self.events.put(("failed", str(e)))

        threading.Thread(target=work, daemon=True).start()

    def set_status(self, msg: str):
        self.status.configure(text=msg)

    # ---------------------------------------------------------------- first start (small download)
    def _first_start_download(self):
        """The small installer has no models inside. Fetch them once, right away, with a progress bar,
        so the first press of Start doesn't sit waiting. The full installer skips all of this."""
        if self._dl_running:
            return
        from .models import download_models, missing_models

        try:
            todo = missing_models(self.s.compute_device)
        except Exception:
            log.exception("could not check models")
            return
        if not todo:
            return
        self._dl_running = True
        self._dl_shown = True
        total = sum(m.approx_mb for m in todo)
        self.dl_frame.grid()
        self.dl_retry.grid_remove()
        self.dl_bar.configure(value=0)
        self.dl_label.configure(text=f"First start: downloading the speech and translation models "
                                     f"(about {total} MB, once only). After this the app works offline.")
        self.set_status("Getting ready…")

        def work():
            try:
                download_models(todo, fraction=lambda f, t: self.events.put(("dl_prog", (f, t))))
                self.events.put(("dl_done", ""))
            except Exception as e:
                log.exception("first-start download failed")
                self.events.put(("dl_done", "!" + str(e)))

        threading.Thread(target=work, daemon=True).start()

    def _poll(self):
        try:
            while True:
                kind, payload = self.events.get_nowait()
                if kind == "cap":
                    cap: Caption = payload
                    if cap.kind == "error":
                        self.set_status(f"Problem: {cap.message}")
                        continue
                    if self._mode == "conv":
                        if cap.kind == "final" and cap.text:
                            self.transcript.append(cap)
                            self._conv_line(cap)
                        continue
                    self.overlay.show_caption(cap)
                    if cap.kind == "final" and cap.text:
                        self.transcript.append(cap)
                        self.set_status(f"Listening… heard {L.language_name(cap.source_lang)} "
                                        f"(caption ready {cap.latency:.1f}s after the pause)")
                elif kind == "status":
                    self.set_status(payload)
                elif kind == "dl_prog":
                    frac, label = payload
                    self._dl_max = max(self._dl_max, frac)
                    self.dl_bar.configure(value=frac)
                    shot = (self.smoketest or {}).get("download_screenshot")
                    if shot and frac >= 0.3 and not getattr(self, "_dl_shot_done", False):
                        self._dl_shot_done = True
                        self.update()
                        try:
                            from PIL import ImageGrab

                            ImageGrab.grab().save(shot)
                        except Exception as e:
                            log.warning("download screenshot failed: %s", e)
                    if not self._busy and self._mode is None:
                        self.set_status(f"Downloading… {int(frac * 100)}%  ({label})")
                elif kind == "dl_done":
                    self._dl_running = False
                    if payload.startswith("!"):
                        self.dl_label.configure(text="Could not download the models. Check your internet "
                                                     "connection, then press Try again.")
                        self.dl_retry.grid()
                        if not self._busy and self._mode is None:
                            self.set_status(f"Download stopped: {payload[1:][:160]}")
                    else:
                        self.dl_bar.configure(value=1.0)
                        self.dl_frame.grid_remove()
                        if not self._busy and self._mode is None:
                            self.set_status("Ready. Pick your languages, then press Start. "
                                            "Everything now works offline.")
                elif kind == "started":
                    self._busy = False
                    self.start_btn.configure(text="■  Stop")
                    where = "your computer's sound" if self.s.audio_source == "loopback" else "the microphone"
                    self.set_status(f"Listening to {where}. Play your video.")
                elif kind == "failed":
                    self._busy = False
                    self.start_btn.configure(text="▶  Start live captions")
                    self.set_status(f"Could not start: {payload}")
                    if not self.smoketest:
                        messagebox.showerror(APP_TITLE, f"Could not start:\n\n{payload}")
                elif kind == "conv_started":
                    self._busy = False
                    self.conv_btn.configure(text="■  Stop conversation")
                    self.set_status("Listening on the microphone. Speak one at a time.")
                elif kind == "conv_failed":
                    self._busy = False
                    self._mode = None
                    self.conv_btn.configure(text="▶  Start conversation")
                    self.set_status(f"Could not start: {payload}")
                elif kind == "say_text":
                    self._set_text(self.say_out, payload)
                elif kind == "say_done":
                    self._busy = False
                    self.set_status(payload)
                elif kind == "doc_prog":
                    self.doc_prog.configure(value=payload)
                elif kind in ("doc_done", "vo_done"):
                    self._busy = False
                    self.doc_btn.configure(state="normal")
                    what = "document" if kind == "doc_done" else "voice-over track"
                    if payload.startswith("!"):
                        self.set_status(f"Could not make the {what}: {payload[1:]}")
                    else:
                        self.doc_prog.configure(value=1.0)
                        self.set_status(f"Saved the {what}: {payload}")
                        if kind == "vo_done" and not self.smoketest:
                            messagebox.showinfo(APP_TITLE, f"Saved the voice-over to:\n{payload}\n\n"
                                                           "In VLC: Audio > Audio Track, or "
                                                           "Media > Open Multiple Files… > Show more options > "
                                                           "Play another media synchronously.")
                elif kind == "srt_done":
                    self.set_status(f"Subtitle file saved: {payload}")
                    if not self.smoketest:
                        messagebox.showinfo(APP_TITLE, f"Saved subtitles to:\n{payload}\n\n"
                                                       "In VLC: Subtitle > Add Subtitle File…")
        except queue.Empty:
            pass
        self.after(40, self._poll)

    # ---------------------------------------------------------------- files
    def _save_transcript(self):
        if not self.transcript:
            messagebox.showinfo(APP_TITLE, "Nothing to save yet.")
            return
        path = filedialog.asksaveasfilename(defaultextension=".srt",
                                            filetypes=[("Subtitles", "*.srt"), ("Text", "*.txt")])
        if not path:
            return
        if path.lower().endswith(".txt"):
            body = "\n".join(c.text for c in self.transcript)
        else:
            body = to_srt([(c.start, c.end, c.text) for c in self.transcript])
        with open(path, "w", encoding="utf-8-sig") as f:
            f.write(body)
        self.set_status(f"Saved {path}")

    def _make_srt(self):
        path = filedialog.askopenfilename(title="Choose a video or audio file",
                                          filetypes=[("Media", "*.mp4 *.mkv *.avi *.mov *.webm *.mp3 *.wav "
                                                                "*.m4a *.flac *.ogg"), ("All files", "*.*")])
        if not path:
            return
        self._collect()
        self.s.save()
        s = self.s

        def work():
            from .subtitles import make_subtitles

            try:
                self.engine.load_models(s.asr_model, s.compute_device, need_mt=True)
                out = make_subtitles(self.engine.asr, self.engine.translator, path, s.target_lang,
                                     s.source_lang, include_original=s.show_original,
                                     progress=lambda f, t: self.events.put(
                                         ("status", f"Making subtitles… {int(f * 100)}%  {t[:60]}")))
                self.events.put(("srt_done", out))
            except Exception as e:
                log.exception("srt failed")
                self.events.put(("status", f"Could not make subtitles: {e}"))

        self.set_status("Making subtitles… (this runs faster than real time on most PCs)")
        threading.Thread(target=work, daemon=True).start()

    def _quit(self):
        self._collect()
        self.overlay._end_drag()
        self.s.save()
        self.engine.stop()
        self._stop_speaking()
        self.destroy()

    # ---------------------------------------------------------------- automated GUI check
    def _check_bar_width(self):
        """(testing) stretch the caption bar the way a person would: the slider, then the left edge."""
        self._apply_width(0.6)
        self.update()

        class _E:
            def __init__(self, x, y):
                self.x_root, self.y_root = x, y

        ov = self.overlay
        ox, oy = ov.winfo_x(), ov.winfo_y()
        ov._start_resize(_E(ox, oy), "left")
        ov._on_resize(_E(ox - int(ov.winfo_screenwidth() * 0.15), oy))
        ov._end_drag()
        self.update()
        self._width_check = {"after_slider_0.6_then_left_edge_drag_0.15": round(ov.width_fraction(), 3),
                             "slider_follows": round(float(self.v_width.get()), 3)}
        self._apply_width(0.95)
        self.update()
        self._width_check["after_slider_0.95"] = round(ov.width_fraction(), 3)
        log.info("caption bar width check: %s", self._width_check)

    def _run_smoketest(self):
        st = self.smoketest
        assert st is not None
        self.s.target_lang = L.resolve_target(st.get("target", "fra_Latn"))
        self.s.asr_model = st.get("model", "auto")
        self.s.show_original = True
        # show the settings this check really uses in the window, so the screenshot is honest
        self.tgt_box.current(self._index(self._tgt_choices, self.s.target_lang))
        if self.s.asr_model in self._asr_keys:
            self.asr_box.current(self._asr_keys.index(self.s.asr_model))
        self.v_orig.set(True)
        self.overlay.apply_style()
        self._check_bar_width()
        live = st["file"] == "system"   # caption the computer's own sound instead of a file
        if live:
            self.s.audio_source, self.s.device_id = "loopback", ""
            self.start_live()
        else:
            self.start_live(file_path=st["file"], speed=1.0)
        deadline = time.time() + float(st.get("seconds", 60))
        started = time.time()

        def check():
            got = len(self.transcript)
            if live:
                done = got >= int(st.get("min_captions", 1)) + 3 and time.time() - started > 25
            else:
                done = self.engine.source is not None and getattr(self.engine.source, "finished", None) \
                    and self.engine.source.finished.is_set()
            failed = self.status.cget("text").startswith("Could not start")
            if (got >= int(st.get("min_captions", 1)) and done) or failed or time.time() > deadline:
                self.update()
                shot = st.get("screenshot")
                if shot:
                    try:
                        from PIL import ImageGrab

                        ImageGrab.grab().save(shot)
                    except Exception as e:
                        log.warning("screenshot failed: %s", e)
                result = st.get("result")
                if result:
                    import json

                    with open(result, "w", encoding="utf-8") as f:
                        json.dump({"captions": [{"text": c.text, "source": c.source_text,
                                                 "lang": c.source_lang, "latency": c.latency}
                                                for c in self.transcript],
                                   "status": self.status.cget("text"),
                                   "first_start_download": self._dl_shown,
                                   "caption_bar_width": getattr(self, "_width_check", None),
                                   "download_progress_max": round(self._dl_max, 3),
                                   "overlay_text": self.overlay.text.cget("text")}, f, ensure_ascii=False,
                                  indent=1)
                self.engine.stop()
                self.destroy()
                os._exit(0 if got >= int(st.get("min_captions", 1)) else 3)
            self.after(500, check)

        self.after(1000, check)


def run_gui(smoketest: dict | None = None):
    App(smoketest=smoketest).mainloop()
