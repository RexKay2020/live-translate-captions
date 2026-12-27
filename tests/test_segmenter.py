import numpy as np

from livesubs.segmenter import EnergyVAD, Segmenter, SegmenterConfig

SR = 16000


def tone(sec, f=300, amp=0.3):
    t = np.arange(int(sec * SR)) / SR
    return (amp * np.sin(2 * np.pi * f * t)).astype(np.float32)


def silence(sec):
    return (np.random.default_rng(0).normal(0, 0.0005, int(sec * SR))).astype(np.float32)


def run(seg, audio, chunk=1600):
    evs = []
    for i in range(0, len(audio), chunk):
        evs.extend(seg.feed(audio[i:i + chunk]))
    evs.extend(seg.flush())
    return evs


def test_two_utterances_give_two_finals():
    seg = Segmenter(vad=EnergyVAD(), config=SegmenterConfig(partial_every=0))
    audio = np.concatenate([silence(1), tone(1.5), silence(1), tone(2), silence(1)])
    finals = [e for e in run(seg, audio) if e.kind == "final"]
    assert len(finals) == 2
    assert 1.3 < len(finals[0].audio) / SR < 2.2
    assert 0.6 < finals[0].start < 1.1
    assert finals[1].seg_id == 1


def test_long_speech_is_cut_at_max_segment():
    seg = Segmenter(vad=EnergyVAD(), config=SegmenterConfig(max_segment=3, partial_every=0))
    finals = [e for e in run(seg, np.concatenate([silence(0.5), tone(10), silence(1)])) if e.kind == "final"]
    assert len(finals) >= 3
    assert all(len(f.audio) / SR <= 3.1 for f in finals)
    assert any(f.extra.get("forced") for f in finals)


def test_partials_are_emitted_while_talking():
    seg = Segmenter(vad=EnergyVAD(), config=SegmenterConfig(partial_every=1.0))
    evs = run(seg, np.concatenate([silence(0.5), tone(4), silence(1)]))
    partials = [e for e in evs if e.kind == "partial"]
    assert len(partials) >= 2
    assert len(partials[-1].audio) > len(partials[0].audio)
    assert [e.kind for e in evs][-1] == "final"


def test_short_blip_is_ignored():
    seg = Segmenter(vad=EnergyVAD(), config=SegmenterConfig(partial_every=0, min_speech=0.3))
    evs = run(seg, np.concatenate([silence(1), tone(0.1), silence(1.5)]))
    assert not [e for e in evs if e.kind == "final"]


def test_silero_vad_on_speech_like_input():
    from livesubs.segmenter import SileroVAD

    vad = SileroVAD()
    probs_sil = [vad(np.zeros(512, np.float32)) for _ in range(20)]
    assert max(probs_sil) < 0.3


def test_short_breath_after_a_long_phrase_ends_the_caption():
    seg = Segmenter(vad=EnergyVAD(), config=SegmenterConfig(partial_every=0, max_segment=10))
    # 3 s of talk, a 0.25 s breath, more talk: cut at the breath, not at the end
    audio = np.concatenate([silence(0.5), tone(3), silence(0.25), tone(2), silence(1)])
    finals = [e for e in run(seg, audio) if e.kind == "final"]
    assert len(finals) == 2
    assert 2.8 < len(finals[0].audio) / SR < 3.7
    # but a breath early in a phrase does not cut
    seg = Segmenter(vad=EnergyVAD(), config=SegmenterConfig(partial_every=0, max_segment=10))
    audio = np.concatenate([silence(0.5), tone(1), silence(0.25), tone(1), silence(1)])
    assert len([e for e in run(seg, audio) if e.kind == "final"]) == 1


def test_forced_cut_lands_in_the_quiet_moment_not_mid_word():
    # 2.6 s of speech, a 0.15 s dip (too short to end the line), then more speech: a 3 s limit
    # should cut in the dip and carry the rest to the next piece, losing no audio.
    seg = Segmenter(vad=EnergyVAD(), config=SegmenterConfig(max_segment=3, soft_after=0, partial_every=0))
    audio = np.concatenate([silence(0.5), tone(2.6), silence(0.15), tone(2.0), silence(1)])
    finals = [e for e in run(seg, audio) if e.kind == "final"]
    assert finals[0].extra.get("forced")
    first = len(finals[0].audio) / SR
    assert 2.6 < first < 3.0, first                 # ends in the dip, before the hard limit
    total = sum(len(f.audio) for f in finals) / SR
    assert total > 4.6                              # the speech after the dip is all still there
