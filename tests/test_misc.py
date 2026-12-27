from livesubs.settings import Settings
from livesubs.subtitles import fmt_ts, to_srt


def test_srt_format():
    assert fmt_ts(3723.456) == "01:02:03,456"
    srt = to_srt([(0, 1.5, "Hola"), (2, 3, "Adiós")])
    assert srt.startswith("1\n00:00:00,000 --> 00:00:01,500\nHola\n")
    assert "2\n00:00:02,000 --> 00:00:03,000\nAdiós" in srt


def test_settings_round_trip():
    s = Settings.load()
    s.target_lang = "jpn_Jpan"
    s.font_size = 40
    s.save()
    s2 = Settings.load()
    assert s2.target_lang == "jpn_Jpan" and s2.font_size == 40


def test_cli_parser():
    from livesubs.cli import build_parser

    a = build_parser().parse_args(["--file", "x.mp4", "--target", "fr"])
    assert a.file == "x.mp4" and a.target == "fr" and a.model == "auto"


def test_old_settings_get_the_new_fast_defaults():
    import json

    with open(Settings.path(), "w", encoding="utf-8") as f:
        json.dump({"target_lang": "fra_Latn", "asr_model": "small", "whisper_direct_english": False}, f)
    s = Settings.load()
    assert s.target_lang == "fra_Latn"  # the person's own choices stay
    assert s.asr_model == "auto" and s.whisper_direct_english is True
    s.asr_model = "small"
    s.save()
    assert Settings.load().asr_model == "small"  # a choice made in 1.0.2 sticks
    a = __import__("livesubs.cli", fromlist=["x"]).build_parser().parse_args(["--no-whisper-english"])
    assert a.whisper_english is False


def test_caption_bar_starts_wide_unless_resized():
    import json

    with open(Settings.path(), "w", encoding="utf-8") as f:
        json.dump({"overlay_w": 1000, "settings_version": 2}, f)
    assert Settings.load().overlay_w == 0          # old default width: now most of the screen
    with open(Settings.path(), "w", encoding="utf-8") as f:
        json.dump({"overlay_w": 1400, "settings_version": 2}, f)
    assert Settings.load().overlay_w == 1400       # a width the person chose stays


def test_model_threads_uses_real_cores(monkeypatch):
    from livesubs import hw

    monkeypatch.setenv("LTC_THREADS", "6")
    assert hw.model_threads() == 6
    monkeypatch.delenv("LTC_THREADS")
    n = hw.model_threads()
    assert 2 <= n <= hw.MAX_THREADS
