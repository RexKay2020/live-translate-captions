"""Glue: loads the models once and runs a capture -> pipeline session."""

from __future__ import annotations

import logging
import threading
from typing import Callable

from .audio import AudioSource, make_source
from .models import ASR_MODELS, MT_MODELS, ensure_model, resolve_asr_model
from .pipeline import Caption, Pipeline, PipelineConfig
from .segmenter import SegmenterConfig

log = logging.getLogger(__name__)

StatusCb = Callable[[str], None]


class Engine:
    def __init__(self, on_caption: Callable[[Caption], None], on_status: StatusCb | None = None):
        self.on_caption = on_caption
        self.on_status = on_status or (lambda s: None)
        self.asr = None
        self.translator = None
        self.partial_asr = None
        self._partial_key: tuple | None = None
        self._asr_key: tuple | None = None
        self._mt_key: tuple | None = None
        self.source: AudioSource | None = None
        self.pipeline: Pipeline | None = None
        self._lock = threading.Lock()
        self.tts = None
        self.player = None
        self.speech: SpeechOut | None = None

    # ---------------------------------------------------------------- models
    def load_models(self, asr_model: str = "auto", device: str = "auto", need_mt: bool = True,
                    need_asr: bool = True):
        from .asr import WhisperASR
        from .translate import NLLBTranslator

        asr_model = resolve_asr_model(asr_model, device)
        with self._lock:
            key = (asr_model, device)
            if need_asr and self._asr_key != key:
                spec = ASR_MODELS[asr_model]
                path = ensure_model(spec, self.on_status)
                self.on_status(f"Loading speech model ({spec.label.split(' (')[0]})…")
                self.asr = WhisperASR(path, device=device)
                self._asr_key = key
            if need_mt and self._mt_key != (device,):
                spec = MT_MODELS["nllb-600m"]
                path = ensure_model(spec, self.on_status)
                self.on_status("Loading translation model…")
                self.translator = NLLBTranslator(path, device=device)
                self._mt_key = (device,)
            if not need_mt and self.translator is None:
                # English captions usually come straight from the speech model, but some
                # languages (Japanese, Chinese, ...) still need NLLB: load it only if one turns up.
                self.translator = _LazyTranslator(self, device)
        dev = getattr(self.asr, "device", None) or getattr(self.translator, "device", "cpu")
        self.on_status(f"Ready ({str(dev).upper()})")

    def prepare_partials(self, asr_model: str, device: str, wanted: bool):
        """Load the quick model for in-progress words when it helps (CPU only, beside Base or Small)."""
        from .models import partial_model_for, resolve_asr_model

        name = partial_model_for(resolve_asr_model(asr_model, device)) if wanted else None
        if name and getattr(self.asr, "device", "cpu") != "cpu":
            name = None   # a graphics card is quick enough on its own
        try:
            self.load_partial_model(name, device)
        except Exception as e:   # no internet for the 75 MB model: carry on without it
            log.warning("Quick in-progress model unavailable: %s", e)
            self.partial_asr = None

    def load_partial_model(self, name: str | None, device: str = "auto"):
        """A small quick speech model for the in-progress words, so they show sooner (None = off)."""
        from .asr import WhisperASR

        if not name:
            self.partial_asr = None
            return
        spec = ASR_MODELS[name]
        if self._partial_key != (name, device):
            path = ensure_model(spec, self.on_status)
            self.partial_asr = WhisperASR(path, device=device)
            self._partial_key = (name, device)

    def load_translator(self, device: str = "auto"):
        self.load_models(device=device, need_mt=True, need_asr=False)
        return self.translator

    # ---------------------------------------------------------------- speech output
    def get_tts(self):
        if self.tts is None:
            from .tts import TTS

            self.tts = TTS(on_status=self.on_status)
        return self.tts

    # ---------------------------------------------------------------- session
    def start(self, cfg: PipelineConfig, source_kind: str = "loopback", device_id: str | None = None,
              path: str | None = None, speed: float = 1.0, speak: dict | None = None) -> AudioSource:
        """``speak`` turns on reading the captions aloud: dict(voice="auto", rate=1.0,
        output=speaker id or None, sink=callable(Speech, Caption) instead of playing)."""
        self.stop()
        on_caption = self.on_caption
        if speak is not None:
            from .tts import Player

            sink = speak.get("sink")
            if sink is None:
                self.player = Player(device_id=speak.get("output"))
                self.player.start()
            self.speech = SpeechOut(self.get_tts(), self.player, sink, speak.get("voice", "auto"),
                                    float(speak.get("rate", 1.0)), self.on_status)
            self.speech.start()
            if source_kind == "loopback":
                source_kind = "loopback-others"  # don't hear our own voice-over

            def speaking_cb(c, _orig=self.on_caption, _sp=self.speech):
                _orig(c)
                _sp.submit(c)

            on_caption = speaking_cb
        self.pipeline = Pipeline(self.asr, self.translator, cfg, on_caption, partial_asr=self.partial_asr)
        self.source = make_source(source_kind, device_id=device_id or None, path=path, speed=speed)
        if self.player is not None and source_kind != "file":
            src, player = self.source, self.player
            # Microphones always hear the speakers; loopback only when the system can't leave us out.
            self.pipeline.mute = lambda: player.busy() and not getattr(src, "excludes_self", False)
        self.pipeline.start()
        self.source.start(self.pipeline.push_audio, on_error=self.on_status)
        return self.source

    def stop(self, flush: bool = False):
        if self.source:
            self.source.stop()
            self.source = None
        if self.pipeline:
            self.pipeline.stop(flush=flush, timeout=60 if flush else 2)
            self.pipeline = None
        if self.speech:
            self.speech.stop(flush=flush)
            self.speech = None
        if self.player:
            if flush:
                self.player.wait_idle(120)
            self.player.stop()
            self.player = None

    @property
    def running(self) -> bool:
        return self.pipeline is not None


class _LazyTranslator:
    def __init__(self, engine, device):
        self.engine, self.device, self.real = engine, device, None
        self._lock = threading.Lock()

    def translate(self, text, src, tgt, fast=False):
        with self._lock:
            if self.real is None:
                real = self.engine.load_translator(self.device)
                self.real = real if real is not self else None
                if self.real is None:
                    from .translate import IdentityTranslator

                    self.real = IdentityTranslator()
        return self.real.translate(text, src, tgt, fast=fast)


class SpeechOut:
    """Turns final captions into speech on a background thread (synthesis can take a moment)."""

    def __init__(self, tts, player, sink, voice: str, rate: float, on_status):
        import queue

        self.tts, self.player, self.sink = tts, player, sink
        self.voice, self.rate, self.on_status = voice, rate, on_status
        self.q: queue.Queue = queue.Queue()
        self._thread: threading.Thread | None = None
        self.spoken = 0
        self.errors: list[str] = []

    def start(self):
        self._thread = threading.Thread(target=self._run, name="speech-synth", daemon=True)
        self._thread.start()

    def submit(self, c: Caption):
        if c.kind == "final" and c.text and not c.extra.get("dropped") and c.target_lang:
            if self.sink is None and self.q.qsize() >= 2:  # live: stay close to the film
                try:
                    self.q.get_nowait()
                except Exception:
                    pass
            self.q.put(c)

    def stop(self, flush: bool = False):
        self.q.put(None)
        if self._thread:
            self._thread.join(timeout=300 if flush else 1)

    def _run(self):
        while True:
            c = self.q.get()
            if c is None:
                break
            try:
                sp = self.tts.synth(c.text, c.target_lang, self.voice, self.rate)
                self.spoken += 1
                if self.sink:
                    self.sink(sp, c)
                elif self.player:
                    self.player.say(sp)
            except Exception as e:
                log.warning("Speech failed: %s", e)
                if str(e) not in self.errors:
                    self.errors.append(str(e))
                    self.on_status(f"Can't speak: {e}")


def config_from_settings(s) -> PipelineConfig:
    return PipelineConfig(
        source_lang=s.source_lang,
        target_lang=s.target_lang,
        lock_language=s.lock_language,
        whisper_direct_english=s.whisper_direct_english,
        show_partials=s.show_partials,
        segmenter=SegmenterConfig(),
    )
