"""Score end-to-end runs: how close the heard text is to what was really said,
whether the captions are in the requested language, and how fast they appeared."""

import argparse
import glob
import json
import os
import re
import sys
import unicodedata
from collections import Counter

SCRIPT_CHECKS = {
    "jpn_Jpan": re.compile(r"[぀-ヿ一-鿿]"),
    "arb_Arab": re.compile(r"[؀-ۿ]"),
    "hin_Deva": re.compile(r"[ऀ-ॿ]"),
    "rus_Cyrl": re.compile(r"[Ѐ-ӿ]"),
    "zho_Hans": re.compile(r"[一-鿿]"),
}
WORD_CHECKS = {
    "eng_Latn": re.compile(r"\b(the|and|is|of|to|in|that|it)\b", re.I),
    "fra_Latn": re.compile(r"\b(le|la|les|de|et|est|un|une|des)\b", re.I),
    "spa_Latn": re.compile(r"\b(el|la|los|de|y|es|un|una|que)\b", re.I),
    "deu_Latn": re.compile(r"\b(der|die|das|und|ist|ein|eine|nicht)\b", re.I),
    "swh_Latn": re.compile(r"\b(na|ya|wa|kwa|ni|za|katika)\b", re.I),
}
LATIN = re.compile(r"[A-Za-zÀ-ÿ]")


def norm(s, cjk=False):
    s = unicodedata.normalize("NFKC", s).lower()
    s = "".join(ch for ch in s if not unicodedata.category(ch).startswith("P"))
    s = re.sub(r"\s+", "" if cjk else " ", s).strip()
    return s


def edit_distance(a, b):
    prev = list(range(len(b) + 1))
    for i, ca in enumerate(a, 1):
        cur = [i]
        for j, cb in enumerate(b, 1):
            cur.append(min(prev[j] + 1, cur[j - 1] + 1, prev[j - 1] + (ca != cb)))
        prev = cur
    return prev[-1]


def cer(hyp, ref, cjk=False):
    h, r = norm(hyp, cjk), norm(ref, cjk)
    return edit_distance(h, r) / max(1, len(r))


def chrf(hyp, ref, n=6, beta=2.0):
    """Character n-gram F-score (chrF), 0..1: how close a translation is to a reference one."""
    h, r = norm(hyp).replace(" ", ""), norm(ref).replace(" ", "")
    precs, recs = [], []
    for k in range(1, n + 1):
        hg = Counter(h[i:i + k] for i in range(len(h) - k + 1))
        rg = Counter(r[i:i + k] for i in range(len(r) - k + 1))
        if not hg or not rg:
            continue
        m = sum((hg & rg).values())
        precs.append(m / sum(hg.values()))
        recs.append(m / sum(rg.values()))
    if not precs:
        return 0.0
    p, rc = sum(precs) / len(precs), sum(recs) / len(recs)
    return 0.0 if p + rc == 0 else (1 + beta ** 2) * p * rc / (beta ** 2 * p + rc)


def load(path):
    rows = []
    with open(path, encoding="utf-8") as f:
        for line in f:
            line = line.strip()
            if line:
                rows.append(json.loads(line))
    return rows


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--results", default="results")
    ap.add_argument("--clips", default="clips")
    ap.add_argument("--max-cer", type=float, default=0.35)
    ap.add_argument("--report", default=None)
    ap.add_argument("--optional-prefix", default="live_", help="runs that are reported but do not fail the job")
    a = ap.parse_args()
    ok = True
    lines = ["| run | heard language | captions | heard-text error (CER) | English match (chrF) | "
             "caption language ok | median / max delay |",
             "|---|---|---|---|---|---|---|"]
    detail = []
    for path in sorted(glob.glob(os.path.join(a.results, "*.jsonl"))):
        name = os.path.splitext(os.path.basename(path))[0]
        meta_path = os.path.join(a.results, name + ".meta.json")
        if not os.path.exists(meta_path):
            continue
        meta = json.load(open(meta_path, encoding="utf-8-sig"))
        ref = json.load(open(os.path.join(a.clips, f"scene_{meta['src']}.json"), encoding="utf-8"))
        rows = load(path)
        caps = [r for r in rows if r.get("event") == "caption"]
        summ = next((r for r in rows if r.get("event") == "summary"), {})
        heard = " ".join(c["source"] for c in caps if c["source"])
        direct = bool(caps) and not heard  # Whisper translated straight to English: no original text
        cjk = meta["src"] in ("ja", "zh")
        c = cer(heard, " ".join(ref["sentences"]), cjk) if heard else (0.0 if direct else 1.0)
        langs = sorted({c_["lang"] for c_ in caps if c_.get("lang")})
        tgt = meta["tgt"]
        text = " ".join(c_["text"] for c_ in caps)
        if tgt in SCRIPT_CHECKS:
            lang_ok = bool(SCRIPT_CHECKS[tgt].search(text))
        elif tgt in WORD_CHECKS:
            lang_ok = len(WORD_CHECKS[tgt].findall(text)) >= 3 and norm(text) != norm(heard)
        else:
            lang_ok = bool(LATIN.search(text)) and norm(text) != norm(heard)
        en_ref = " ".join(ref.get("english") or [])
        score = chrf(text, en_ref) if (en_ref and meta["tgt"] == "eng_Latn" and caps) else None
        if direct and score is not None and score < 0.3:
            lang_ok = False  # English captions too far from the reference translation
        lats = sorted(c_["latency_s"] for c_ in caps) or [float("nan")]
        run_ok = bool(caps) and c <= a.max_cer and lang_ok and meta["src"] in langs
        if not name.startswith(a.optional_prefix):
            ok &= run_ok
        lines.append(f"| {name} | {', '.join(langs) or '-'} (expected {meta['src']}) | {len(caps)} | {'-' if direct else f'{c:.2f}'} | "
                     f"{'-' if score is None else f'{score:.2f}'} | "
                     f"{'yes' if lang_ok else 'NO'} | {lats[len(lats) // 2]:.2f}s / {lats[-1]:.2f}s |")
        detail.append(f"\n### {name}  ({'PASS' if run_ok else 'FAIL'})\n")
        for c_ in caps:
            timing = f"{c_['latency_s']:.2f}s"
            if "asr_s" in c_:
                timing += f" = speech {c_['asr_s']:.2f}s + translation {c_['mt_s']:.2f}s + wait"
            detail.append(f"- [{c_['start']:.1f}s] {c_['source']}\n  → {c_['text']}  ({timing})")
        if summ:
            detail.append(f"\nsummary: {json.dumps(summ, ensure_ascii=False)}")
    report = "\n".join(lines + detail)
    print(report)
    if a.report:
        with open(a.report, "w", encoding="utf-8") as f:
            f.write(report + "\n")
    sys.exit(0 if ok else 1)


if __name__ == "__main__":
    main()
