import numpy as np
import pytest

from livesubs.audio import Resampler


def dominant_freq(x, rate):
    spec = np.abs(np.fft.rfft(x * np.hanning(len(x))))
    return np.fft.rfftfreq(len(x), 1 / rate)[np.argmax(spec)]


@pytest.mark.parametrize("rate", [48000, 44100, 32000, 16000])
def test_resampler_keeps_pitch_and_length(rate):
    t = np.arange(rate * 2) / rate
    stereo = np.stack([np.sin(2 * np.pi * 440 * t)] * 2, axis=1).astype(np.float32)
    rs = Resampler(rate)
    out = np.concatenate([rs.process(stereo[i:i + 4800]) for i in range(0, len(stereo), 4800)])
    assert abs(len(out) - 32000) < 80
    assert abs(dominant_freq(out[1000:], 16000) - 440) < 5
    assert 0.6 < np.max(np.abs(out[1000:])) < 1.05


def test_resampler_removes_content_above_8khz():
    rate = 48000
    t = np.arange(rate) / rate
    x = np.sin(2 * np.pi * 12000 * t).astype(np.float32)  # would alias to 4 kHz without filtering
    out = Resampler(rate).process(x)
    assert np.sqrt(np.mean(out[200:] ** 2)) < 0.05


def test_friendly_audio_error_names_the_fix():
    from livesubs.audio import friendly_audio_error

    msg = friendly_audio_error(RuntimeError("Error 0x80070005"))
    assert "Microphone" in msg and "0x80070005" in msg
    assert friendly_audio_error(RuntimeError("boom")) == "boom"
