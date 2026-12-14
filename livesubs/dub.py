"""Voice-over track for a film file: the translated lines spoken over the film's own sound.

The result is an audio file (.m4a) with the original soundtrack turned down
while a translated line is spoken. In VLC: Audio > Audio Track > or drag the
file onto the playing film, and pick it as the audio track.
"""

from __future__ import annotations

import logging
import os
from typing import Callable

import numpy as np

from . import languages as L
from .tts import resample

log = logging.getLogger(__name__)
RATE = 48000


def _place(items, tts, tgt, voice, progress=None):
    """Synthesize each line and fit it into its slot (speeding up a little if needed)."""
    placed = []  # (start sample, mono float32 at RATE)
    for k, (start, end, text, _orig) in enumerate(items):
        if not text.strip():
            continue
        nxt = items[k + 1][0] if k + 1 < len(items) else end + 3.0
        slot = max(end, nxt) - start
        sp = tts.synth(text, tgt, voice, 1.0)
        dur = len(sp.audio) / sp.rate
        if dur > slot * 1.05 and slot > 0.5:
            speed = min(1.35, dur / slot)
            sp = tts.synth(text, tgt, voice, speed)
        placed.append((int(start * RATE), resample(sp.audio, sp.rate, RATE)))
        if progress:
            progress(0.5 + 0.3 * (k + 1) / max(1, len(items)), text)
    return placed


def _gain(n0: int, n: int, placed, duck: float, ramp: int) -> np.ndarray:
    g = np.ones(n, np.float32)
    for s, a in placed:
        e = s + len(a)
        if e + ramp < n0 or s - ramp > n0 + n:
            continue
        idx = np.arange(n0, n0 + n)
        # 1 outside, duck inside, linear ramps of `ramp` samples at both ends
        inside = np.clip(np.minimum(idx - (s - ramp), (e + ramp) - idx) / ramp, 0, 1)
        g = np.minimum(g, 1 - (1 - duck) * inside.astype(np.float32))
    return g


def _voice(n0: int, n: int, placed) -> np.ndarray:
    v = np.zeros(n, np.float32)
    for s, a in placed:
        a0, a1 = max(s, n0), min(s + len(a), n0 + n)
        if a0 < a1:
            v[a0 - n0:a1 - n0] += a[a0 - s:a1 - s]
    return v


def make_voiceover(asr, translator, tts, media_path: str, target_nllb: str, source_lang: str = L.AUTO,
                   out_path: str | None = None, voice: str = "auto", duck: float = 0.25,
                   progress: Callable[[float, str], None] | None = None) -> str:
    import av

    from .audio import decode_file
    from .subtitles import translated_segments

    audio16 = decode_file(media_path)
    items = translated_segments(asr, translator, audio16, target_nllb, source_lang,
                                (lambda p, t: progress(p * 0.5, t)) if progress else None,
                                direct_english=True)
    del audio16
    tts.prepare(target_nllb, voice)
    placed = _place(items, tts, target_nllb, voice, progress)
    if out_path is None:
        base, _ = os.path.splitext(media_path)
        out_path = f"{base}.{L.nllb_to_whisper(target_nllb) or target_nllb}.voiceover.m4a"

    with av.open(media_path) as src, av.open(out_path, "w") as dst:
        ast = next((s for s in src.streams if s.type == "audio"), None)
        if ast is None:
            raise ValueError("This file has no sound track.")
        duration = float(ast.duration * ast.time_base) if ast.duration else (
            float(src.duration) / av.time_base if src.duration else 0.0)
        ost = dst.add_stream("aac", rate=RATE)
        cc = getattr(ost, "codec_context", ost)
        cc.layout = "stereo"
        cc.bit_rate = 128000
        rs = av.AudioResampler(format="fltp", layout="stereo", rate=RATE)
        fifo = av.AudioFifo()
        pos = 0
        ramp = int(0.08 * RATE)

        def emit(frames):
            nonlocal pos
            for fr in frames:
                arr = fr.to_ndarray().astype(np.float32).reshape(2, -1)
                n = arr.shape[1]
                mixed = arr * _gain(pos, n, placed, duck, ramp) + _voice(pos, n, placed)
                pos += n
                out = av.AudioFrame.from_ndarray(np.clip(mixed, -1, 1).astype(np.float32), format="fltp",
                                                 layout="stereo")
                out.sample_rate = RATE
                fifo.write(out)
                for f in fifo.read_many(1024):
                    f.pts = None
                    for pkt in ost.encode(f):
                        dst.mux(pkt)
                if progress and duration:
                    progress(0.8 + 0.2 * min(1.0, pos / RATE / duration), "Mixing the voice-over…")

        for frame in src.decode(ast):
            frame.pts = None
            emit(rs.resample(frame))
        emit(rs.resample(None))
        rest = fifo.read()
        if rest is not None:
            rest.pts = None
            for pkt in ost.encode(rest):
                dst.mux(pkt)
        for pkt in ost.encode(None):
            dst.mux(pkt)
    return out_path
