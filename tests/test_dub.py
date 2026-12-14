import numpy as np

from livesubs import dub, subtitles
from livesubs.tts import Speech


class FakeTTS:
    def __init__(self):
        self.calls = []

    def prepare(self, *a):
        pass

    def synth(self, text, tgt, voice, speed):
        self.calls.append((text, speed))
        n = int(16000 * 1.0 / speed)
        return Speech(0.5 * np.sin(np.arange(n) * 2 * np.pi * 440 / 16000).astype(np.float32), 16000, "x")


def test_voiceover_track(tmp_path, monkeypatch):
    import av
    import wave

    src = tmp_path / "film.wav"
    rate = 44100
    tone = (0.3 * np.sin(np.arange(rate * 4) * 2 * np.pi * 200 / rate) * 32767).astype("<i2")
    with wave.open(str(src), "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(rate)
        w.writeframes(tone.tobytes())
    monkeypatch.setattr(subtitles, "translated_segments",
                        lambda *a, **k: [(1.0, 1.5, "Hello there", "Hola"), (1.6, 3.0, "Bye", "Adiós")])
    tts = FakeTTS()
    out = dub.make_voiceover(None, None, tts, str(src), "eng_Latn")
    assert out.endswith("film.en.voiceover.m4a")
    assert tts.calls[1][1] > 1.0  # first line squeezed into its 0.6 s slot
    with av.open(out) as c:
        st = c.streams.audio[0]
        frames = [f.to_ndarray() for f in c.decode(st)]
    audio = np.concatenate(frames, axis=1)
    assert audio.shape[0] == 2 and abs(audio.shape[1] / 48000 - 4.0) < 0.2
    before = np.abs(audio[0, int(0.2 * 48000):int(0.8 * 48000)]).mean()
    assert before > 0.1  # film sound kept outside the lines
