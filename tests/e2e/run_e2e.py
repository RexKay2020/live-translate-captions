"""Run the packaged app (or the Python module) on the FLEURS scenes in real time."""

import argparse
import json
import os
import subprocess
import sys
import time

NLLB = {"en": "eng_Latn", "fr": "fra_Latn", "es": "spa_Latn", "ja": "jpn_Jpan", "de": "deu_Latn",
        "sw": "swh_Latn", "ar": "arb_Arab", "hi": "hin_Deva", "zh": "zho_Hans", "ru": "rus_Cyrl"}


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--exe", default=None, help="path to ltc-cli.exe; default: python -m livesubs")
    ap.add_argument("--clips", default="clips")
    ap.add_argument("--results", default="results")
    ap.add_argument("--runs", default="es:en,es:fr,ja:en,fr:ja,de:sw")
    ap.add_argument("--model", default="small")
    ap.add_argument("--speed", default="1")
    a = ap.parse_args()
    os.makedirs(a.results, exist_ok=True)
    base = [a.exe] if a.exe else [sys.executable, "-m", "livesubs"]
    failures = 0
    for run in a.runs.split(","):
        pair, _, model = run.partition("@")
        model = model or a.model
        src, tgt = pair.split(":")
        name = f"{src}_to_{tgt}" + (f"_{model}" if model != a.model else "")
        out = os.path.join(a.results, name + ".jsonl")
        cmd = base + ["--file", os.path.join(a.clips, f"scene_{src}.wav"), "--target", tgt,
                      "--model", model, "--speed", a.speed, "--out", out]
        print(">>", " ".join(cmd), flush=True)
        t0 = time.time()
        p = subprocess.run(cmd, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE, text=True, encoding="utf-8",
                           errors="replace")
        print(f"   exit={p.returncode} in {time.time() - t0:.1f}s", flush=True)
        if p.returncode != 0:
            failures += 1
            print(p.stderr[-3000:])
        with open(os.path.join(a.results, name + ".meta.json"), "w") as f:
            json.dump({"src": src, "tgt": NLLB.get(tgt, tgt), "model": model, "exit": p.returncode,
                       "wall_s": round(time.time() - t0, 1)}, f)
    sys.exit(1 if failures else 0)


if __name__ == "__main__":
    main()
