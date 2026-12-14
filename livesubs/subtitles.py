"""Offline mode: turn a whole video/audio file into a translated .srt subtitle file.

Useful when you already have the film on disk: generate subtitles once, then
load them in VLC (Subtitle > Add Subtitle File...).
"""

from __future__ import annotations

import os
from typing import Callable

from . import languages as L
from .asr import Transcript, looks_like_hallucination


def fmt_ts(t: float) -> str:
    t = max(0.0, t)
    h = int(t // 3600)
    m = int(t % 3600 // 60)
    s = int(t % 60)
    ms = int(round((t - int(t)) * 1000))
    if ms == 1000:
        s, ms = s + 1, 0
    return f"{h:02d}:{m:02d}:{s:02d},{ms:03d}"


def to_srt(items: list[tuple[float, float, str]]) -> str:
    out = []
    for i, (a, b, text) in enumerate(items, 1):
        out.append(f"{i}\n{fmt_ts(a)} --> {fmt_ts(b)}\n{text.strip()}\n")
    return "\n".join(out)


def translated_segments(asr, translator, audio, target_nllb: str, source_lang: str = L.AUTO,
                        progress: Callable[[float, str], None] | None = None,
                        direct_english: bool = False) -> list[tuple[float, float, str, str]]:
    """Whole-file transcription + translation: [(start, end, translated, original)]."""
    duration = len(audio) / 16000.0
    lang = None if source_lang == L.AUTO else source_lang
    direct = direct_english and target_nllb == "eng_Latn"
    if direct and lang is None and hasattr(asr.model, "detect_language"):
        try:
            lang = asr.model.detect_language(audio[: 16000 * 30])[0]
        except Exception:
            pass
    if lang is not None and lang not in L.DIRECT_ENGLISH_OK:
        direct = False
    segments, info = asr.model.transcribe(
        audio, language=lang, task="translate" if direct else "transcribe", beam_size=5, vad_filter=True,
        vad_parameters={"min_silence_duration_ms": 500, "max_speech_duration_s": 12},
        condition_on_previous_text=False,
    )
    src_lang = lang or info.language
    src_nllb = L.whisper_to_nllb(src_lang)
    items = []
    for seg in segments:
        tr = Transcript(seg.text.strip(), src_lang, 1.0, seg.no_speech_prob, seg.avg_logprob)
        if looks_like_hallucination(tr):
            continue
        text = tr.text
        if not direct and src_nllb and src_nllb != target_nllb:
            text = translator.translate(tr.text, src_nllb, target_nllb)
        items.append((seg.start, seg.end, text, "" if direct else tr.text))
        if progress:
            progress(min(1.0, seg.end / max(duration, 1e-6)), text)
    return items


def make_subtitles(asr, translator, media_path: str, target_nllb: str, source_lang: str = L.AUTO,
                   out_path: str | None = None, include_original: bool = False,
                   progress: Callable[[float, str], None] | None = None) -> str:
    """Transcribe + translate a media file. Returns the path of the written .srt."""
    from .audio import decode_file

    audio = decode_file(media_path)
    items = []
    for a, b, text, orig in translated_segments(asr, translator, audio, target_nllb, source_lang, progress):
        if include_original and orig and text != orig:
            text = f"{text}\n{orig}"
        items.append((a, b, text))
    if out_path is None:
        base, _ = os.path.splitext(media_path)
        tgt_short = L.nllb_to_whisper(target_nllb) or target_nllb
        out_path = f"{base}.{tgt_short}.srt"
    with open(out_path, "w", encoding="utf-8-sig") as f:
        f.write(to_srt(items))
    return out_path
