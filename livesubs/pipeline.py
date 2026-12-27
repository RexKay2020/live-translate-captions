"""The live pipeline: audio -> speech segments -> Whisper -> NLLB -> caption events."""

from __future__ import annotations

import logging
import queue
import threading
import time
from dataclasses import dataclass, field
from typing import Callable

import numpy as np

from . import languages as L
from .asr import LanguageLock, Transcript, looks_like_hallucination
from .segmenter import SegmentEvent, Segmenter, SegmenterConfig

log = logging.getLogger(__name__)


@dataclass
class Caption:
    kind: str               # "partial" | "final" | "status" | "error"
    seg_id: int = -1
    source_text: str = ""
    text: str = ""          # translated text (what the overlay shows)
    source_lang: str | None = None
    target_lang: str | None = None
    start: float = 0.0      # stream time of utterance start (s)
    end: float = 0.0        # stream time of utterance end (s)
    latency: float = 0.0    # seconds from end of speech to caption ready
    asr_time: float = 0.0
    mt_time: float = 0.0
    message: str = ""
    extra: dict = field(default_factory=dict)


@dataclass
class PipelineConfig:
    source_lang: str = L.AUTO           # whisper code or "auto"
    target_lang: str = "eng_Latn"       # NLLB code
    lock_language: bool = True
    whisper_direct_english: bool = True  # use Whisper's own translate task when target is English
    show_partials: bool = True
    pair: tuple[str, str] | None = None  # conversation: two NLLB codes, each side translated to the other
    final_beam: int = 0                 # beam width for finished lines; 0 = 5 when this PC is quick enough
    partial_rest: float = 1.0           # wait this many times an update's cost before the next one
    segmenter: SegmenterConfig = field(default_factory=SegmenterConfig)


CaptionCb = Callable[[Caption], None]


def _words(text: str) -> list[str]:
    import re

    return re.findall(r"\w+", text.lower())


def _echoes(text: str, prev: str) -> bool:
    """True when ``text`` mostly repeats ``prev`` (the line before), or repeats itself."""
    w = _words(text)
    if len(w) < 3:
        return False
    grams = [tuple(w[i:i + 3]) for i in range(len(w) - 2)]
    if len(grams) >= 2 and len(set(grams)) <= len(grams) / 2:
        return True   # "in the form of APS, in the form of APS, in the form of"
    p = _words(prev)
    if len(p) < 3:
        return False
    pg = {tuple(p[i:i + 3]) for i in range(len(p) - 2)}
    return sum(g in pg for g in grams) / len(grams) >= 0.5


class Pipeline:
    """Consumes audio chunks on a worker thread and emits captions through a callback.

    ``asr`` must provide ``transcribe(audio, language, task, prompt) -> Transcript``.
    ``translator`` must provide ``translate(text, src_nllb, tgt_nllb) -> str``.
    """

    def __init__(self, asr, translator, config: PipelineConfig, on_caption: CaptionCb,
                 vad=None, clock: Callable[[], float] = time.perf_counter, partial_asr=None):
        self.asr = asr
        self.partial_asr = partial_asr  # a small quick model for in-progress words (finals use ``asr``)
        self.translator = translator
        self.cfg = config
        self.on_caption = on_caption
        self.clock = clock
        self.segmenter = Segmenter(vad=vad, config=config.segmenter)
        self.lang_lock = LanguageLock()
        self._q: queue.Queue = queue.Queue()
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None
        self._audio_clock: list[tuple[float, float]] = []  # (stream_time_end, wallclock) per chunk
        self._stream_samples = 0
        self._prev_text = ""
        self.stats: list[Caption] = []
        self.mute: Callable[[], bool] | None = None  # while true, incoming audio is replaced by silence

    # ---------------------------------------------------------------- input side
    def push_audio(self, chunk: np.ndarray):
        """Called from the audio thread."""
        if self.mute is not None and self.mute():
            chunk = np.zeros(len(chunk), np.float32)  # our own voice is playing: don't listen to it
        self._stream_samples += len(chunk)
        self._q.put((chunk, self._stream_samples / 16000.0, self.clock()))

    def start(self):
        self._stop.clear()
        self._thread = threading.Thread(target=self._run, name="pipeline", daemon=True)
        self._thread.start()

    def stop(self, flush: bool = True, timeout: float = 30.0):
        if flush:
            self._q.put(None)
        else:
            self._stop.set()
        if self._thread:
            self._thread.join(timeout=timeout)
        self._stop.set()

    def wait_idle(self, timeout: float = 60.0) -> bool:
        t0 = time.time()
        while time.time() - t0 < timeout:
            if self._q.empty() and not self._busy:
                return True
            time.sleep(0.05)
        return False

    # ---------------------------------------------------------------- worker side
    _busy = False
    _partial_cost = 0.0      # seconds the last partial update took
    _last_partial_end = 0.0  # clock() when it finished

    def _wallclock_for(self, stream_t: float) -> float:
        for st, wc in reversed(self._audio_clock):
            if st <= stream_t + 1e-6:
                return wc
        return self._audio_clock[0][1] if self._audio_clock else self.clock()

    def _run(self):
        while not self._stop.is_set():
            try:
                item = self._q.get(timeout=0.1)
            except queue.Empty:
                continue
            self._busy = True
            try:
                if item is None:
                    for ev in self.segmenter.flush():
                        self._handle(ev, backlog=0)
                    break
                # drain everything queued so we never fall further behind real time
                chunks = [item]
                while True:
                    try:
                        nxt = self._q.get_nowait()
                    except queue.Empty:
                        break
                    if nxt is None:
                        self._q.put(None)
                        break
                    chunks.append(nxt)
                events: list[SegmentEvent] = []
                for chunk, st, wc in chunks:
                    self._audio_clock.append((st, wc))
                    events.extend(self.segmenter.feed(chunk))
                if len(self._audio_clock) > 2000:
                    self._audio_clock = self._audio_clock[-1000:]
                # Skip stale partials: only the newest one matters, and none if a final follows.
                finals = [e for e in events if e.kind == "final"]
                partials = [e for e in events if e.kind == "partial"]
                todo = finals[:]
                if partials and self.cfg.show_partials:
                    last_p = partials[-1]
                    # keep partial updates to about half of the worker's time so finals never queue up
                    rested = self.clock() - self._last_partial_end >= self.cfg.partial_rest * self._partial_cost
                    if not any(f.seg_id >= last_p.seg_id for f in finals) and self._q.qsize() < 3 \
                            and not finals and rested:
                        todo.append(last_p)
                for ev in todo:
                    self._handle(ev, backlog=self._q.qsize())
            except Exception as e:
                log.exception("Pipeline error")
                self.on_caption(Caption(kind="error", message=str(e)))
            finally:
                self._busy = False

    def _src_language(self, seconds: float = 99.0) -> str | None:
        if self.cfg.source_lang and self.cfg.source_lang != L.AUTO:
            return self.cfg.source_lang
        if self.cfg.lock_language and self.lang_lock.locked:
            return self.lang_lock.locked
        if seconds < LanguageLock.SHORT and self.lang_lock.last:
            return self.lang_lock.last  # too short to detect reliably
        return None

    def _pair_side(self, audio: np.ndarray) -> tuple[str | None, str]:
        """Conversation mode: which of the two people spoke, and so which language to answer in."""
        a, b = self.cfg.pair
        wa, wb = L.nllb_to_whisper(a), L.nllb_to_whisper(b)
        if self.cfg.source_lang and self.cfg.source_lang != L.AUTO:
            heard = self.cfg.source_lang
        elif wa and wb and hasattr(self.asr, "pick_language"):
            heard, _ = self.asr.pick_language(audio, [wa, wb])
        else:
            heard = wa or wb  # only one side can be recognised (e.g. Twi): assume that side
        if heard and heard == wb and wa != wb:
            return heard, a
        return heard, b

    QUICK_ASR = 0.45         # s: a plain (greedy) pass this quick leaves time for a careful final pass
    SLOW_ASR = 0.9           # s: a plain pass this slow means a slow PC: keep pieces short and plain
    SLOW_CAPTION = 4.0       # s: a finished line this late also means the PC can't keep up
    _greedy_time = None      # running average of plain passes on this PC
    _beam_too_slow = False   # a careful pass took too long once: plain passes from then on
    slow_mode = False        # this PC is slow: shorter pieces, plain passes (decided while running)

    def _final_beam(self) -> int:
        if self.cfg.final_beam > 0:
            return self.cfg.final_beam
        # Beam search hears words more accurately but costs time; only use it where the PC is quick.
        if self.slow_mode or self._beam_too_slow or self._q.qsize() > 1:
            return 1
        return 5 if self._greedy_time is not None and self._greedy_time < self.QUICK_ASR else 1

    def _check_speed(self, latency: float):
        """Fall back to the quicker, shorter pieces on a PC that can't keep up with the longer ones."""
        if self.slow_mode or self.cfg.final_beam > 0:
            return
        if latency > self.SLOW_CAPTION or (self._greedy_time or 0) > self.SLOW_ASR:
            self.slow_mode = True
            seg = self.segmenter.cfg
            seg.soft_after, seg.max_segment = min(seg.soft_after, 2.5), min(seg.max_segment, 5.0)
            log.info("This PC is busy or slow (caption %.1fs, speech pass %.2fs): shorter pieces from now on",
                     latency, self._greedy_time or 0)

    def _transcribe(self, audio, language, task, prompt, beam, asr=None):
        asr = asr or self.asr
        t0 = self.clock()
        if beam > 1:
            try:
                tr = asr.transcribe(audio, language=language, task=task, prompt=prompt, beam_size=beam)
                if self.clock() - t0 > 1.2:
                    self._beam_too_slow = True   # the PC got busy: plain passes from now on
                return tr
            except TypeError:   # a speech engine without beam search
                pass
        tr = asr.transcribe(audio, language=language, task=task, prompt=prompt)
        if asr is self.asr:
            dt = self.clock() - t0
            self._greedy_time = dt if self._greedy_time is None else 0.7 * self._greedy_time + 0.3 * dt
        return tr

    def _handle(self, ev: SegmentEvent, backlog: int):
        if len(ev.audio) < 16000 * 0.3:
            return
        tgt = self.cfg.target_lang
        seconds = len(ev.audio) / 16000
        lang = self._src_language(seconds)
        if self.cfg.pair:
            if ev.kind != "final":
                return
            lang, tgt = self._pair_side(ev.audio)
        use_direct = (self.cfg.whisper_direct_english and tgt == "eng_Latn"
                      and (lang is None or lang in L.DIRECT_ENGLISH_OK))
        t0 = self.clock()
        beam = self._final_beam() if ev.kind == "final" else 1
        asr = self.partial_asr if (ev.kind == "partial" and self.partial_asr is not None) else self.asr
        tr: Transcript = self._transcribe(ev.audio, language=lang,
                                          task="translate" if use_direct else "transcribe",
                                          prompt=self._prev_text[-200:] if ev.kind == "final" else None,
                                          beam=beam, asr=asr)
        if ev.kind == "final" and _echoes(tr.text, self._prev_text):
            # Whisper sometimes copies the previous line (given as context) instead of hearing this one.
            tr = self._transcribe(ev.audio, language=lang, task="translate" if use_direct else "transcribe",
                                  prompt=None, beam=beam, asr=asr)
        t1 = self.clock()
        if self.cfg.source_lang == L.AUTO and ev.kind == "final" and not self.cfg.pair:
            self.lang_lock.observe(tr.language, tr.language_prob, seconds if lang is None else 0.0)
        if looks_like_hallucination(tr):
            if ev.kind == "final":
                self.on_caption(Caption(kind="final", seg_id=ev.seg_id, start=ev.start, end=ev.end,
                                        extra={"dropped": True}))
            return
        src_lang = lang or tr.language
        src_nllb = L.whisper_to_nllb(src_lang)
        if use_direct and lang is None and src_lang not in L.DIRECT_ENGLISH_OK and src_nllb:
            # The speech model can't translate this language well: transcribe it and use NLLB.
            tr = self._transcribe(ev.audio, language=src_lang, task="transcribe", prompt=None, beam=beam, asr=asr)
            use_direct = False
        if use_direct:
            text = tr.text
            source_text = ""
        elif src_nllb is None:
            text = tr.text  # language NLLB can't read: show the original
            source_text = tr.text
        else:
            text = self.translator.translate(tr.text, src_nllb, tgt, fast=ev.kind == "partial")
            source_text = tr.text
        t2 = self.clock()
        if ev.kind == "partial":
            self._partial_cost, self._last_partial_end = t2 - t0, t2
        speech_end_wallclock = self._wallclock_for(ev.end)
        cap = Caption(kind=ev.kind, seg_id=ev.seg_id, source_text=source_text, text=text,
                      source_lang=src_lang, target_lang=tgt, start=ev.start, end=ev.end,
                      latency=t2 - speech_end_wallclock, asr_time=t1 - t0, mt_time=t2 - t1,
                      extra={"backlog": backlog, "lang_prob": tr.language_prob,
                             "forced": ev.extra.get("forced", False)})
        if ev.kind == "final":
            self._prev_text = tr.text
            self.stats.append(cap)
            self._check_speed(cap.latency)
        self.on_caption(cap)
