"""Mac pieces that can be checked on any computer (the real Mac checks run in CI on macOS)."""

import sys
import types

import numpy as np

from livesubs import audio, tts

SAY_LISTING = """\
Albert              en_US    # Hello! My name is Albert.
Alice               it_IT    # Ciao! Mi chiamo Alice.
Amélie              fr_CA    # Bonjour! Je m’appelle Amélie.
Eddy (English (UK)) en_GB    # Hello! My name is Eddy.
Kyoko               ja_JP    # こんにちは! 私の名前はKyokoです。
Nora                nb_NO    # Hei! Jeg heter Nora.
Tingting            zh_CN    # 你好！我叫婷婷。
Samantha            en_US    # Hello! My name is Samantha.
Carmit              he_IL    # שלום! שמי כרמית.
"""


def test_parse_say_voices():
    v = tts.MacVoices.parse(SAY_LISTING)
    by_name = {n: p for n, _, p in v}
    assert by_name["Alice"] == "ita"
    assert by_name["Amélie"] == "fra"
    assert by_name["Eddy (English (UK))"] == "eng"
    assert by_name["Kyoko"] == "jpn"
    assert by_name["Tingting"] == "zho"
    assert by_name["Carmit"] == "heb"
    assert by_name["Nora"] in ("nob", "nno")
    assert all("Mac voice" in d for _, d, _ in v)


def test_system_voice_names_accepted(monkeypatch):
    t = tts.TTS()
    t._win = [("Alice", "Alice (Mac voice, it_IT)", "ita")]
    assert t.choose("ita_Latn", "system") == ("windows", "Alice")
    assert t.choose("ita_Latn", "mac") == ("windows", "Alice")
    assert t.choose("ita_Latn", "auto") == ("windows", "Alice")   # MMS has no Italian voice
    assert t.choose("fra_Latn", "system") is None


def test_mac_lists_one_system_sound_entry(monkeypatch):
    monkeypatch.setattr(audio, "IS_MAC", True)
    fake = types.SimpleNamespace(all_speakers=lambda: [types.SimpleNamespace(id="spk", name="Speakers")],
                                 all_microphones=lambda include_loopback=False: [
                                     types.SimpleNamespace(id="bh", name="BlackHole 2ch")],
                                 SoundcardRuntimeWarning=Warning)
    monkeypatch.setitem(sys.modules, "soundcard", fake)
    devs = audio.list_devices()
    loop = [d for d in devs if d.kind == "loopback"]
    assert [d.id for d in loop] == [audio.MAC_SYSTEM_ID]
    assert any(d.name == "BlackHole 2ch" and d.kind == "microphone" for d in devs)


class _FakeCM:
    def __init__(self, planar: bool, channels: int, data: np.ndarray, n: int):
        self.planar, self.channels, self.data, self.n = planar, channels, data, n

    def ptr(self, obj):
        return 1

    def num_samples(self, p):
        return self.n

    def data_buffer(self, p):
        return 2

    def copy_bytes(self, bb):
        return self.data.tobytes()

    def layout(self, p):
        return self.planar, self.channels


def test_sample_buffer_planar_and_interleaved():
    from livesubs import maccapture

    left, right = np.full(4, 0.5, np.float32), np.full(4, -0.1, np.float32)
    cm = _FakeCM(True, 2, np.concatenate([left, right]), 4)
    assert np.allclose(maccapture.sample_buffer_to_mono("sb", cm), 0.2)
    inter = np.column_stack([left, right]).reshape(-1)
    assert np.allclose(maccapture.sample_buffer_to_mono("sb", _FakeCM(False, 2, inter, 4)), 0.2)


def test_coremedia_pointer_from_bare_objc_pointer():
    import types as _t

    from livesubs import maccapture

    assert maccapture.CoreMediaC.ptr(_t.SimpleNamespace(pointerAsInteger=1234)) == 1234
    assert maccapture.CoreMediaC.ptr(99) == 99


def test_coremedia_struct_size():
    import ctypes

    from livesubs import maccapture

    assert ctypes.sizeof(maccapture._ASBD) == 40   # AudioStreamBasicDescription


def test_capture_not_supported_off_mac():
    from livesubs import maccapture

    if sys.platform != "darwin":
        assert maccapture.supported() is False
