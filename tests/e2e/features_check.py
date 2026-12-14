"""CI checks for the features added in 1.0.2, run against the packaged app.

1. Text to speech: offline voices for English, French, Spanish, Twi, Ewe and Hausa, plus a
   Windows voice. The French, Spanish and English speech is run back through the app's own
   speech recognition to check that it is understandable.
2. Document translation: Spanish .txt, .docx and .srt files into English.
3. Conversation: a Spanish speaker then an English speaker on one recording; each side must
   come out in the other language, and the translations must be spoken.
4. Voice-over track for a Spanish clip, checked by listening to the track.

Writes results/FEATURES.md and exits 1 if a required check fails.
"""

from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
import wave

import numpy as np

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
from evaluate import chrf  # noqa: E402

SENTENCE = "Good morning. The film starts at eight o'clock tonight, and the tickets are free."
TTS_LANGS = [("en", "English"), ("fr", "French"), ("es", "Spanish"), ("twi", "Twi"), ("Ewe", "Ewe"),
             ("ha", "Hausa")]
CHECK_BY_EAR = {"en", "fr", "es"}

rows: list[tuple[str, str, str, bool]] = []  # (feature, check, result, required)
failed: list[str] = []


def record(feature, check, ok, detail, required=True):
    mark = "pass" if ok else ("FAIL" if required else "warn")
    rows.append((feature, check, f"{mark}: {detail}", required))
    print(f"[{mark}] {feature} / {check}: {detail}", flush=True)
    if required and not ok:
        failed.append(f"{feature} / {check}")


def run(exe, args, out, timeout=900):
    if os.path.exists(out):
        os.remove(out)
    p = subprocess.run([exe, *args, "--out", out], timeout=timeout, capture_output=True, text=True,
                       encoding="utf-8", errors="replace")
    events = []
    try:
        with open(out, encoding="utf-8-sig") as f:
            events = [json.loads(ln) for ln in f if ln.strip().startswith("{")]
    except FileNotFoundError:
        pass
    if p.returncode != 0:
        print(p.stdout[-2000:], p.stderr[-3000:], sep="\n", flush=True)
    return p.returncode, events


def last(events, kind):
    return next((e for e in reversed(events) if e.get("event") == kind), {})


def wav_info(path):
    with wave.open(path, "rb") as w:
        a = np.frombuffer(w.readframes(w.getnframes()), "<i2").astype(np.float32) / 32768
        return len(a) / w.getframerate(), float(np.abs(a).max()) if len(a) else 0.0


def heard(exe, res, wav, lang):
    _, ev = run(exe, ["--file", wav, "--source", lang, "--target", lang, "--speed", "0", "--no-whisper-english"],
                os.path.join(res, os.path.basename(wav) + ".heard.jsonl"))
    return " ".join(e.get("source", "") for e in ev if e.get("event") == "caption")


def check_tts(exe, res):
    rc, ev = run(exe, ["--list-voices"], os.path.join(res, "voices.jsonl"))
    v = last(ev, "voices")
    missing = [r["name"] for r in v.get("languages", []) if not r.get("voice")]
    record("Text to speech", "languages with a voice", rc == 0 and v.get("with_voice", 0) >= 75,
           f"{v.get('with_voice')} of {len(v.get('languages', []))} caption languages; "
           f"no voice yet for: {', '.join(missing)}; "
           f"system voices here: {len(v.get('system', v.get('windows', [])))}")
    for code, name in TTS_LANGS:
        wav = os.path.join(res, f"tts_{code.lower()}.wav")
        rc, ev = run(exe, ["--speak", SENTENCE, "--source", "en", "--target", code, "--voice", "offline",
                           "--wav-out", wav], os.path.join(res, f"tts_{code.lower()}.jsonl"))
        sp = last(ev, "speech")
        ok = rc == 0 and os.path.exists(wav)
        secs, peak = wav_info(wav) if ok else (0, 0)
        ok = ok and secs > 1.5 and peak > 0.05
        detail = f"{secs:.1f}s of speech, took {sp.get('speak_s')}s; text: {sp.get('text', '')[:70]}"
        if ok and code in CHECK_BY_EAR:
            got = heard(exe, res, wav, code)
            score = chrf(got, sp.get("text", ""))
            detail += f"; heard back: \"{got[:70]}\" (match {score:.2f})"
            ok = score >= 0.4
        record("Text to speech", f"{name} offline voice", ok, detail)
    kind = "Mac voice" if sys.platform == "darwin" else "Windows voice"
    names = ", ".join(n for _, n, _ in v.get("system", v.get("windows", []))[:12]) or "none"
    for code, name, by_ear in (("en", "English", False), ("it", "Italian", True)):
        # Italian has no MMS voice, so this shows the computer's own voices filling the gap.
        wav = os.path.join(res, f"tts_system_{code}.wav")
        rc, ev = run(exe, ["--speak", SENTENCE, "--source", "en", "--target", code, "--voice", "system",
                           "--wav-out", wav], os.path.join(res, f"tts_system_{code}.jsonl"))
        sp = last(ev, "speech")
        ok = rc == 0 and os.path.exists(wav) and wav_info(wav)[0] > 1.5
        detail = f"{sp.get('voice')}, {sp.get('seconds')}s"
        if ok and by_ear:
            got = heard(exe, res, wav, code)
            score = chrf(got, sp.get("text", ""))
            detail += f"; heard back: \"{got[:60]}\" (match {score:.2f})"
            ok = score >= 0.4
        if code == "en":
            detail += f"; voices on this computer include: {names}"
        record("Text to speech", f"{kind} ({name})", ok, detail, required=False)


def make_docs(folder):
    import docx

    paras = ["La reunión empieza a las nueve de la mañana.",
             "Por favor, traigan los documentos firmados y una copia del contrato.",
             "",
             "El almuerzo se servirá en el comedor del segundo piso."]
    txt = os.path.join(folder, "carta.txt")
    with open(txt, "w", encoding="utf-8") as f:
        f.write("\n".join(paras) + "\n")
    d = docx.Document()
    d.add_heading("Informe mensual", 1)
    for p in paras:
        if p:
            d.add_paragraph(p)
    t = d.add_table(rows=2, cols=2)
    t.cell(0, 0).text, t.cell(0, 1).text = "Ventas", "Gastos"
    t.cell(1, 0).text, t.cell(1, 1).text = "Muy buenas este mes", "Más altos que el año pasado"
    dx = os.path.join(folder, "informe.docx")
    d.save(dx)
    srt = os.path.join(folder, "pelicula.srt")
    with open(srt, "w", encoding="utf-8") as f:
        f.write("1\n00:00:01,000 --> 00:00:03,500\n¿Dónde está mi hermano?\n\n"
                "2\n00:00:04,000 --> 00:00:06,000\nSalió a comprar pan.\n\n"
                "3\n00:00:07,250 --> 00:00:09,900\nVolverá antes de la cena, no te preocupes.\n")
    return txt, dx, srt


def check_documents(exe, res):
    from langdetect import detect

    folder = os.path.join(res, "docs")
    os.makedirs(folder, exist_ok=True)
    txt, dx, srt = make_docs(folder)
    for path, kind in ((txt, "text file"), (dx, "Word document"), (srt, "subtitle file")):
        rc, ev = run(exe, ["--translate-doc", path, "--target", "en"],
                     os.path.join(res, f"doc_{os.path.basename(path)}.jsonl"))
        d = last(ev, "document")
        out = d.get("path", "")
        ok = rc == 0 and os.path.exists(out)
        detail = "no output"
        if ok:
            if out.endswith(".docx"):
                import docx

                doc = docx.Document(out)
                body = [p.text for p in doc.paragraphs if p.text.strip()]
                cells = [c.text for r in doc.tables[0].rows for c in r.cells]
                text = " ".join(body + cells)
                ok = len(body) == 4 and len(cells) == 4
            else:
                with open(out, encoding="utf-8-sig") as f:
                    text = f.read()
                if out.endswith(".srt"):
                    ok = "00:00:07,250 --> 00:00:09,900" in text and text.count("-->") == 3
            ok = ok and detect(text) == "en"
            detail = f"from {d.get('source_lang')} in {d.get('seconds')}s: {' '.join(text.split())[:110]}"
        record("Documents", kind, ok, detail)


def concat(paths, out, seconds_each):
    parts = []
    for p in paths:
        with wave.open(p, "rb") as w:
            a = np.frombuffer(w.readframes(w.getnframes()), "<i2")
            parts.append(a[: int(seconds_each * w.getframerate())])
            parts.append(np.zeros(16000, "<i2"))
    with wave.open(out, "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(16000)
        w.writeframes(np.concatenate(parts).tobytes())


def check_conversation(exe, res, clips):
    wav = os.path.join(res, "conversation_es_en.wav")
    concat([os.path.join(clips, "scene_es.wav"), os.path.join(clips, "scene_en.wav")], wav, 25)
    speech = os.path.join(res, "conversation_spoken.wav")
    rc, ev = run(exe, ["--file", wav, "--pair", "es,en", "--target", "en", "--speed", "0", "--speak-captions",
                       "--speech-out", speech], os.path.join(res, "conversation.jsonl"))
    caps = [e for e in ev if e.get("event") == "caption"]
    es_to_en = [c for c in caps if c.get("lang") in ("es", "spa_Latn") and c.get("to") == "eng_Latn"]
    en_to_es = [c for c in caps if c.get("lang") in ("en", "eng_Latn") and c.get("to") == "spa_Latn"]
    spoken = [e for e in ev if e.get("event") == "spoken"]
    ok = rc == 0 and len(es_to_en) >= 1 and len(en_to_es) >= 1
    ex = lambda cs: f"\"{cs[0]['source'][:45]}\" → \"{cs[0]['text'][:45]}\"" if cs else "none"  # noqa: E731
    record("Conversation", "each side translated to the other", ok,
           f"Spanish→English {len(es_to_en)} lines, e.g. {ex(es_to_en)}; English→Spanish {len(en_to_es)} lines, "
           f"e.g. {ex(en_to_es)}")
    langs = {e.get("lang") for e in spoken}
    record("Conversation", "translations spoken in the right voice", len(spoken) >= 2 and langs >= {"eng_Latn", "spa_Latn"},
           f"{len(spoken)} lines spoken, languages {sorted(langs)}")


def check_voiceover(exe, res, clips):
    out = os.path.join(res, "scene_es.en.voiceover.m4a")
    rc, ev = run(exe, ["--make-voiceover", os.path.join(clips, "scene_es.wav"), "--target", "en",
                       "--voiceover-out", out], os.path.join(res, "voiceover.jsonl"), timeout=1800)
    v = last(ev, "voiceover")
    ok = rc == 0 and os.path.exists(out)
    record("Voice-over", "track made", ok, f"{os.path.getsize(out) // 1024 if ok else 0} KB in {v.get('seconds')}s")
    if not ok:
        return
    _, ev = run(exe, ["--file", out, "--target", "en", "--speed", "0", "--no-whisper-english"],
                os.path.join(res, "voiceover_heard.jsonl"))
    caps = [e for e in ev if e.get("event") == "caption"]
    en = [c for c in caps if c.get("lang") in ("en", "eng_Latn")]
    with open(os.path.join(clips, "scene_es.json"), encoding="utf-8") as f:
        ref = " ".join(json.load(f)["english"])
    got = " ".join(c.get("source", "") for c in en)
    score = chrf(got, ref)
    record("Voice-over", "English voice heard over the film", len(en) >= max(2, len(caps) // 2) and score > 0.3,
           f"{len(en)} of {len(caps)} lines heard as English, match with the reference translation {score:.2f}: "
           f"\"{got[:90]}\"")


def check_live(exe, res, clips):
    """Needs a sound card. Plays Spanish on the default speaker while the app listens to
    "everything except itself" (Windows process loopback) and reads English captions aloud."""
    import threading
    import time

    import soundcard as sc

    with wave.open(os.path.join(clips, "scene_es.wav"), "rb") as w:
        audio = np.frombuffer(w.readframes(w.getnframes()), "<i2").astype(np.float32) / 32768
    spk = sc.default_speaker()

    def play(seconds):
        time.sleep(3)
        spk.play(audio[: int(seconds * 16000)] * 0.9, samplerate=16000, channels=1)

    out = os.path.join(res, "procloop_capture.jsonl")
    t = threading.Thread(target=play, args=(8,), daemon=True)
    t.start()
    rc, ev = run(exe, ["--capture-test", "12", "--capture-kind", "loopback-others"], out, timeout=120)
    t.join()
    c = last(ev, "capture")
    record("Voice-over", "listen to everything except the app's own voice", rc == 0 and bool(c.get("excludes_self"))
           and c.get("rms", 0) > 0.002, f"process loopback {'on' if c.get('excludes_self') else 'off'}, "
           f"sound level {c.get('rms')}", required=False)
    t = threading.Thread(target=play, args=(len(audio) / 16000,), daemon=True)
    t.start()
    rc, ev = run(exe, ["--listen", str(int(len(audio) / 16000) + 15), "--target", "en", "--speak-captions",
                       "--capture-kind", "loopback"], os.path.join(res, "live_voiceover.jsonl"), timeout=600)
    t.join()
    s = last(ev, "summary")
    caps = [e for e in ev if e.get("event") == "caption"]
    record("Voice-over", "live film voice-over", rc == 0 and s.get("captions", 0) >= 2 and s.get("spoken_lines", 0) >= 1,
           f"{s.get('captions')} captions, {s.get('spoken_lines')} spoken, own voice left out: "
           f"{s.get('excludes_self')}; e.g. \"{caps[0]['text'][:60] if caps else ''}\"", required=False)


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--exe", required=True)
    ap.add_argument("--clips", required=True)
    ap.add_argument("--results", required=True)
    ap.add_argument("--live", action="store_true", help="only the live sound-card checks")
    ap.add_argument("--only", default="", help="comma list of checks to run: tts,documents,conversation,voiceover")
    a = ap.parse_args()
    os.makedirs(a.results, exist_ok=True)
    checks = ((("live", lambda: check_live(a.exe, a.results, a.clips)),) if a.live else (("tts", lambda: check_tts(a.exe, a.results)),
                     ("documents", lambda: check_documents(a.exe, a.results)),
                     ("conversation", lambda: check_conversation(a.exe, a.results, a.clips)),
                     ("voiceover", lambda: check_voiceover(a.exe, a.results, a.clips))))
    only = {x.strip() for x in a.only.split(",") if x.strip()}
    for name, fn in checks:
        if only and name not in only:
            continue
        try:
            fn()
        except Exception as e:
            import traceback

            traceback.print_exc()
            record(name, "ran", False, f"crashed: {e}")
    lines = ["## Speech, documents, conversation and voice-over", "", "| Feature | Check | Result |", "|---|---|---|"]
    lines += [f"| {f} | {c} | {r.replace('|', '/')} |" for f, c, r, _ in rows]
    lines += ["", f"**{len(rows) - len(failed)} of {len(rows)} checks passed.**" if not failed
              else f"**Failed:** {', '.join(failed)}", ""]
    if a.live:
        lines = [f"| {f} | {c} | {r.replace('|', '/')} |" for f, c, r, _ in rows]
    with open(os.path.join(a.results, "FEATURES_LIVE.md" if a.live else "FEATURES.md"), "w", encoding="utf-8") as f:
        f.write("\n".join(lines))
    print("\n".join(lines))
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
