"""Streaming speech segmentation.

Audio arrives in small chunks. A voice-activity detector (Silero VAD, which is
bundled with faster-whisper) marks speech frames. The segmenter groups speech
into utterances and emits:

* ``partial`` events while someone is still talking (so captions appear quickly),
* ``final`` events when they pause, or when an utterance gets too long.
"""

from __future__ import annotations

import os
from dataclasses import dataclass, field

import numpy as np

SAMPLE_RATE = 16000
FRAME = 512  # Silero frame at 16 kHz (32 ms)
CONTEXT = 64


class SileroVAD:
    """Stateful frame-by-frame Silero VAD using the ONNX model shipped with faster-whisper."""

    def __init__(self, model_path: str | None = None):
        import onnxruntime

        if model_path is None:
            from faster_whisper.utils import get_assets_path

            model_path = os.path.join(get_assets_path(), "silero_vad_v6.onnx")
        opts = onnxruntime.SessionOptions()
        opts.inter_op_num_threads = 1
        opts.intra_op_num_threads = 1
        opts.log_severity_level = 4
        self.session = onnxruntime.InferenceSession(model_path, providers=["CPUExecutionProvider"],
                                                    sess_options=opts)
        self.reset()

    def reset(self):
        self.h = np.zeros((1, 1, 128), dtype=np.float32)
        self.c = np.zeros((1, 1, 128), dtype=np.float32)
        self.context = np.zeros(CONTEXT, dtype=np.float32)

    def __call__(self, frame: np.ndarray) -> float:
        x = np.concatenate([self.context, frame.astype(np.float32)])[None, :]
        prob, self.h, self.c = self.session.run(None, {"input": x, "h": self.h, "c": self.c})
        self.context = frame[-CONTEXT:].astype(np.float32)
        return float(np.asarray(prob).reshape(-1)[0])


class EnergyVAD:
    """Fallback detector (no model needed): adaptive energy threshold. Used in tests."""

    def __init__(self, ratio: float = 3.0):
        self.ratio = ratio
        self.floor = 1e-4

    def reset(self):
        self.floor = 1e-4

    def __call__(self, frame: np.ndarray) -> float:
        e = float(np.sqrt(np.mean(frame.astype(np.float64) ** 2)) + 1e-9)
        if e < self.floor * self.ratio:
            self.floor = 0.95 * self.floor + 0.05 * e
        else:
            self.floor = 0.999 * self.floor + 0.001 * e
        return 1.0 if e > max(self.floor * self.ratio, 0.003) else 0.0


@dataclass
class SegmenterConfig:
    threshold: float = 0.5          # speech probability to start speech
    neg_threshold: float = 0.35     # below this counts as silence
    min_silence: float = 0.3        # pause (s) that ends an utterance
    max_segment: float = 7.5        # force a cut after this many seconds of speech
    # Long pieces are heard far more accurately (whole phrases, fewer cut words); the in-progress
    # captions keep the screen up to date meanwhile. Measured on real speech: heard-word errors
    # fell from 16% to 6-9% against 2.5 s / 5 s pieces.
    soft_after: float = 3.5         # after this much speech, a short breath is enough to cut
    soft_silence: float = 0.2       # ...this long
    min_speech: float = 0.25        # ignore blips shorter than this
    pre_roll: float = 0.3           # audio kept from before speech starts
    partial_every: float = 0.3      # seconds of new speech between partial updates (0 = off)


@dataclass
class SegmentEvent:
    kind: str                     # "partial" or "final"
    audio: np.ndarray
    seg_id: int
    start: float                  # stream time (s) the utterance began
    end: float                    # stream time (s) of the last sample included
    extra: dict = field(default_factory=dict)


class Segmenter:
    def __init__(self, vad=None, config: SegmenterConfig | None = None):
        self.vad = vad if vad is not None else SileroVAD()
        self.cfg = config or SegmenterConfig()
        self.reset()

    def reset(self):
        self.vad.reset()
        self._pending = np.zeros(0, dtype=np.float32)
        self._frames_total = 0
        self._preroll: list[np.ndarray] = []
        self._speech: list[np.ndarray] = []
        self._probs: list[float] = []      # speech probability of each frame in _speech
        self._in_speech = False
        self._silence_frames = 0
        self._speech_frames = 0
        self._since_partial = 0
        self._seg_start = 0.0
        self._seg_id = 0

    @property
    def stream_time(self) -> float:
        return self._frames_total * FRAME / SAMPLE_RATE

    def _frames(self, seconds: float) -> int:
        return max(1, int(round(seconds * SAMPLE_RATE / FRAME)))

    def feed(self, chunk: np.ndarray) -> list[SegmentEvent]:
        events: list[SegmentEvent] = []
        buf = np.concatenate([self._pending, np.asarray(chunk, dtype=np.float32)])
        n = len(buf) // FRAME
        for i in range(n):
            frame = buf[i * FRAME:(i + 1) * FRAME]
            p = self.vad(frame)
            self._frames_total += 1
            ev = self._step(frame, p)
            if ev:
                events.extend(ev)
        self._pending = buf[n * FRAME:]
        return events

    def flush(self) -> list[SegmentEvent]:
        """End of stream: emit whatever speech is buffered."""
        if self._in_speech and self._speech_frames >= self._frames(self.cfg.min_speech):
            return [self._finalize()]
        self._in_speech = False
        self._speech, self._probs = [], []
        return []

    def _step(self, frame: np.ndarray, p: float) -> list[SegmentEvent] | None:
        cfg = self.cfg
        if not self._in_speech:
            self._preroll.append(frame)
            if len(self._preroll) > self._frames(cfg.pre_roll):
                self._preroll.pop(0)
            if p >= cfg.threshold:
                self._in_speech = True
                self._speech = list(self._preroll)
                self._probs = [0.0] * len(self._speech)
                self._preroll = []
                self._speech_frames = 1
                self._silence_frames = 0
                self._since_partial = 0
                self._seg_start = self.stream_time - len(self._speech) * FRAME / SAMPLE_RATE
            return None

        self._speech.append(frame)
        self._probs.append(p)
        if p < cfg.neg_threshold:
            self._silence_frames += 1
        else:
            self._silence_frames = 0
            self._speech_frames += 1
        self._since_partial += 1

        if self._silence_frames >= self._frames(cfg.min_silence):
            if self._speech_frames >= self._frames(cfg.min_speech):
                # trim most of the trailing silence, keep ~150 ms
                keep = self._silence_frames - self._frames(0.15)
                if keep > 0:
                    self._speech, self._probs = self._speech[:-keep], self._probs[:-keep]
                return [self._finalize()]
            self._in_speech = False
            self._speech, self._probs = [], []
            return None

        dur = len(self._speech) * FRAME / SAMPLE_RATE
        # Long phrase and a short breath: cut here rather than waiting for a full pause, so the
        # caption comes sooner and long sentences don't wait for the 5-second limit.
        if (cfg.soft_after > 0 and dur >= cfg.soft_after
                and self._silence_frames >= self._frames(cfg.soft_silence)
                and self._speech_frames >= self._frames(cfg.min_speech)):
            keep = self._silence_frames - self._frames(0.1)
            if keep > 0:
                self._speech, self._probs = self._speech[:-keep], self._probs[:-keep]
            return [self._finalize()]
        if dur >= cfg.max_segment:
            return [self._finalize(forced=True)]

        # No in-progress update once a pause has begun: the finished line is about to be made, and an
        # update started now would only make it wait.
        if cfg.partial_every > 0 and self._since_partial >= self._frames(cfg.partial_every) \
                and self._silence_frames < 2:
            self._since_partial = 0
            return [SegmentEvent("partial", np.concatenate(self._speech), self._seg_id,
                                 self._seg_start, self.stream_time)]
        return None

    def _finalize(self, forced: bool = False) -> SegmentEvent:
        carry: list[np.ndarray] = []
        carry_p: list[float] = []
        if forced and len(self._speech) > self._frames(2.0):
            # Nobody paused for a while. Rather than cut mid-word at the limit, cut at the quietest
            # moment of the last 1.5 s and start the next piece with the rest.
            window = self._frames(1.5)
            n = len(self._probs)
            lo = max(1, n - window)
            k = min(range(lo, n - 1), key=lambda i: self._probs[i] + self._probs[i + 1])
            if self._probs[k] < 0.9:
                carry, carry_p = self._speech[k + 1:], self._probs[k + 1:]
                self._speech, self._probs = self._speech[:k + 1], self._probs[:k + 1]
        audio = np.concatenate(self._speech) if self._speech else np.zeros(0, np.float32)
        end = self.stream_time - len(carry) * FRAME / SAMPLE_RATE
        ev = SegmentEvent("final", audio, self._seg_id, self._seg_start, end, {"forced": forced})
        self._seg_id += 1
        self._speech, self._probs = carry, carry_p
        self._since_partial = 0
        if forced:
            # speech continues: start the next utterance straight away
            self._in_speech = True
            self._speech_frames = max(1, sum(1 for q in carry_p if q >= self.cfg.neg_threshold))
            self._silence_frames = 0
            self._seg_start = end
        else:
            self._in_speech = False
            self._preroll = []
        return ev
