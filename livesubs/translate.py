"""Text translation between any two of 200 languages with Meta's NLLB-200 model.

Runs offline on CTranslate2 (int8 on CPU, float16 on an NVIDIA GPU).
"""

from __future__ import annotations

import logging
import os
import re
import threading
from collections import OrderedDict

log = logging.getLogger(__name__)

_SENT_SPLIT = re.compile(r"(?<=[.!?。！？])\s+")


class Translator:
    """Interface: translate(text, src_nllb, tgt_nllb) -> str"""

    def translate(self, text: str, src: str, tgt: str, fast: bool = False) -> str:  # pragma: no cover
        raise NotImplementedError


class IdentityTranslator(Translator):
    def translate(self, text: str, src: str, tgt: str, fast: bool = False) -> str:
        return text


class NLLBTranslator(Translator):
    def __init__(self, model_dir: str, device: str = "auto", threads: int = 0, beam_size: int = 2,
                 cache_size: int = 512):
        import ctranslate2
        import sentencepiece as spm

        from .asr import pick_device

        dev, compute = pick_device(device)
        kwargs = dict(device=dev, compute_type=compute)
        if dev == "cpu":
            from .hw import model_threads

            kwargs["intra_threads"] = threads or model_threads()
        try:
            self.model = ctranslate2.Translator(model_dir, **kwargs)
        except Exception as e:
            if dev == "cuda":
                log.warning("GPU translation init failed (%s); using CPU", e)
                self.model = ctranslate2.Translator(model_dir, device="cpu", compute_type="int8")
                dev = "cpu"
            else:
                raise
        self.device = dev
        self.sp = spm.SentencePieceProcessor()
        self.sp.Load(os.path.join(model_dir, "sentencepiece.bpe.model"))
        self.beam_size = beam_size
        self._cache: OrderedDict[tuple, str] = OrderedDict()
        self._cache_size = cache_size
        self._lock = threading.Lock()

    def _translate_batch(self, sentences: list[str], src: str, tgt: str, beam: int) -> list[str]:
        sources = [[src] + self.sp.Encode(s, out_type=str) + ["</s>"] for s in sentences]
        with self._lock:
            results = self.model.translate_batch(
                sources,
                target_prefix=[[tgt]] * len(sources),
                beam_size=beam,
                max_decoding_length=256,
                repetition_penalty=1.1,
                no_repeat_ngram_size=4,
            )
        out = []
        for r in results:
            toks = r.hypotheses[0]
            if toks and toks[0] == tgt:
                toks = toks[1:]
            out.append(self.sp.Decode(toks).strip())
        return out

    def translate(self, text: str, src: str, tgt: str, fast: bool = False) -> str:
        """fast=True (for words still being spoken) uses greedy decoding: quicker, nearly as good."""
        text = text.strip()
        if not text or src == tgt:
            return text
        key = (text, src, tgt)
        if key in self._cache:
            self._cache.move_to_end(key)
            return self._cache[key]
        sentences = [s for s in _SENT_SPLIT.split(text) if s.strip()] or [text]
        result = " ".join(self._translate_batch(sentences, src, tgt, 1 if fast else self.beam_size))
        if fast:
            return result
        self._cache[key] = result
        if len(self._cache) > self._cache_size:
            self._cache.popitem(last=False)
        return result
