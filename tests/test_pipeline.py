import time

import numpy as np

from livesubs.asr import LanguageLock, Transcript, looks_like_hallucination
from livesubs.pipeline import Pipeline, PipelineConfig
from livesubs.segmenter import EnergyVAD, SegmenterConfig

SR = 16000


def tone(sec, f=300):
    return (0.3 * np.sin(2 * np.pi * f * np.arange(int(sec * SR)) / SR)).astype(np.float32)


def sil(sec):
    return np.zeros(int(sec * SR), np.float32) + 1e-5


class FakeASR:
    def __init__(self, texts, lang="es"):
        self.texts = list(texts)
        self.lang = lang
        self.calls = []

    def transcribe(self, audio, language=None, task="transcribe", prompt=None):
        self.calls.append((len(audio), language, task))
        text = self.texts.pop(0) if self.texts else "hola"
        return Transcript(text=text, language=self.lang, language_prob=0.95, task=task)


class FakeMT:
    def __init__(self):
        self.calls = []

    def translate(self, text, src, tgt, fast=False):
        self.calls.append((text, src, tgt))
        return f"[{tgt}] {text}"


def run_pipeline(asr, mt, cfg, audio):
    caps = []
    p = Pipeline(asr, mt, cfg, caps.append, vad=EnergyVAD())
    p.start()
    for i in range(0, len(audio), 1600):
        p.push_audio(audio[i:i + 1600])
    p.stop(flush=True)
    return caps


def test_captions_are_translated_into_the_target():
    asr, mt = FakeASR(["hola amigo", "buenas noches"]), FakeMT()
    cfg = PipelineConfig(target_lang="fra_Latn", show_partials=False, segmenter=SegmenterConfig(partial_every=0))
    caps = run_pipeline(asr, mt, cfg, np.concatenate([sil(0.5), tone(1.5), sil(1), tone(1.5), sil(1)]))
    finals = [c for c in caps if c.kind == "final"]
    assert [c.text for c in finals] == ["[fra_Latn] hola amigo", "[fra_Latn] buenas noches"]
    assert finals[0].source_lang == "es"
    assert mt.calls[0][1:] == ("spa_Latn", "fra_Latn")
    assert all(c.latency >= 0 for c in finals)


def test_language_gets_locked_after_confident_detections():
    asr, mt = FakeASR(["uno", "dos", "tres"]), FakeMT()
    cfg = PipelineConfig(target_lang="eng_Latn", show_partials=False, segmenter=SegmenterConfig(partial_every=0))
    run_pipeline(asr, mt, cfg, np.concatenate([sil(0.5)] + [tone(2), sil(1)] * 3))
    assert asr.calls[0][1] is None
    assert asr.calls[-1][1] == "es"


def test_short_line_uses_last_confident_language():
    asr, mt = FakeASR(["una frase larga", "und so"]), FakeMT()
    cfg = PipelineConfig(target_lang="fra_Latn", show_partials=False, segmenter=SegmenterConfig(partial_every=0))
    run_pipeline(asr, mt, cfg, np.concatenate([sil(0.5), tone(2), sil(1), tone(0.8), sil(1)]))
    assert asr.calls[0][1] is None
    assert asr.calls[1][1] == "es"  # short line isn't re-detected


def test_short_lines_do_not_vote():
    lock = LanguageLock()
    lock.observe("de", 0.95, seconds=0.7)
    assert lock.last is None and lock.locked is None


def test_english_target_uses_whisper_translate_by_default():
    asr, mt = FakeASR(["hola amigo"]), FakeMT()
    cfg = PipelineConfig(target_lang="eng_Latn", show_partials=False, segmenter=SegmenterConfig(partial_every=0))
    caps = run_pipeline(asr, mt, cfg, np.concatenate([sil(0.5), tone(2), sil(1)]))
    assert asr.calls[0][2] == "translate" and not mt.calls
    assert [c.text for c in caps if c.kind == "final"] == ["hola amigo"]


def test_japanese_to_english_uses_nllb_not_whisper_translate():
    asr, mt = FakeASR(["(bad translation)", "こんにちは"], lang="ja"), FakeMT()
    cfg = PipelineConfig(target_lang="eng_Latn", show_partials=False, segmenter=SegmenterConfig(partial_every=0))
    caps = run_pipeline(asr, mt, cfg, np.concatenate([sil(0.5), tone(2), sil(1)]))
    assert [c[2] for c in asr.calls] == ["translate", "transcribe"] and asr.calls[1][1] == "ja"
    assert mt.calls[0] == ("こんにちは", "jpn_Jpan", "eng_Latn")
    assert [c.text for c in caps if c.kind == "final"] == ["[eng_Latn] こんにちは"]


def test_pair_mode_translates_each_side_to_the_other():
    class PairASR(FakeASR):
        def pick_language(self, audio, candidates):
            return self.lang, 0.9

    asr, mt = PairASR(["hello there"], lang="en"), FakeMT()
    cfg = PipelineConfig(target_lang="eng_Latn", pair=("eng_Latn", "spa_Latn"), show_partials=False,
                         segmenter=SegmenterConfig(partial_every=0))
    caps = [c for c in run_pipeline(asr, mt, cfg, np.concatenate([sil(0.5), tone(2), sil(1)])) if c.kind == "final"]
    assert caps[0].target_lang == "spa_Latn" and caps[0].text == "[spa_Latn] hello there"


def test_fixed_source_language_is_passed_to_whisper():
    asr, mt = FakeASR(["bonjour"], lang="fr"), FakeMT()
    cfg = PipelineConfig(source_lang="fr", target_lang="deu_Latn", show_partials=False,
                         segmenter=SegmenterConfig(partial_every=0))
    run_pipeline(asr, mt, cfg, np.concatenate([sil(0.5), tone(1), sil(1)]))
    assert asr.calls[0][1] == "fr"
    assert mt.calls[0][1:] == ("fra_Latn", "deu_Latn")


def test_whisper_direct_english_skips_translator():
    asr, mt = FakeASR(["hello"]), FakeMT()
    cfg = PipelineConfig(target_lang="eng_Latn", whisper_direct_english=True, show_partials=False,
                         segmenter=SegmenterConfig(partial_every=0))
    caps = run_pipeline(asr, mt, cfg, np.concatenate([sil(0.5), tone(1), sil(1)]))
    assert asr.calls[0][2] == "translate"
    assert not mt.calls
    assert [c.text for c in caps if c.kind == "final"] == ["hello"]


def test_same_language_is_not_translated_by_real_translator_logic():
    from livesubs.translate import IdentityTranslator

    assert IdentityTranslator().translate("x", "eng_Latn", "eng_Latn") == "x"


def test_hallucinations_are_dropped():
    asr, mt = FakeASR(["Thanks for watching!", "Subtitles by the Amara.org community"]), FakeMT()
    cfg = PipelineConfig(target_lang="fra_Latn", show_partials=False, segmenter=SegmenterConfig(partial_every=0))
    caps = run_pipeline(asr, mt, cfg, np.concatenate([sil(0.5), tone(1), sil(1), tone(1), sil(1)]))
    assert not [c for c in caps if c.text]
    assert not mt.calls


def test_partials_are_shown_during_long_speech():
    asr, mt = FakeASR(["a", "a b", "a b c", "a b c d", "a b c d e"]), FakeMT()
    cfg = PipelineConfig(target_lang="fra_Latn", show_partials=True, segmenter=SegmenterConfig(partial_every=1.0))
    caps = []
    p = Pipeline(asr, mt, cfg, caps.append, vad=EnergyVAD())
    p.start()
    audio = np.concatenate([sil(0.5), tone(4), sil(1)])
    for i in range(0, len(audio), 1600):
        p.push_audio(audio[i:i + 1600])
        time.sleep(0.002)
    p.stop(flush=True)
    kinds = [c.kind for c in caps]
    assert "partial" in kinds and kinds[-1] == "final"


def test_hallucination_detector():
    assert looks_like_hallucination(Transcript("", "en", 1))
    assert looks_like_hallucination(Transcript("♪ ♪", "en", 1))
    assert looks_like_hallucination(Transcript("la la la la la la la", "es", 1))
    assert not looks_like_hallucination(Transcript("Thank you.", "en", 1))
    assert not looks_like_hallucination(Transcript("¿Dónde está la estación?", "es", 1))


def test_language_lock_switches_after_sustained_change():
    lock = LanguageLock()
    lock.observe("es", 0.9)
    lock.observe("es", 0.9)
    assert lock.locked == "es"
    lock.observe("en", 0.95)
    assert lock.locked == "es"
    lock.observe("en", 0.95)
    lock.observe("en", 0.95)
    assert lock.locked == "en"


def test_collapse_repeats():
    from livesubs.asr import collapse_repeats

    assert collapse_repeats("36.16." + "19." * 80) == ""
    assert collapse_repeats("Hola, ¿qué tal? Bien.") == "Hola, ¿qué tal? Bien."
    kept = collapse_repeats("Er sagte nein nein nein nein nein und ging dann nach Hause zurück.")
    assert kept.count("nein") == 1 and "nach Hause" in kept


def test_lazy_translator_loads_nllb_only_when_needed():
    from livesubs.engine import _LazyTranslator

    class Eng:
        loads = 0

        def load_translator(self, device):
            Eng.loads += 1
            return FakeMT()

    lt = _LazyTranslator(Eng(), "cpu")
    assert Eng.loads == 0
    assert lt.translate("こんにちは", "jpn_Jpan", "eng_Latn") == "[eng_Latn] こんにちは"
    lt.translate("x", "jpn_Jpan", "eng_Latn")
    assert Eng.loads == 1


def test_careful_final_pass_only_on_a_quick_pc():
    from livesubs.pipeline import Pipeline, PipelineConfig

    p = Pipeline(asr=None, translator=None, config=PipelineConfig(), on_caption=lambda c: None,
                 vad=__import__("livesubs.segmenter", fromlist=["x"]).EnergyVAD())
    assert p._final_beam() == 1            # nothing measured yet: plain pass
    p._greedy_time = 0.3
    assert p._final_beam() == 5            # quick PC: beam search for finished lines
    p._greedy_time = 0.6
    assert p._final_beam() == 1            # middling PC: keep captions on time
    p._greedy_time = 0.3
    p._check_speed(5.0)                    # a line came 5 s late: this PC can't keep up
    assert p.slow_mode and p._final_beam() == 1
    assert p.segmenter.cfg.max_segment == 5.0 and p.segmenter.cfg.soft_after == 2.5
    p.cfg.final_beam = 3
    assert p._final_beam() == 3            # an explicit choice wins


def test_a_line_that_copies_the_previous_one_is_heard_again():
    from livesubs.pipeline import _echoes

    assert _echoes("in the form of APS, in the form of", "For example, in the form of APS,")
    assert _echoes("in the form of APS, in the form of APS, in the form of", "")
    assert not _echoes("to be able to escape to the deep sea.", "For example, in the APS format.")
    assert not _echoes("and the authorities confirmed", "While there are reports that the toll is 8")
