"""Speech recognition with faster-whisper (Whisper running on CTranslate2)."""

from __future__ import annotations

import logging
import re
from collections import Counter
from dataclasses import dataclass

import numpy as np

log = logging.getLogger(__name__)


@dataclass
class Transcript:
    text: str
    language: str | None
    language_prob: float
    no_speech_prob: float = 0.0
    avg_logprob: float = 0.0
    task: str = "transcribe"


# Phrases Whisper is known to invent on silence, music or noise.
_HALLUCINATIONS = [
    r"thanks? (you )?for watching", r"(like and )?subscribe to", r"subtitles? by", r"amara\.org",
    r"sous-titr", r"untertitel", r"字幕", r"ご視聴ありがとう", r"продолжение следует",
    r"please like and", r"www\.", r"\.com\b", r"MBC 뉴스",
]
_HALLU_RE = re.compile("|".join(_HALLUCINATIONS), re.IGNORECASE)


_REPEAT_RE = re.compile(r"(.{1,30}?)(?:\s*\1){3,}", re.S)


def collapse_repeats(text: str) -> str:
    """Whisper sometimes gets stuck repeating a fragment ("19.19.19.19..."). Keep one copy.

    If the repeats made up most of the text and little real speech is left, return "" so the
    line is dropped rather than shown as nonsense.
    """
    if not text:
        return text
    out = _REPEAT_RE.sub(r"\1", text)
    if len(out) < len(text) * 0.5 and len(out.split()) < 3:
        return ""
    return out


def looks_like_hallucination(t: Transcript) -> bool:
    text = t.text.strip()
    if not text:
        return True
    if t.no_speech_prob > 0.6 and t.avg_logprob < -0.8:
        return True
    if len(text) < 40 and _HALLU_RE.search(text):
        return True
    # one token repeated many times ("la la la la la ...")
    words = text.split()
    if len(words) >= 6 and Counter(words).most_common(1)[0][1] / len(words) > 0.6:
        return True
    if re.fullmatch(r"[\W_]+", text):  # only punctuation / music notes
        return True
    return False


def pick_device(pref: str = "auto") -> tuple[str, str]:
    """Return (device, compute_type)."""
    import ctranslate2

    if pref in ("auto", "cuda"):
        try:
            if ctranslate2.get_cuda_device_count() > 0:
                return "cuda", "float16"
        except Exception:
            pass
        if pref == "cuda":
            log.warning("CUDA requested but no usable NVIDIA GPU found; using CPU")
    return "cpu", "int8"


class WhisperASR:
    def __init__(self, model_dir: str, device: str = "auto", cpu_threads: int = 0,
                 beam_size: int = 1):
        from faster_whisper import WhisperModel

        from .hw import model_threads

        cpu_threads = cpu_threads or model_threads()
        dev, compute = pick_device(device)
        try:
            self.model = WhisperModel(model_dir, device=dev, compute_type=compute, cpu_threads=cpu_threads)
        except Exception as e:
            if dev == "cuda":
                log.warning("GPU init failed (%s); falling back to CPU", e)
                dev, compute = "cpu", "int8"
                self.model = WhisperModel(model_dir, device=dev, compute_type=compute,
                                          cpu_threads=cpu_threads)
            else:
                raise
        self.device = dev
        self.beam_size = beam_size
        self.cpu_threads = cpu_threads
        self.multilingual = bool(getattr(self.model, "model", None) is None or self.model.model.is_multilingual)

    def detect_language(self, audio: np.ndarray) -> tuple[str, float]:
        lang, prob, _ = self.model.detect_language(audio)
        return lang, float(prob)

    def pick_language(self, audio: np.ndarray, candidates: list[str]) -> tuple[str, float]:
        """The likeliest of ``candidates`` (Whisper codes) for this speech."""
        _, _, probs = self.model.detect_language(audio)
        p = dict(probs)
        best = max(candidates, key=lambda c: p.get(c, 0.0))
        return best, float(p.get(best, 0.0))

    def transcribe(self, audio: np.ndarray, language: str | None = None, task: str = "transcribe",
                   prompt: str | None = None, beam_size: int | None = None) -> Transcript:
        # cap the output length to what this much speech can hold, so a stuck decoder can't run on
        max_tokens = int(len(audio) / 16000 * 12) + 20
        segments, info = self.model.transcribe(
            audio,
            max_new_tokens=min(max_tokens, 220),
            language=language,
            task=task,
            beam_size=beam_size or self.beam_size,
            best_of=1,
            temperature=[0.0, 0.4],
            condition_on_previous_text=False,
            initial_prompt=prompt or None,
            without_timestamps=True,
            vad_filter=False,
            no_speech_threshold=0.6,
            log_prob_threshold=-1.0,
            compression_ratio_threshold=2.4,
        )
        segs = list(segments)
        text = collapse_repeats(" ".join(s.text.strip() for s in segs).strip())
        nsp = max((s.no_speech_prob for s in segs), default=1.0)
        alp = float(np.mean([s.avg_logprob for s in segs])) if segs else -10.0
        return Transcript(text=text, language=info.language, language_prob=float(info.language_probability),
                          no_speech_prob=float(nsp), avg_logprob=alp, task=task)


class LanguageLock:
    """Keeps the spoken language stable once it has been detected confidently.

    Films are mostly in one language, and Whisper's per-sentence detection can
    flicker on short or noisy lines. After ``needed`` confident detections that
    agree, the language is locked; a run of confident disagreements unlocks it.
    """

    SHORT = 1.5  # seconds; shorter lines borrow the last confident language

    def __init__(self, needed: int = 2, min_prob: float = 0.6, unlock_after: int = 3):
        self.needed = needed
        self.min_prob = min_prob
        self.unlock_after = unlock_after
        self.reset()

    def reset(self):
        self.locked: str | None = None
        self.last: str | None = None  # last confident detection on a full-length line
        self._votes: Counter = Counter()
        self._disagree = 0

    def observe(self, lang: str | None, prob: float, seconds: float = 99.0):
        # Very short lines ("und so.") are often misdetected, so they don't vote.
        if not lang or prob < self.min_prob or seconds < self.SHORT:
            return
        self.last = lang
        if self.locked:
            if lang != self.locked and prob > 0.85:
                self._disagree += 1
                if self._disagree >= self.unlock_after:
                    self.locked = lang
                    self._disagree = 0
            else:
                self._disagree = 0
            return
        self._votes[lang] += 1
        best, n = self._votes.most_common(1)[0]
        if n >= self.needed:
            self.locked = best
