"""Compare caption settings on the same real speech: accuracy against how soon words appear.

Runs the app from source in real time with in-progress captions on, once per setting and clip,
and prints one table. "On screen after" is how far behind the speech the caption text is,
counting in-progress updates; "final after" is the delay of the finished line after a pause.
"""

import argparse
import json
import os
import subprocess
import sys
import time

sys.path.insert(0, os.path.dirname(__file__))
from evaluate import cer, chrf, load  # noqa: E402

NLLB = {"en": "eng_Latn", "fr": "fra_Latn", "es": "spa_Latn", "ja": "jpn_Jpan", "de": "deu_Latn", "sw": "swh_Latn"}


def med(xs):
    xs = sorted(xs)
    return xs[len(xs) // 2] if xs else float("nan")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--exe", default=None)
    ap.add_argument("--clips", default="clips")
    ap.add_argument("--results", default="tune")
    ap.add_argument("--runs", default="es:fr,ja:en+nllb,de:sw,es:en")
    ap.add_argument("--configs", required=True, help="name=model|tune;name2=...")
    a = ap.parse_args()
    os.makedirs(a.results, exist_ok=True)
    base = [a.exe] if a.exe else [sys.executable, "-m", "livesubs"]
    rows = ["| setting | run | captions | heard error (CER) | English match (chrF) | on screen after | final after | final max |",
            "|---|---|---|---|---|---|---|---|"]
    totals = {}
    for conf in a.configs.split(";"):
        name, _, spec = conf.partition("=")
        model, _, tune = spec.partition("|")
        tune, _, pmodel = tune.partition("|")
        for run in a.runs.split(","):
            r, plus, flag = run.partition("+")
            src, tgt = r.split(":")
            out = os.path.join(a.results, f"{name}_{src}_{tgt}{'_' + flag if plus else ''}.jsonl")
            cmd = base + ["--file", os.path.join(a.clips, f"scene_{src}.wav"), "--target", tgt, "--model", model,
                          "--speed", "1", "--partials", "--out", out]
            if tune:
                cmd += ["--tune", tune]
            if pmodel:
                cmd += ["--partial-model", pmodel]
            if flag == "nllb":
                cmd.append("--no-whisper-english")
            t0 = time.time()
            p = subprocess.run(cmd, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE, text=True,
                               encoding="utf-8", errors="replace")
            if p.returncode != 0:
                print(p.stderr[-2000:])
            evs = load(out) if os.path.exists(out) else []
            caps = [e for e in evs if e.get("event") == "caption"]
            parts = [e for e in evs if e.get("event") == "partial"]
            ref = json.load(open(os.path.join(a.clips, f"scene_{src}.json"), encoding="utf-8"))
            heard = " ".join(c["source"] for c in caps if c["source"])
            c = cer(heard, " ".join(ref["sentences"]), src in ("ja", "zh")) if heard else None
            text = " ".join(c_["text"] for c_ in caps)
            sc = chrf(text, " ".join(ref.get("english") or [])) if NLLB.get(tgt) == "eng_Latn" and caps else None
            # how stale the words on screen are: every update counts (in-progress and finished)
            screen = [e["latency_s"] for e in parts + caps]
            fin = [e["latency_s"] for e in caps]
            summ = next((e for e in evs if e.get("event") == "summary"), {})
            rows.append(f"| {name} | {run} | {len(caps)} ({len(parts)} updates) | {'-' if c is None else f'{c:.3f}'} | "
                        f"{'-' if sc is None else f'{sc:.3f}'} | {med(screen):.2f}s | {med(fin):.2f}s | "
                        f"{max(fin) if fin else float('nan'):.2f}s |")
            t = totals.setdefault(name, {"cer": [], "chrf": [], "screen": [], "final": [], "threads": summ.get("threads")})
            if c is not None:
                t["cer"].append(c)
            if sc is not None:
                t["chrf"].append(sc)
            t["screen"] += screen
            t["final"] += fin
            print(rows[-1], f"({time.time() - t0:.0f}s)", flush=True)
    rows += ["", "| setting | mean CER (lower is better) | mean chrF (higher is better) | on screen after | final after | threads |",
             "|---|---|---|---|---|---|"]
    for name, t in totals.items():
        mc = sum(t["cer"]) / len(t["cer"]) if t["cer"] else float("nan")
        mf = sum(t["chrf"]) / len(t["chrf"]) if t["chrf"] else float("nan")
        rows.append(f"| {name} | {mc:.3f} | {mf:.3f} | {med(t['screen']):.2f}s | {med(t['final']):.2f}s | {t['threads']} |")
    report = "\n".join(rows)
    print(report)
    with open(os.path.join(a.results, "TUNE.md"), "w", encoding="utf-8") as f:
        f.write(report + "\n")


if __name__ == "__main__":
    main()
