"""Translate documents: plain text, Word (.docx) and subtitles (.srt, .vtt).

Everything runs offline with the same NLLB model as the live captions.
Formatting is kept at the paragraph level: Word paragraphs and table cells keep
their style, subtitles keep their timing.
"""

from __future__ import annotations

import os
import re
from typing import Callable

from . import languages as L

Progress = Callable[[float, str], None]
SUPPORTED = (".txt", ".docx", ".srt", ".vtt")

_SENT = re.compile(r"(?<=[.!?。！？])\s+")
_LANGDETECT_TO_NLLB = {"zh-cn": "zho_Hans", "zh-tw": "zho_Hant", "no": "nob_Latn", "fa": "pes_Arab",
                       "sw": "swh_Latn", "ar": "arb_Arab", "tl": "tgl_Latn"}


def detect_language(text: str) -> str | None:
    """Best guess of the NLLB code of a piece of text, or None."""
    sample = " ".join(text.split())[:4000]
    if len(sample) < 8:
        return None
    try:
        from langdetect import DetectorFactory, detect

        DetectorFactory.seed = 0
        code = detect(sample)
    except Exception:
        return None
    if code in _LANGDETECT_TO_NLLB:
        return _LANGDETECT_TO_NLLB[code]
    return L.whisper_to_nllb(code.split("-")[0])


class BatchTranslator:
    """Translates many short texts, sentence by sentence, in batches."""

    def __init__(self, translator, src: str, tgt: str, batch: int = 16, beam: int = 2):
        self.tr, self.src, self.tgt, self.batch, self.beam = translator, src, tgt, batch, beam

    def run(self, texts: list[str], progress: Progress | None = None, label: str = "") -> list[str]:
        pieces: list[tuple[int, str]] = []
        for i, t in enumerate(texts):
            for s in _SENT.split(t.strip()) if t.strip() else []:
                if s.strip():
                    pieces.append((i, s.strip()))
        out_parts: list[list[str]] = [[] for _ in texts]
        batch_fn = getattr(self.tr, "_translate_batch", None)
        for k in range(0, len(pieces), self.batch):
            chunk = pieces[k:k + self.batch]
            sents = [s for _, s in chunk]
            if self.src == self.tgt:
                done = sents
            elif batch_fn:
                done = batch_fn(sents, self.src, self.tgt, self.beam)
            else:
                done = [self.tr.translate(s, self.src, self.tgt) for s in sents]
            for (i, _), d in zip(chunk, done):
                out_parts[i].append(d)
            if progress:
                progress(min(1.0, (k + len(chunk)) / max(1, len(pieces))), label)
        return [" ".join(p) if texts[i].strip() else texts[i] for i, p in enumerate(out_parts)]


def out_path_for(path: str, tgt: str) -> str:
    base, ext = os.path.splitext(path)
    short = L.nllb_to_whisper(tgt) or tgt
    return f"{base}.{short}{ext}"


# --------------------------------------------------------------------------- formats
def _read_text(path: str) -> str:
    raw = open(path, "rb").read()
    for enc in ("utf-8-sig", "utf-16", "cp1252", "latin-1"):
        try:
            text = raw.decode(enc)
            if enc == "utf-16" and not raw[:2] in (b"\xff\xfe", b"\xfe\xff"):
                continue
            return text
        except UnicodeDecodeError:
            continue
    return raw.decode("utf-8", errors="replace")


def _translate_txt(path, out, bt: BatchTranslator, progress):
    text = _read_text(path)
    # Keep blank lines; join wrapped lines inside a paragraph.
    paras = re.split(r"(\n\s*\n)", text.replace("\r\n", "\n"))
    texts = [p if i % 2 else " ".join(p.split("\n")) for i, p in enumerate(paras)]
    idx = [i for i in range(0, len(texts), 2)]
    done = bt.run([texts[i] for i in idx], progress, "Translating text")
    for i, d in zip(idx, done):
        texts[i] = d
    with open(out, "w", encoding="utf-8") as f:
        f.write("".join(texts))


def _docx_paragraphs(doc):
    for p in doc.paragraphs:
        yield p
    for table in doc.tables:
        for row in table.rows:
            for cell in row.cells:
                for p in cell.paragraphs:
                    yield p
    for section in doc.sections:
        for part in (section.header, section.footer):
            try:
                for p in part.paragraphs:
                    yield p
            except Exception:
                pass


def _translate_docx(path, out, bt: BatchTranslator, progress):
    import docx

    doc = docx.Document(path)
    seen, paras = set(), []
    for p in _docx_paragraphs(doc):
        if id(p._p) in seen or not p.text.strip():
            continue
        seen.add(id(p._p))
        paras.append(p)
    done = bt.run([p.text for p in paras], progress, "Translating document")
    for p, text in zip(paras, done):
        runs = [r for r in p.runs if r.text]
        if not runs:
            continue
        runs[0].text = text  # keeps the first run's font, size, bold...
        for r in runs[1:]:
            r.text = ""
    doc.save(out)


_TS = re.compile(r"(\d{1,2}:)?\d{1,2}:\d{2}[,.]\d{1,3}\s*-->\s*(\d{1,2}:)?\d{1,2}:\d{2}[,.]\d{1,3}.*")


def _wrap(text: str, width: int = 42) -> str:
    if len(text) <= width or " " not in text:
        return text
    mid = len(text) // 2
    left, right = text.rfind(" ", 0, mid + 1), text.find(" ", mid)
    cut = left if right < 0 or (left >= 0 and mid - left <= right - mid) else right
    return text[:cut].strip() + "\n" + text[cut:].strip()


def _translate_subs(path, out, bt: BatchTranslator, progress):
    lines = _read_text(path).replace("\r\n", "\n").split("\n")
    blocks, cur = [], []
    for ln in lines + [""]:
        if ln.strip():
            cur.append(ln)
        elif cur:
            blocks.append(cur)
            cur = []
    cues = []  # (block index, first text line index)
    for b, blk in enumerate(blocks):
        t = next((i for i, ln in enumerate(blk) if _TS.match(ln.strip())), None)
        if t is not None and t + 1 < len(blk):
            cues.append((b, t + 1))
    tag = re.compile(r"<[^>]+>|\{[^}]+\}")
    texts = [" ".join(tag.sub("", ln).strip() for ln in blocks[b][t:]).strip() for b, t in cues]
    done = bt.run(texts, progress, "Translating subtitles")
    for (b, t), d in zip(cues, done):
        blocks[b] = blocks[b][:t] + _wrap(d).split("\n")
    with open(out, "w", encoding="utf-8-sig" if path.lower().endswith(".srt") else "utf-8") as f:
        f.write("\n\n".join("\n".join(b) for b in blocks) + "\n")


def sample_text(path: str) -> str:
    ext = os.path.splitext(path)[1].lower()
    if ext == ".docx":
        import docx

        return "\n".join(p.text for p in docx.Document(path).paragraphs)[:5000]
    text = _read_text(path)
    if ext in (".srt", ".vtt"):
        text = "\n".join(ln for ln in text.splitlines()
                         if ln.strip() and not ln.strip().isdigit() and not _TS.match(ln.strip())
                         and ln.strip() != "WEBVTT")
    return text[:5000]


def translate_document(translator, path: str, tgt: str, src: str = L.AUTO, out: str | None = None,
                       progress: Progress | None = None) -> tuple[str, str]:
    """Translate a file; returns (output path, source language used)."""
    ext = os.path.splitext(path)[1].lower()
    if ext not in SUPPORTED:
        raise ValueError(f"Can't translate {ext or 'this kind of'} files. Use .txt, .docx, .srt or .vtt.")
    if src in (None, "", L.AUTO):
        src = detect_language(sample_text(path))
        if not src:
            raise ValueError("Couldn't tell which language the document is in. Please choose it.")
    out = out or out_path_for(path, tgt)
    bt = BatchTranslator(translator, src, tgt)
    {".txt": _translate_txt, ".docx": _translate_docx, ".srt": _translate_subs,
     ".vtt": _translate_subs}[ext](path, out, bt, progress)
    return out, src
