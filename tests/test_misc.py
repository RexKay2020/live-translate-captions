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
