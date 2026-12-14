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
APP_TITLE = "Live Translate Captions"


# --------------------------------------------------------------------------- Windows helpers
def enable_dpi_awareness():
    if IS_WIN:
        try:
            import ctypes

            ctypes.windll.shcore.SetProcessDpiAwareness(1)
        except Exception:
            pass


def set_click_through(win: tk.Toplevel, enabled: bool) -> bool:
    """Let mouse clicks pass through the caption bar to the video underneath (Windows)."""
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

    def __init__(self, master, settings: Settings):
        super().__init__(master)
        self.s = settings
        self.overrideredirect(True)
        self.attributes("-topmost", True)
        self.configure(bg=self.BG)
        self.apply_opacity()
        sw, sh = self.winfo_screenwidth(), self.winfo_screenheight()
        w = min(self.s.overlay_w, sw - 40)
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
        self.grip = tk.Label(self, text="◢", bg=self.BG, fg="#666666", cursor="size_nw_se" if IS_WIN else "bottom_right_corner")
        self.grip.place(relx=1.0, rely=1.0, anchor="se")
        self.lang_tag = tk.Label(self, text="", bg=self.BG, fg="#777777", font=("Segoe UI", 9))
        self.lang_tag.place(x=6, y=2)

        self.history: deque[tuple[str, str]] = deque(maxlen=max(1, self.s.lines))
        self.partial: tuple[str, str] | None = None
        self.text.configure(text="Captions will appear here")

        for w_ in (self, self.body, self.text, self.orig, self.lang_tag):
            w_.bind("<ButtonPress-1>", self._start_move)
            w_.bind("<B1-Motion>", self._on_move)
            w_.bind("<ButtonRelease-1>", self._end_drag)
        self.grip.bind("<ButtonPress-1>", self._start_resize)
        self.grip.bind("<B1-Motion>", self._on_resize)
        self.grip.bind("<ButtonRelease-1>", self._end_drag)
        self.bind("<Configure>", lambda e: self._rewrap())
        self.after(300, lambda: set_click_through(self, self.s.click_through))
        self._keep_on_top()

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

    def _start_resize(self, e):
        self._rw, self._rh, self._rx, self._ry = self.winfo_width(), self.winfo_height(), e.x_root, e.y_root

    def _on_resize(self, e):
        w = max(320, self._rw + e.x_root - self._rx)
        h = max(70, self._rh + e.y_root - self._ry)
        self.geometry(f"{w}x{h}")

    def _end_drag(self, _e=None):
        self.s.overlay_x, self.s.overlay_y = self.winfo_x(), self.winfo_y()
        self.s.overlay_w, self.s.overlay_h = self.winfo_width(), self.winfo_height()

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
        self._build()
        self.overlay = CaptionOverlay(self, self.s)
        self.protocol("WM_DELETE_WINDOW", self._quit)
        self.after(40, self._poll)
        if smoketest:
            self.after(500, self._run_smoketest)

    # ---------------------------------------------------------------- layout
    def _build(self):
        pad = dict(padx=10, pady=4)
        root = ttk.Frame(self, padding=12)
        root.grid(sticky="nsew")
        r = 0
        ttk.Label(root, text=APP_TITLE, font=("Segoe UI", 14, "bold")).grid(row=r, column=0, columnspan=3,
                                                                            sticky="w")
        r += 1
        ttk.Label(root, text="Listens to your computer's sound and shows translated captions.",
                  foreground="#555").grid(row=r, column=0, columnspan=3, sticky="w", pady=(0, 8))

        r += 1
        ttk.Label(root, text="Listen to").grid(row=r, column=0, sticky="w", **pad)
        self.src_kind = tk.StringVar(value=self.s.audio_source)
        kind_box = ttk.Combobox(root, state="readonly", width=34, values=[
            "System audio (what you hear)", "Microphone"])
        kind_box.current(0 if self.s.audio_source == "loopback" else 1)
        kind_box.bind("<<ComboboxSelected>>", lambda e: self._on_kind(kind_box.current()))
        kind_box.grid(row=r, column=1, columnspan=2, sticky="we", **pad)

        r += 1
        ttk.Label(root, text="Device").grid(row=r, column=0, sticky="w", **pad)
        self.dev_box = ttk.Combobox(root, state="readonly", width=34)
        self.dev_box.grid(row=r, column=1, columnspan=2, sticky="we", **pad)
        self._refresh_devices()

        r += 1
        ttk.Label(root, text="Spoken language").grid(row=r, column=0, sticky="w", **pad)
        self._src_choices = L.source_choices()
        self.src_box = ttk.Combobox(root, state="readonly", width=34,
                                    values=[n for _, n in self._src_choices])
        self.src_box.current(self._index(self._src_choices, self.s.source_lang))
        self.src_box.grid(row=r, column=1, columnspan=2, sticky="we", **pad)

        r += 1
        ttk.Label(root, text="Captions in").grid(row=r, column=0, sticky="w", **pad)
        self._tgt_choices = L.target_choices()
        self.tgt_box = ttk.Combobox(root, state="readonly", width=34,
                                    values=[n for _, n in self._tgt_choices])
        self.tgt_box.current(self._index(self._tgt_choices, self.s.target_lang))
        self.tgt_box.grid(row=r, column=1, columnspan=2, sticky="we", **pad)

        r += 1
        ttk.Label(root, text="Speech model").grid(row=r, column=0, sticky="w", **pad)
        self._asr_keys = ["auto"] + list(ASR_MODELS)
        self.asr_box = ttk.Combobox(root, state="readonly", width=34,
                                    values=[AUTO_ASR_LABEL] + [ASR_MODELS[k].label for k in ASR_MODELS])
        self.asr_box.current(self._asr_keys.index(self.s.asr_model) if self.s.asr_model in self._asr_keys else 0)
        self.asr_box.grid(row=r, column=1, columnspan=2, sticky="we", **pad)

        r += 1
        ttk.Label(root, text="Processor").grid(row=r, column=0, sticky="w", **pad)
        self._dev_opts = [("auto", "Automatic (use NVIDIA GPU if present)"), ("cpu", "CPU only"),
                          ("cuda", "NVIDIA GPU")]
        self.cpu_box = ttk.Combobox(root, state="readonly", width=34, values=[n for _, n in self._dev_opts])
        self.cpu_box.current(self._index(self._dev_opts, self.s.compute_device))
        self.cpu_box.grid(row=r, column=1, columnspan=2, sticky="we", **pad)

        r += 1
        opts = ttk.Frame(root)
        opts.grid(row=r, column=0, columnspan=3, sticky="w", padx=6, pady=(6, 0))
        self.v_orig = tk.BooleanVar(value=self.s.show_original)
        self.v_partial = tk.BooleanVar(value=self.s.show_partials)
        self.v_click = tk.BooleanVar(value=self.s.click_through)
        self.v_lock = tk.BooleanVar(value=self.s.lock_language)
        self.v_direct = tk.BooleanVar(value=self.s.whisper_direct_english)
        ttk.Checkbutton(opts, text="Also show the original words", variable=self.v_orig,
                        command=self._apply_style).grid(row=0, column=0, sticky="w")
        ttk.Checkbutton(opts, text="Show words while the sentence is still being spoken",
                        variable=self.v_partial).grid(row=1, column=0, sticky="w")
        ttk.Checkbutton(opts, text="Let clicks pass through the caption bar", variable=self.v_click,
                        command=self._apply_click).grid(row=2, column=0, sticky="w")
        ttk.Checkbutton(opts, text="Keep the detected language once sure (steadier for films)",
                        variable=self.v_lock).grid(row=3, column=0, sticky="w")
        ttk.Checkbutton(opts, text="English captions: let Whisper translate directly (faster)",
                        variable=self.v_direct).grid(row=4, column=0, sticky="w")

        r += 1
        sl = ttk.Frame(root)
        sl.grid(row=r, column=0, columnspan=3, sticky="we", padx=10, pady=(8, 0))
        ttk.Label(sl, text="Text size").grid(row=0, column=0, sticky="w")
        self.v_font = tk.IntVar(value=self.s.font_size)
        ttk.Scale(sl, from_=12, to=60, variable=self.v_font, length=220,
                  command=lambda v: self._apply_style()).grid(row=0, column=1, padx=8)
        ttk.Label(sl, text="Background").grid(row=1, column=0, sticky="w")
        self.v_alpha = tk.DoubleVar(value=self.s.bg_opacity)
        ttk.Scale(sl, from_=0.3, to=1.0, variable=self.v_alpha, length=220,
                  command=lambda v: self._apply_style()).grid(row=1, column=1, padx=8)
        ttk.Label(sl, text="Lines").grid(row=2, column=0, sticky="w")
        self.v_lines = tk.IntVar(value=self.s.lines)
        ttk.Spinbox(sl, from_=1, to=4, textvariable=self.v_lines, width=4,
                    command=self._apply_style).grid(row=2, column=1, sticky="w", padx=8)

        r += 1
        btns = ttk.Frame(root)
        btns.grid(row=r, column=0, columnspan=3, sticky="we", pady=(12, 4))
        self.start_btn = ttk.Button(btns, text="▶  Start live captions", command=self.toggle)
        self.start_btn.grid(row=0, column=0, sticky="we", ipady=6, padx=(10, 6))
        ttk.Button(btns, text="Make subtitle file…", command=self._make_srt).grid(row=0, column=1, padx=6)
        ttk.Button(btns, text="Save transcript…", command=self._save_transcript).grid(row=0, column=2, padx=6)
        btns.columnconfigure(0, weight=1)

        r += 1
        self.status = ttk.Label(root, text="Pick your languages, then press Start.", foreground="#333",
                                wraplength=430)
        self.status.grid(row=r, column=0, columnspan=3, sticky="w", padx=10, pady=(6, 0))
        r += 1
        ttk.Label(root, text=f"v{__version__} · models are saved in {data_dir()}", foreground="#888",
                  font=("Segoe UI", 8), wraplength=430).grid(row=r, column=0, columnspan=3, sticky="w",
                                                             padx=10, pady=(4, 0))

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
        s.click_through = self.v_click.get()
        s.lock_language = self.v_lock.get()
        s.whisper_direct_english = self.v_direct.get()
        s.font_size = int(self.v_font.get())
        s.bg_opacity = round(float(self.v_alpha.get()), 2)
        try:
            s.lines = int(self.v_lines.get())
        except (tk.TclError, ValueError):
            pass

    def _apply_style(self):
        self._collect()
        self.overlay.apply_style()

    def _apply_click(self):
        self._collect()
        set_click_through(self.overlay, self.s.click_through)

    # ---------------------------------------------------------------- start / stop
    def toggle(self):
        if self._busy:
            return
        if self.engine.running:
            self.engine.stop()
            self.start_btn.configure(text="▶  Start live captions")
            self.set_status("Stopped.")
            return
        self._collect()
        self.s.save()
        self.start_live()

    def start_live(self, file_path: str | None = None, speed: float = 1.0):
        self._busy = True
        self.start_btn.configure(text="Starting…")
        self.transcript.clear()
        self.overlay.clear()
        self.overlay.deiconify()
        s = self.s

        def work():
            try:
                need_mt = not (s.whisper_direct_english and s.target_lang == "eng_Latn")
                self.engine.load_models(s.asr_model, s.compute_device, need_mt=need_mt)
                cfg = config_from_settings(s)
                kind = "file" if file_path else s.audio_source
                self.engine.start(cfg, kind, device_id=s.device_id, path=file_path, speed=speed)
                self.events.put(("started", None))
            except Exception as e:
                log.exception("start failed")
                self.events.put(("failed", str(e)))

        threading.Thread(target=work, daemon=True).start()

    def set_status(self, msg: str):
        self.status.configure(text=msg)

    def _poll(self):
        try:
            while True:
                kind, payload = self.events.get_nowait()
                if kind == "cap":
                    cap: Caption = payload
                    if cap.kind == "error":
                        self.set_status(f"Problem: {cap.message}")
                        continue
                    self.overlay.show_caption(cap)
                    if cap.kind == "final" and cap.text:
                        self.transcript.append(cap)
                        self.set_status(f"Listening… heard {L.language_name(cap.source_lang)} "
                                        f"(caption ready {cap.latency:.1f}s after the pause)")
                elif kind == "status":
                    self.set_status(payload)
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
        self.destroy()

    # ---------------------------------------------------------------- automated GUI check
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
        self.start_live(file_path=st["file"], speed=1.0)
        deadline = time.time() + float(st.get("seconds", 60))

        def check():
            got = len(self.transcript)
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
                                   "overlay_text": self.overlay.text.cget("text")}, f, ensure_ascii=False,
                                  indent=1)
                self.engine.stop()
                self.destroy()
                os._exit(0 if got >= int(st.get("min_captions", 1)) else 3)
            self.after(500, check)

        self.after(1000, check)


def run_gui(smoketest: dict | None = None):
    App(smoketest=smoketest).mainloop()
