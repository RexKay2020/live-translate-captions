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
    assert a.file == "x.mp4" and a.target == "fr" and a.model == "small"
