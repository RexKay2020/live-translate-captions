"""Download a few real recorded sentences from Google's FLEURS dataset (CC-BY 4.0)
and join them into short "scenes" with pauses, like dialogue in a film.

Only the start of each archive is streamed, so this fetches a few MB per language.
"""

import argparse
import csv
import io
import json
import os
import tarfile
import urllib.request
import wave

import sys

import numpy as np

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))))

BASE = "https://huggingface.co/datasets/google/fleurs/resolve/main/data/{cfg}/{path}"
LANGS = {"en": "en_us", "es": "es_419", "fr": "fr_fr", "ja": "ja_jp", "de": "de_de", "ar": "ar_eg", "hi": "hi_in"}


ids = {}  # file name -> FLEURS sentence id (the same sentence in every language)


def read_tsv(cfg):
    with urllib.request.urlopen(BASE.format(cfg=cfg, path="dev.tsv"), timeout=120) as r:
        text = r.read().decode("utf-8")
    rows, by_id = {}, {}
    for row in csv.reader(io.StringIO(text), delimiter="\t", quoting=csv.QUOTE_NONE):
        if len(row) >= 3:
            rows[row[1]] = row[2]
            by_id.setdefault(row[0], row[2])
            ids[row[1]] = row[0]
    return rows, by_id


def decode_wav(data):
    """FLEURS clips are 32-bit float WAV files, which the wave module can't read."""
    import tempfile

    from livesubs.audio import decode_file

    with tempfile.NamedTemporaryFile(suffix=".wav", delete=False) as f:
        f.write(data)
        path = f.name
    try:
        audio = decode_file(path)
    finally:
        os.remove(path)
    return (np.clip(audio, -1, 1) * 32767).astype("<i2")


def first_clips(cfg, refs, n):
    got = []
    with urllib.request.urlopen(BASE.format(cfg=cfg, path="audio/dev.tar.gz"), timeout=300) as r:
        with tarfile.open(fileobj=r, mode="r|gz") as tar:
            seen_text = set()
            for m in tar:
                name = os.path.basename(m.name)
                if not m.isfile() or name not in refs or refs[name] in seen_text:
                    continue
                data = tar.extractfile(m).read()
                pcm = decode_wav(data)
                got.append((name, refs[name], pcm))
                seen_text.add(refs[name])
                if len(got) >= n:
                    break
    return got


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", default="clips")
    ap.add_argument("--langs", default="es,fr,ja,de")
    ap.add_argument("--per-lang", type=int, default=4)
    ap.add_argument("--gap", type=float, default=1.5)
    a = ap.parse_args()
    os.makedirs(a.out, exist_ok=True)
    _, english = read_tsv("en_us")
    for lang in a.langs.split(","):
        wav_path = os.path.join(a.out, f"scene_{lang}.wav")
        if os.path.exists(wav_path):
            print("exists", wav_path)
            continue
        cfg = LANGS[lang]
        refs, _ = read_tsv(cfg)
        clips = first_clips(cfg, refs, a.per_lang)
        gap = np.zeros(int(a.gap * 16000), dtype="<i2")
        parts = [gap]
        for _, _, pcm in clips:
            parts += [pcm, gap]
        audio = np.concatenate(parts)
        with wave.open(wav_path, "wb") as w:
            w.setnchannels(1)
            w.setsampwidth(2)
            w.setframerate(16000)
            w.writeframes(audio.tobytes())
        with open(os.path.join(a.out, f"scene_{lang}.json"), "w", encoding="utf-8") as f:
            json.dump({"lang": lang, "seconds": len(audio) / 16000,
                       "sentences": [t for _, t, _ in clips], "files": [n for n, _, _ in clips],
                       "english": [english.get(ids.get(n), "") for n, _, _ in clips]},
                      f, ensure_ascii=False, indent=1)
        print(f"{wav_path}: {len(audio) / 16000:.1f}s, {len(clips)} sentences")


if __name__ == "__main__":
    main()
