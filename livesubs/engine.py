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
        self._asr_key: tuple | None = None
        self._mt_key: tuple | None = None
        self.source: AudioSource | None = None
        self.pipeline: Pipeline | None = None
        self._lock = threading.Lock()

    # ---------------------------------------------------------------- models
    def load_models(self, asr_model: str = "auto", device: str = "auto", need_mt: bool = True):
        from .asr import WhisperASR
        from .translate import NLLBTranslator

        asr_model = resolve_asr_model(asr_model, device)
        with self._lock:
            key = (asr_model, device)
            if self._asr_key != key:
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
                from .translate import IdentityTranslator

                self.translator = IdentityTranslator()
        self.on_status(f"Ready ({self.asr.device.upper()})")

    # ---------------------------------------------------------------- session
    def start(self, cfg: PipelineConfig, source_kind: str = "loopback", device_id: str | None = None,
              path: str | None = None, speed: float = 1.0) -> AudioSource:
        self.stop()
        self.pipeline = Pipeline(self.asr, self.translator, cfg, self.on_caption)
        self.pipeline.start()
        self.source = make_source(source_kind, device_id=device_id or None, path=path, speed=speed)
        self.source.start(self.pipeline.push_audio, on_error=self.on_status)
        return self.source

    def stop(self, flush: bool = False):
        if self.source:
            self.source.stop()
            self.source = None
        if self.pipeline:
            self.pipeline.stop(flush=flush, timeout=60 if flush else 2)
            self.pipeline = None

    @property
    def running(self) -> bool:
        return self.pipeline is not None


def config_from_settings(s) -> PipelineConfig:
    return PipelineConfig(
        source_lang=s.source_lang,
        target_lang=s.target_lang,
        lock_language=s.lock_language,
        whisper_direct_english=s.whisper_direct_english,
        show_partials=s.show_partials,
        segmenter=SegmenterConfig(),
    )
