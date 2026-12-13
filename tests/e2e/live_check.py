"""Live system-audio test for CI.

Plays a real foreign-language clip through a speaker with the soundcard library (so we know
exactly which device gets the sound), while the packaged app listens to that speaker's
"what you hear" loopback. Step 1 finds a speaker whose loopback really carries sound;
step 2 runs the app in live mode on it and checks that translated captions come out.
"""

from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
import threading
import time
import wave

import numpy as np


def load_wav(path: str) -> tuple[np.ndarray, int]:
    with wave.open(path, "rb") as w:
        rate = w.getframerate()
        data = np.frombuffer(w.readframes(w.getnframes()), dtype="<i2").astype(np.float32) / 32768
    return data, rate


def play(speaker_id: str, audio: np.ndarray, rate: int):
    import soundcard as sc

    spk = sc.get_speaker(speaker_id)
    spk.play(audio * 0.9, samplerate=rate, channels=1)


def last_json(path: str) -> dict:
    try:
        with open(path, encoding="utf-8-sig") as f:
            lines = [ln for ln in f.read().splitlines() if ln.strip().startswith("{")]
        return json.loads(lines[-1]) if lines else {}
    except FileNotFoundError:
        return {}


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--exe", required=True)
    ap.add_argument("--clip", required=True)
    ap.add_argument("--results", required=True)
    ap.add_argument("--target", default="en")
    ap.add_argument("--src", default="es")
    a = ap.parse_args()
    os.makedirs(a.results, exist_ok=True)

    import soundcard as sc

    speakers = [(str(s.id), s.name) for s in sc.all_speakers()]
    print("speakers:", speakers, flush=True)
    audio, rate = load_wav(a.clip)

    # Step 1: which speaker's loopback carries what we play?
    best = None
    for i, (sid, name) in enumerate(speakers):
        out = os.path.join(a.results, f"capture_{i}.json")
        p = subprocess.Popen([a.exe, "--capture-test", "10", "--audio-device", sid, "--out", out])
        time.sleep(3)
        try:
            play(sid, audio[: rate * 6], rate)
        except Exception as e:
            print(f"could not play to {name}: {e}", flush=True)
        p.wait(timeout=60)
        res = last_json(out)
        print(f"loopback of {name}: {res}", flush=True)
        if res.get("rms", 0) > 0.002 and (best is None or res["rms"] > best[2]):
            best = (sid, name, res["rms"])
    kind, rec_id = "loopback", None
    if best is None:
        # Some virtual sound cards give silent loopback; try the cable's recording side instead.
        print("No speaker loopback carried sound here; trying the microphone side of the sound card.", flush=True)
        mics = [(str(m.id), m.name) for m in sc.all_microphones(include_loopback=False)]
        for j, (mid, mname) in enumerate(mics):
            for i, (sid, name) in enumerate(speakers):
                out = os.path.join(a.results, f"capture_mic{j}_{i}.json")
                p = subprocess.Popen([a.exe, "--capture-test", "10", "--capture-kind", "microphone",
                                      "--audio-device", mid, "--out", out])
                time.sleep(3)
                try:
                    play(sid, audio[: rate * 6], rate)
                except Exception as e:
                    print(f"could not play to {name}: {e}", flush=True)
                p.wait(timeout=60)
                res = last_json(out)
                print(f"microphone {mname} while playing to {name}: {res}", flush=True)
                if res.get("rms", 0) > 0.002 and (best is None or res["rms"] > best[2]):
                    best = (sid, name, res["rms"])
                    kind, rec_id = "microphone", mid
        if best is None:
            print("No recording route carried sound on this machine.", flush=True)
            return 5

    # Step 2: live captions from that speaker.
    sid, name, _ = best
    print(f"Live test: playing to {name}, recording with {kind}", flush=True)
    jsonl = os.path.join(a.results, f"live_{a.src}_to_{a.target}.jsonl")
    ready = os.path.join(a.results, "live_ready.flag")
    with open(os.path.join(a.results, f"live_{a.src}_to_{a.target}.meta.json"), "w", encoding="utf-8") as f:
        json.dump({"src": a.src, "tgt": {"en": "eng_Latn", "fr": "fra_Latn"}.get(a.target, a.target),
                   "device": name, "capture": kind}, f)
    secs = len(audio) / rate + 25
    p = subprocess.Popen([a.exe, "--listen", str(int(secs)), "--target", a.target, "--audio-device", rec_id or sid,
                          "--capture-kind", kind,
                          "--ready-file", ready, "--out", jsonl])
    t0 = time.time()
    while not os.path.exists(ready) and p.poll() is None and time.time() - t0 < 300:
        time.sleep(0.5)
    time.sleep(2)
    player = threading.Thread(target=play, args=(sid, audio, rate))
    player.start()
    player.join()
    p.wait(timeout=600)
    with open(jsonl, encoding="utf-8-sig") as f:
        print(f.read(), flush=True)
    summary = last_json(jsonl)
    return 0 if summary.get("captions", 0) > 0 else 2


if __name__ == "__main__":
    sys.exit(main())
