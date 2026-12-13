"""Command-line entry point.

    LiveTranslateCaptions.exe                       start the app (default)
    LiveTranslateCaptions.exe --file film.mkv --target fr --out result.json
    LiveTranslateCaptions.exe --make-srt film.mkv --target es
    LiveTranslateCaptions.exe --list-devices
    LiveTranslateCaptions.exe --capture-test 5
"""

from __future__ import annotations

import argparse
import json
import logging
import os
import sys
import time

from . import __version__
from . import languages as L


def _setup_logging(verbose: bool):
    from .models import data_dir

    handlers: list[logging.Handler] = [logging.FileHandler(os.path.join(data_dir(), "app.log"),
                                                           encoding="utf-8")]
    if sys.stderr is not None:
        handlers.append(logging.StreamHandler())
    logging.basicConfig(level=logging.DEBUG if verbose else logging.INFO,
                        format="%(asctime)s %(levelname)s %(name)s: %(message)s", handlers=handlers)


class _Out:
    """Write to a file and/or stdout (stdout is missing in the windowed .exe)."""

    def __init__(self, path: str | None):
        self.f = open(path, "w", encoding="utf-8") if path else None

    def write(self, obj):
        line = json.dumps(obj, ensure_ascii=False)
        if self.f:
            self.f.write(line + "\n")
            self.f.flush()
        if sys.stdout is not None:
            try:
                print(line, flush=True)
            except Exception:
                pass


def cmd_file(args, out: _Out) -> int:
    from .engine import Engine
    from .pipeline import PipelineConfig

    caps = []

    def on_cap(c):
        if c.kind == "final" and c.text:
            caps.append(c)
            out.write({"event": "caption", "start": round(c.start, 2), "end": round(c.end, 2),
                       "lang": c.source_lang, "source": c.source_text, "text": c.text,
                       "latency_s": round(c.latency, 3), "asr_s": round(c.asr_time, 3),
                       "mt_s": round(c.mt_time, 3)})
        elif c.kind == "partial" and args.partials:
            out.write({"event": "partial", "text": c.text, "latency_s": round(c.latency, 3)})
        elif c.kind == "error":
            out.write({"event": "error", "message": c.message})

    eng = Engine(on_caption=on_cap, on_status=lambda m: out.write({"event": "status", "message": m}))
    t_load = time.perf_counter()
    tgt = L.resolve_target(args.target)
    direct = args.whisper_english and tgt == "eng_Latn"
    eng.load_models(args.model, args.device, need_mt=not direct)
    load_s = time.perf_counter() - t_load
    cfg = PipelineConfig(source_lang=L.resolve_source(args.source), target_lang=tgt,
                         whisper_direct_english=direct, show_partials=args.partials)
    t0 = time.perf_counter()
    src = eng.start(cfg, "file", path=args.file, speed=args.speed)
    src.finished.wait(timeout=24 * 3600)
    eng.stop(flush=True)
    wall = time.perf_counter() - t0
    lat = sorted(c.latency for c in caps)
    summary = {"event": "summary", "captions": len(caps), "model_load_s": round(load_s, 2),
               "wall_s": round(wall, 2), "device": getattr(eng.asr, "device", "?"),
               "languages": sorted({c.source_lang for c in caps if c.source_lang}),
               "latency_median_s": round(lat[len(lat) // 2], 3) if lat else None,
               "latency_p90_s": round(lat[int(len(lat) * 0.9) - 1 if len(lat) > 1 else 0], 3) if lat else None,
               "latency_max_s": round(lat[-1], 3) if lat else None}
    out.write(summary)
    return 0 if caps else 2


def cmd_listen(args, out: _Out) -> int:
    """Headless live mode: capture system audio (or mic) for N seconds and print captions."""
    from .engine import Engine
    from .pipeline import PipelineConfig

    caps = []

    def on_cap(c):
        if c.kind == "final" and c.text:
            caps.append(c)
            out.write({"event": "caption", "start": round(c.start, 2), "end": round(c.end, 2),
                       "lang": c.source_lang, "source": c.source_text, "text": c.text,
                       "latency_s": round(c.latency, 3)})
        elif c.kind == "error":
            out.write({"event": "error", "message": c.message})

    eng = Engine(on_caption=on_cap, on_status=lambda m: out.write({"event": "status", "message": m}))
    tgt = L.resolve_target(args.target)
    eng.load_models(args.model, args.device, need_mt=True)
    cfg = PipelineConfig(source_lang=L.resolve_source(args.source), target_lang=tgt, show_partials=False)
    src = eng.start(cfg, args.capture_kind, device_id=args.audio_device)
    if args.ready_file:
        open(args.ready_file, "w").close()
    out.write({"event": "listening", "kind": args.capture_kind, "seconds": args.listen})
    time.sleep(args.listen)
    eng.stop(flush=True)
    lat = sorted(c.latency for c in caps)
    out.write({"event": "summary", "captions": len(caps),
               "audio_seconds": round(src.seconds_in, 1), "audio_peak": round(src.peak, 4),
               "latency_median_s": round(lat[len(lat) // 2], 3) if lat else None})
    return 0 if caps else 2


def cmd_make_srt(args, out: _Out) -> int:
    from .engine import Engine
    from .subtitles import make_subtitles

    eng = Engine(on_caption=lambda c: None, on_status=lambda m: out.write({"event": "status", "message": m}))
    eng.load_models(args.model, args.device, need_mt=True)
    t0 = time.perf_counter()
    path = make_subtitles(eng.asr, eng.translator, args.make_srt, L.resolve_target(args.target),
                          L.resolve_source(args.source), out_path=args.srt_out,
                          include_original=args.with_original)
    out.write({"event": "srt", "path": path, "seconds": round(time.perf_counter() - t0, 2)})
    return 0


def cmd_capture_test(args, out: _Out) -> int:
    import numpy as np

    from .audio import SoundcardSource, list_devices

    devs = list_devices()
    out.write({"event": "devices", "devices": [d.__dict__ for d in devs]})
    chunks = []
    src = SoundcardSource(kind=args.capture_kind, device_id=args.audio_device)
    errs = []
    src.start(chunks.append, on_error=errs.append)
    time.sleep(args.capture_test)
    src.stop()
    audio = np.concatenate(chunks) if chunks else np.zeros(0, np.float32)
    rms = float(np.sqrt(np.mean(audio ** 2))) if len(audio) else 0.0
    out.write({"event": "capture", "kind": args.capture_kind, "seconds_captured": round(len(audio) / 16000, 2),
               "rms": round(rms, 5), "errors": errs})
    if args.capture_save and len(audio):
        import wave

        with wave.open(args.capture_save, "wb") as w:
            w.setnchannels(1)
            w.setsampwidth(2)
            w.setframerate(16000)
            w.writeframes((np.clip(audio, -1, 1) * 32767).astype("<i2").tobytes())
    return 0 if not errs else 4


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog="LiveTranslateCaptions", description="Live translated captions")
    p.add_argument("--version", action="version", version=__version__)
    p.add_argument("--file", help="caption a media file instead of live audio (prints JSON lines)")
    p.add_argument("--make-srt", metavar="MEDIA", help="write a translated .srt subtitle file for MEDIA")
    p.add_argument("--srt-out", help="where to write the .srt (default: next to the media)")
    p.add_argument("--with-original", action="store_true", help="put the original line under each subtitle")
    p.add_argument("--target", default="en", help="caption language (code like fr, or name like French)")
    p.add_argument("--source", default="auto", help="spoken language (default auto-detect)")
    p.add_argument("--model", default="auto", help="auto | tiny | base | small | medium | large-v3-turbo")
    p.add_argument("--device", default="auto", help="auto | cpu | cuda")
    p.add_argument("--speed", type=float, default=1.0, help="file playback speed (1 = real time, 0 = max)")
    p.add_argument("--partials", action="store_true", help="also print in-progress captions")
    p.add_argument("--whisper-english", action="store_true", help="use Whisper's direct English translation")
    p.add_argument("--out", help="also write JSON lines to this file")
    p.add_argument("--list-devices", action="store_true")
    p.add_argument("--list-languages", action="store_true")
    p.add_argument("--download-models", action="store_true", help="download the chosen models and exit")
    p.add_argument("--capture-test", type=float, metavar="SECONDS", help="record system audio and report level")
    p.add_argument("--listen", type=float, metavar="SECONDS",
                   help="caption live system audio for SECONDS without the window (prints JSON lines)")
    p.add_argument("--ready-file", help="(testing) touch this file once listening has started")
    p.add_argument("--audio-device", default=None, help="speaker/microphone id from --list-devices")
    p.add_argument("--capture-kind", default="loopback", choices=["loopback", "microphone"])
    p.add_argument("--capture-save", help="save captured audio to this .wav")
    p.add_argument("--gui-smoketest", metavar="MEDIA", help="(testing) run the GUI on a file, then exit")
    p.add_argument("--screenshot", help="(testing) screenshot path for --gui-smoketest")
    p.add_argument("--seconds", type=float, default=90, help="(testing) time limit for --gui-smoketest")
    p.add_argument("-v", "--verbose", action="store_true")
    return p


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    _setup_logging(args.verbose)
    if sys.platform == "win32" and not (args.file or args.make_srt or args.list_languages):
        from .audio import preload_soundcard

        preload_soundcard()
    out = _Out(None if args.gui_smoketest else args.out)
    try:
        if args.list_languages:
            out.write({"spoken": L.source_choices(), "captions": L.target_choices()})
            return 0
        if args.list_devices:
            from .audio import list_devices

            out.write({"devices": [d.__dict__ for d in list_devices()]})
            return 0
        if args.download_models:
            from .models import ASR_MODELS, MT_MODELS, ensure_model, resolve_asr_model

            for spec in (ASR_MODELS[resolve_asr_model(args.model, args.device)], MT_MODELS["nllb-600m"]):
                out.write({"event": "model", "path": ensure_model(spec, lambda m: None)})
            return 0
        if args.capture_test:
            return cmd_capture_test(args, out)
        if args.file:
            return cmd_file(args, out)
        if args.listen:
            return cmd_listen(args, out)
        if args.make_srt:
            return cmd_make_srt(args, out)
        from .ui import run_gui

        smoke = None
        if args.gui_smoketest:
            smoke = {"file": args.gui_smoketest, "target": args.target, "model": args.model,
                     "screenshot": args.screenshot, "seconds": args.seconds, "result": args.out}
        run_gui(smoke)
        return 0
    except Exception as e:
        logging.exception("fatal")
        out.write({"event": "error", "message": str(e)})
        if sys.stdout is None and not args.out:  # windowed app: show the error
            try:
                import tkinter.messagebox as mb

                mb.showerror("Live Translate Captions", str(e))
            except Exception:
                pass
        return 1
