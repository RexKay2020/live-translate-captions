"""Live sound checks on a Mac (CI), against the packaged app.

A real player (macOS's own afplay; set LTC_PLAYER=vlc for VLC) plays real foreign-language
speech while the app listens, the same way a user would watch a film:

1. system sound capture (ScreenCaptureKit): sound level of what the player plays;
2. live captions of that sound, Spanish to English;
3. live voice-over: the app reads the English captions aloud while it keeps listening; the
   Mac capture leaves the app's own voice out, so no English should be captioned back;
4. the BlackHole route for older Macs: the player's sound goes to the BlackHole sound driver
   and the app records BlackHole as a microphone (only when BlackHole is installed).

Writes results/FEATURES_MAC_LIVE.md (table rows) and exits 1 if check 1 or 2 fails.
"""

from __future__ import annotations

import argparse
import json
import os
import shutil
import subprocess
import sys
import time

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
from evaluate import chrf  # noqa: E402

VLC = "/Applications/VLC.app/Contents/MacOS/VLC"
rows: list[str] = []
failed: list[str] = []


def record(check, ok, detail, required=True):
    mark = "pass" if ok else ("FAIL" if required else "warn")
    rows.append(f"| Mac live sound | {check} | {mark}: {detail.replace('|', '/')} |")
    print(f"[{mark}] {check}: {detail}", flush=True)
    if required and not ok:
        failed.append(check)


def events(path):
    try:
        with open(path, encoding="utf-8-sig") as f:
            return [json.loads(ln) for ln in f if ln.strip().startswith("{")]
    except FileNotFoundError:
        return []


def last(ev, kind):
    return next((e for e in reversed(ev) if e.get("event") == kind), {})


def player(path, delay=3.0):
    """Start playing ``path`` after ``delay`` seconds, in a real app if possible."""
    # VLC's window can stop at a one-time first-start question on a fresh Mac, which made
    # these checks flaky; the separate GUI test still plays a film in VLC
    if os.environ.get("LTC_PLAYER") == "vlc" and os.path.exists(VLC):
        cmd = [VLC, "--intf", "macosx", "--no-video-title-show", "--play-and-exit", "--no-repeat", path]
        how = "VLC"
    else:
        cmd = ["/usr/bin/afplay", path]
        how = "afplay"
    time.sleep(delay)
    return subprocess.Popen(cmd, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL), how


def warm_up_player(folder):
    """The first VLC start on a fresh Mac builds its caches and can take many seconds."""
    if os.environ.get("LTC_PLAYER") != "vlc" or not os.path.exists(VLC):
        return
    import wave

    path = os.path.join(folder, "warmup_silence.wav")
    with wave.open(path, "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(16000)
        w.writeframes(b"\0\0" * 16000)
    t0 = time.time()
    # same window as the real test: a first start can stop at a one-time question, so give up
    # after a minute; later starts then play straight away
    p = subprocess.Popen([VLC, "--intf", "macosx", "--play-and-exit", path],
                         stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    try:
        p.wait(timeout=60)
    except subprocess.TimeoutExpired:
        p.terminate()
        print("VLC warm-up did not finish by itself", flush=True)
    print(f"VLC warm-up took {time.time() - t0:.1f}s", flush=True)


def run_app(exe, args, out, seconds_before_play=4.0, clip=None, timeout=900):
    if os.path.exists(out):
        os.remove(out)
    app = subprocess.Popen([exe, *args, "--out", out])
    how = None
    pl = None
    if clip:
        pl, how = player(clip, seconds_before_play)
    try:
        app.wait(timeout=timeout)
    finally:
        if pl and pl.poll() is None:
            pl.terminate()
    return app.returncode, events(out), how


def output_device():
    if not shutil.which("SwitchAudioSource"):
        return None
    r = subprocess.run(["SwitchAudioSource", "-c", "-t", "output"], capture_output=True, text=True)
    return r.stdout.strip() or None


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--exe", required=True)
    ap.add_argument("--clips", required=True)
    ap.add_argument("--results", required=True)
    a = ap.parse_args()
    os.makedirs(a.results, exist_ok=True)
    clip = os.path.join(a.clips, "scene_es.wav")
    with open(os.path.join(a.clips, "scene_es.json"), encoding="utf-8") as f:
        ref_en = " ".join(json.load(f)["english"])
    import wave

    with wave.open(clip, "rb") as w:
        clip_s = w.getnframes() / w.getframerate()
    print("sound output:", output_device(), flush=True)

    # 0. the device list offers the Mac's own sound
    rc, ev, _ = run_app(a.exe, ["--list-devices"], os.path.join(a.results, "mac_devices.jsonl"))
    devs = (ev[-1] if ev else {}).get("devices", [])
    record("Mac sound shows in the device list", any(d.get("id") == "mac-system-sound" for d in devs),
           ", ".join(d.get("name", "") for d in devs))

    # 1. sound level
    warm_up_player(a.results)
    rc, ev, how = run_app(a.exe, ["--capture-test", "24", "--capture-kind", "loopback"],
                          os.path.join(a.results, "mac_capture.jsonl"), clip=clip)
    c = last(ev, "capture")
    ok = rc == 0 and c.get("rms", 0) > 0.002 and c.get("seconds_captured", 0) > 18
    record("record what the Mac plays (ScreenCaptureKit)", ok,
           f"played with {how}; {c.get('seconds_captured')}s captured, sound level {c.get('rms')}, "
           f"own sound left out: {c.get('excludes_self')}, errors: {c.get('errors') or 'none'}")

    # 2. live captions
    jsonl = os.path.join(a.results, "live_es_to_en.jsonl")
    with open(os.path.join(a.results, "live_es_to_en.meta.json"), "w", encoding="utf-8") as f:
        json.dump({"src": "es", "tgt": "eng_Latn", "device": "Mac system sound", "capture": "ScreenCaptureKit"}, f)
    rc, ev, how = run_app(a.exe, ["--listen", str(int(clip_s + 25)), "--target", "en", "--capture-kind", "loopback"],
                          jsonl, seconds_before_play=8, clip=clip)
    s = last(ev, "summary")
    caps = [e for e in ev if e.get("event") == "caption"]
    score = chrf(" ".join(c["text"] for c in caps), ref_en)
    record("live Spanish film to English captions", rc == 0 and len(caps) >= 3 and score > 0.3,
           f"{len(caps)} captions, median delay {s.get('latency_median_s')}s, match with the reference "
           f"translation {score:.2f}; e.g. \"{caps[0]['text'][:70] if caps else ''}\"")

    # 3. live voice-over: the app speaks English while listening; its own voice must not come back
    rc, ev, how = run_app(a.exe, ["--listen", str(int(clip_s + 25)), "--target", "en", "--speak-captions",
                                  "--capture-kind", "loopback"], os.path.join(a.results, "mac_live_voiceover.jsonl"),
                          seconds_before_play=10, clip=clip)
    s = last(ev, "summary")
    caps = [e for e in ev if e.get("event") == "caption"]
    english_back = [c for c in caps if c.get("lang") in ("en", "eng_Latn")]
    record("live voice-over (reads the captions aloud)", rc == 0 and s.get("spoken_lines", 0) >= 1 and len(caps) >= 2,
           f"{len(caps)} captions, {s.get('spoken_lines')} lines spoken, own voice left out: {s.get('excludes_self')}",
           required=False)
    record("own voice not captioned again", rc == 0 and bool(caps) and not english_back,
           f"{len(english_back)} of {len(caps)} captions were the app's own English voice", required=False)

    # 4. BlackHole route (older Macs)
    rc, ev, _ = run_app(a.exe, ["--list-devices"], os.path.join(a.results, "mac_devices2.jsonl"))
    devs = (ev[-1] if ev else {}).get("devices", [])
    bh = next((d for d in devs if d.get("kind") == "microphone" and "blackhole" in d.get("name", "").lower()), None)
    if bh and (output_device() or "").lower().startswith("blackhole"):
        rc, ev, how = run_app(a.exe, ["--listen", str(int(clip_s + 20)), "--target", "en", "--capture-kind",
                                      "microphone", "--audio-device", bh["id"]],
                              os.path.join(a.results, "mac_blackhole.jsonl"), seconds_before_play=8, clip=clip)
        s = last(ev, "summary")
        caps = [e for e in ev if e.get("event") == "caption"]
        record("BlackHole route for macOS 12", rc == 0 and len(caps) >= 2,
               f"{len(caps)} captions, sound level {s.get('audio_peak')}", required=False)
    else:
        record("BlackHole route for macOS 12", False, "BlackHole is not the sound output here; not tested",
               required=False)

    with open(os.path.join(a.results, "FEATURES_MAC_LIVE.md"), "w", encoding="utf-8") as f:
        f.write("\n".join(rows) + "\n")
    print("\n".join(rows))
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
