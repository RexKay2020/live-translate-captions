"""Command-line entry point.

    LiveTranslateCaptions.exe                       start the app (default)
    LiveTranslateCaptions.exe --file film.mkv --target fr --out result.json
    LiveTranslateCaptions.exe --make-srt film.mkv --target es
    LiveTranslateCaptions.exe --list-devices
    LiveTranslateCaptions.exe --capture-test 5
    LiveTranslateCaptions.exe --speak "Good morning" --target tw --wav-out hello.wav
    LiveTranslateCaptions.exe --translate-doc report.docx --target fr
    LiveTranslateCaptions.exe --make-voiceover film.mkv --target en
    LiveTranslateCaptions.exe --listen 60 --pair en,fr --capture-kind microphone --speak-captions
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
            out.write({"event": "caption", "seg": c.seg_id, "start": round(c.start, 2), "end": round(c.end, 2),
                       "lang": c.source_lang, "to": c.target_lang, "source": c.source_text, "text": c.text,
                       "latency_s": round(c.latency, 3), "asr_s": round(c.asr_time, 3),
                       "mt_s": round(c.mt_time, 3)})
        elif c.kind == "partial" and args.partials:
            out.write({"event": "partial", "seg": c.seg_id, "text": c.text, "end": round(c.end, 2),
                       "latency_s": round(c.latency, 3), "asr_s": round(c.asr_time, 3)})
        elif c.kind == "error":
            out.write({"event": "error", "message": c.message})

    eng = Engine(on_caption=on_cap, on_status=lambda m: out.write({"event": "status", "message": m}))
    t_load = time.perf_counter()
    tgt = L.resolve_target(args.target)
    pair = _pair(args)
    direct = args.whisper_english and (tgt == "eng_Latn" or (pair is not None and "eng_Latn" in pair))
    eng.load_models(args.model, args.device, need_mt=not direct or pair is not None)
    if args.partials:
        if args.partial_model:
            eng.load_partial_model(None if args.partial_model == "none" else args.partial_model, args.device)
        else:
            eng.prepare_partials(args.model, args.device, True)
    timeline: list = []
    speak = _speak_opts(args, timeline)
    if speak:
        for lang in (pair or (tgt,)):
            eng.get_tts().prepare(lang, args.voice)
    load_s = time.perf_counter() - t_load
    cfg = PipelineConfig(source_lang=L.resolve_source(args.source), target_lang=tgt,
                         whisper_direct_english=args.whisper_english, show_partials=args.partials and not pair,
                         pair=pair)
    _apply_tuning(cfg, args.tune)
    t0 = time.perf_counter()
    src = eng.start(cfg, "file", path=args.file, speed=args.speed, speak=speak)
    src.finished.wait(timeout=24 * 3600)
    eng.stop(flush=True)
    if speak and args.speech_out:
        _write_timeline(args.speech_out, timeline, out)
    wall = time.perf_counter() - t0
    lat = sorted(c.latency for c in caps)
    summary = {"event": "summary", "captions": len(caps), "model_load_s": round(load_s, 2),
               "wall_s": round(wall, 2), "device": getattr(eng.asr, "device", "?"),
               "threads": getattr(eng.asr, "cpu_threads", None),
               "quick_partials": eng.partial_asr is not None,
               "languages": sorted({c.source_lang for c in caps if c.source_lang}),
               "latency_median_s": round(lat[len(lat) // 2], 3) if lat else None,
               "latency_p90_s": round(lat[int(len(lat) * 0.9) - 1 if len(lat) > 1 else 0], 3) if lat else None,
               "latency_max_s": round(lat[-1], 3) if lat else None}
    out.write(summary)
    return 0 if caps else 2


def _apply_tuning(cfg, tune: str | None):
    """(testing) --tune soft_after=4,max_segment=8,final_beam=5: try other timing and accuracy settings."""
    if not tune:
        return
    for item in tune.split(","):
        key, _, val = item.partition("=")
        key = key.strip()
        if hasattr(cfg.segmenter, key):
            setattr(cfg.segmenter, key, float(val))
        elif hasattr(cfg, key):
            setattr(cfg, key, type(getattr(cfg, key))(float(val)))
        else:
            raise SystemExit(f"unknown --tune setting: {key}")


def _speak_opts(args, timeline=None):
    """Options for reading captions aloud. With a timeline (file mode), speech is collected, not played."""
    if not args.speak_captions:
        return None
    opts = {"voice": args.voice, "rate": args.speech_rate}
    if timeline is not None:
        def sink(sp, c):
            timeline.append((c.end, sp, c))

        opts["sink"] = sink
    return opts


def _write_timeline(path, timeline, out):
    """Put spoken lines on one track at the time each caption was ready (for tests and checks)."""
    import numpy as np

    from .tts import resample, write_wav

    rate = 16000
    end = max((t + len(sp.audio) / sp.rate for t, sp, _ in timeline), default=0) + 1
    track = np.zeros(int(end * rate) + 1, np.float32)
    cursor = 0
    for t, sp, c in sorted(timeline, key=lambda x: x[0]):
        a = resample(sp.audio, sp.rate, rate)
        s = max(int(t * rate), cursor)
        if s + len(a) > len(track):
            track = np.concatenate([track, np.zeros(s + len(a) - len(track), np.float32)])
        track[s:s + len(a)] += a
        cursor = s + len(a)
        out.write({"event": "spoken", "at": round(s / rate, 2), "seconds": round(len(a) / rate, 2),
                   "lang": c.target_lang, "text": c.text, "voice": sp.voice})
    write_wav(path, track, rate)


def _pair(args):
    if not args.pair:
        return None
    a, _, b = args.pair.partition(",")
    return L.resolve_target(a.strip()), L.resolve_target(b.strip())


def cmd_listen(args, out: _Out) -> int:
    """Headless live mode: capture system audio (or mic) for N seconds and print captions."""
    from .engine import Engine
    from .pipeline import PipelineConfig

    caps = []

    def on_cap(c):
        if c.kind == "final" and c.text:
            caps.append(c)
            out.write({"event": "caption", "seg": c.seg_id, "start": round(c.start, 2), "end": round(c.end, 2),
                       "lang": c.source_lang, "to": c.target_lang, "source": c.source_text, "text": c.text,
                       "latency_s": round(c.latency, 3)})
        elif c.kind == "error":
            out.write({"event": "error", "message": c.message})

    eng = Engine(on_caption=on_cap, on_status=lambda m: out.write({"event": "status", "message": m}))
    tgt = L.resolve_target(args.target)
    pair = _pair(args)
    eng.load_models(args.model, args.device, need_mt=True)
    speak = _speak_opts(args)
    if speak:
        speak["output"] = args.speech_device
        for lang in (pair or (tgt,)):
            eng.get_tts().prepare(lang, args.voice)
    cfg = PipelineConfig(source_lang=L.resolve_source(args.source), target_lang=tgt, show_partials=False,
                         whisper_direct_english=args.whisper_english, pair=pair)
    src = eng.start(cfg, args.capture_kind, device_id=args.audio_device, speak=speak)
    player = eng.player
    if args.ready_file:
        open(args.ready_file, "w").close()
    out.write({"event": "listening", "kind": args.capture_kind, "seconds": args.listen})
    time.sleep(args.listen)
    eng.stop(flush=True)
    lat = sorted(c.latency for c in caps)
    out.write({"event": "summary", "captions": len(caps),
               "audio_seconds": round(src.seconds_in, 1), "audio_peak": round(src.peak, 4),
               "excludes_self": getattr(src, "excludes_self", None),
               "spoken_lines": len(player.played) if player else 0,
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


def cmd_speak(args, out: _Out) -> int:
    """Translate a piece of text and read it aloud (or save it as a .wav)."""
    from .documents import detect_language
    from .engine import Engine
    from .tts import Player, write_wav

    eng = Engine(on_caption=lambda c: None, on_status=lambda m: out.write({"event": "status", "message": m}))
    tgt = L.resolve_target(args.target)
    src = L.resolve_target(args.source) if args.source not in (None, "", L.AUTO) else detect_language(args.speak)
    text = args.speak
    t0 = time.perf_counter()
    if src and src != tgt:
        text = eng.load_translator(args.device).translate(args.speak, src, tgt)
    t1 = time.perf_counter()
    tts = eng.get_tts()
    sp = tts.synth(text, tgt, args.voice, args.speech_rate)
    t2 = time.perf_counter()
    res = {"event": "speech", "source_lang": src, "text": text, "voice": tts.voice_name(tgt, args.voice),
           "seconds": round(len(sp.audio) / sp.rate, 2), "rate": sp.rate,
           "peak": round(float(abs(sp.audio).max()) if len(sp.audio) else 0.0, 3),
           "translate_s": round(t1 - t0, 2), "speak_s": round(t2 - t1, 2)}
    if args.wav_out:
        write_wav(args.wav_out, sp.audio, sp.rate)
        res["wav"] = args.wav_out
    out.write(res)
    if args.play:
        p = Player(device_id=args.speech_device)
        p.start()
        p.say(sp)
        time.sleep(0.2)
        p.wait_idle(120)
        p.stop()
    return 0 if len(sp.audio) else 2


def cmd_list_voices(args, out: _Out) -> int:
    from .tts import TTS, find_voice

    tts = TTS()
    rows = []
    for code, name in L.target_choices():
        c = tts.choose(code, args.voice)
        rows.append({"code": code, "name": name, "voice": c[0] if c else None,
                     "downloaded": bool(c and c[0] == "mms" and find_voice(c[1]))})
    out.write({"event": "voices", "windows": tts.windows_voices(), "system": tts.windows_voices(),
               "platform": sys.platform, "languages": rows,
               "with_voice": sum(1 for r in rows if r["voice"])})
    return 0


def cmd_translate_doc(args, out: _Out) -> int:
    from .documents import translate_document
    from .engine import Engine

    eng = Engine(on_caption=lambda c: None, on_status=lambda m: out.write({"event": "status", "message": m}))
    tr = eng.load_translator(args.device)
    t0 = time.perf_counter()
    path, src = translate_document(tr, args.translate_doc, L.resolve_target(args.target),
                                   L.resolve_target(args.source) if args.source not in (None, "", L.AUTO) else L.AUTO,
                                   out=args.doc_out)
    out.write({"event": "document", "path": path, "source_lang": src, "seconds": round(time.perf_counter() - t0, 2)})
    return 0


def cmd_make_voiceover(args, out: _Out) -> int:
    from .dub import make_voiceover
    from .engine import Engine

    eng = Engine(on_caption=lambda c: None, on_status=lambda m: out.write({"event": "status", "message": m}))
    tgt = L.resolve_target(args.target)
    eng.load_models(args.model, args.device, need_mt=True)
    t0 = time.perf_counter()
    path = make_voiceover(eng.asr, eng.translator, eng.get_tts(), args.make_voiceover, tgt,
                          L.resolve_source(args.source), out_path=args.voiceover_out, voice=args.voice)
    out.write({"event": "voiceover", "path": path, "seconds": round(time.perf_counter() - t0, 2)})
    return 0


def cmd_capture_test(args, out: _Out) -> int:
    import numpy as np

    from .audio import SoundcardSource, list_devices

    devs = list_devices()
    out.write({"event": "devices", "devices": [d.__dict__ for d in devs]})
    chunks = []
    if args.capture_kind == "loopback-others":
        from .audio import OthersLoopbackSource

        src = OthersLoopbackSource(device_id=args.audio_device)
    else:
        src = SoundcardSource(kind=args.capture_kind, device_id=args.audio_device)
    errs = []
    src.start(chunks.append, on_error=errs.append)
    time.sleep(args.capture_test)
    src.stop()
    audio = np.concatenate(chunks) if chunks else np.zeros(0, np.float32)
    rms = float(np.sqrt(np.mean(audio ** 2))) if len(audio) else 0.0
    out.write({"event": "capture", "kind": args.capture_kind, "excludes_self": getattr(src, "excludes_self", None),
               "seconds_captured": round(len(audio) / 16000, 2),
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
    p.add_argument("--partial-model", default=None, help="quick model for in-progress words (default: tiny beside Base or Small on the CPU; none = off)")
    p.add_argument("--tune", help="(testing) timing/accuracy settings, e.g. soft_after=4,final_beam=5")
    p.add_argument("--whisper-english", action=argparse.BooleanOptionalAction, default=True,
                   help="English captions: let Whisper translate directly (default; --no-whisper-english "
                        "uses the translation model instead)")
    p.add_argument("--out", help="also write JSON lines to this file")
    p.add_argument("--list-devices", action="store_true")
    p.add_argument("--list-languages", action="store_true")
    p.add_argument("--download-models", action="store_true", help="download the chosen models and exit")
    p.add_argument("--capture-test", type=float, metavar="SECONDS", help="record system audio and report level")
    p.add_argument("--listen", type=float, metavar="SECONDS",
                   help="caption live system audio for SECONDS without the window (prints JSON lines)")
    p.add_argument("--ready-file", help="(testing) touch this file once listening has started")
    p.add_argument("--audio-device", default=None, help="speaker/microphone id from --list-devices")
    p.add_argument("--capture-kind", default="loopback", choices=["loopback", "microphone", "loopback-others"])
    p.add_argument("--speak", metavar="TEXT", help="translate TEXT into --target and read it aloud")
    p.add_argument("--wav-out", help="save the speech from --speak to this .wav")
    p.add_argument("--play", action="store_true", help="play the speech from --speak on the speakers")
    p.add_argument("--voice", default="auto", choices=["auto", "offline", "windows", "system", "mac"],
                   help="auto | offline (Meta MMS) | system (the computer's own voices; windows and mac mean the same)")
    p.add_argument("--speech-rate", type=float, default=1.0, help="speaking speed (1 = normal)")
    p.add_argument("--speech-device", default=None, help="speaker id to talk on (default speaker)")
    p.add_argument("--speak-captions", action="store_true", help="read the captions aloud (voice-over)")
    p.add_argument("--speech-out", help="(file mode) save the spoken captions as one .wav instead of playing")
    p.add_argument("--pair", metavar="A,B", help="conversation: two languages, each translated to the other")
    p.add_argument("--list-voices", action="store_true")
    p.add_argument("--translate-doc", metavar="FILE", help="translate a .txt, .docx, .srt or .vtt file")
    p.add_argument("--doc-out", help="where to write the translated document")
    p.add_argument("--make-voiceover", metavar="MEDIA", help="make a translated voice-over sound track (.m4a)")
    p.add_argument("--voiceover-out", help="where to write the voice-over track")
    p.add_argument("--capture-save", help="save captured audio to this .wav")
    p.add_argument("--gui-smoketest", metavar="MEDIA", help="(testing) run the GUI on a file, then exit")
    p.add_argument("--screenshot", help="(testing) screenshot path for --gui-smoketest")
    p.add_argument("--download-screenshot", help="(testing) screenshot of the first-start download bar")
    p.add_argument("--seconds", type=float, default=90, help="(testing) time limit for --gui-smoketest")
    p.add_argument("-v", "--verbose", action="store_true")
    return p


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    _setup_logging(args.verbose)
    if sys.platform == "win32" and not ((args.file and not args.speak_captions) or args.make_srt
                                        or args.list_languages or args.translate_doc):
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
        if args.speak:
            return cmd_speak(args, out)
        if args.list_voices:
            return cmd_list_voices(args, out)
        if args.translate_doc:
            return cmd_translate_doc(args, out)
        if args.make_voiceover:
            return cmd_make_voiceover(args, out)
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
                     "screenshot": args.screenshot, "seconds": args.seconds, "result": args.out,
                     "download_screenshot": args.download_screenshot}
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
