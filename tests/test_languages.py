import pytest

from livesubs import languages as L


def test_every_spoken_language_maps_to_a_caption_language_or_none():
    targets = dict(L.target_choices())
    for code, (name, nllb) in L.WHISPER_LANGUAGES.items():
        if nllb:
            assert nllb in targets, (code, nllb)


def test_source_choices_start_with_auto():
    assert L.source_choices()[0][0] == L.AUTO
    assert len(L.source_choices()) == 101


def test_many_target_languages():
    assert len(L.target_choices()) >= 120


@pytest.mark.parametrize("value,expected", [("fr", "fra_Latn"), ("French", "fra_Latn"), ("fra_Latn", "fra_Latn"),
                                            ("ja", "jpn_Jpan"), ("twi", "twi_Latn"), ("Chinese (Traditional)", "zho_Hant")])
def test_resolve_target(value, expected):
    assert L.resolve_target(value) == expected


def test_resolve_bad_target():
    with pytest.raises(ValueError):
        L.resolve_target("klingon")


def test_resolve_source():
    assert L.resolve_source(None) == L.AUTO
    assert L.resolve_source("Spanish") == "es"
    assert L.resolve_source("de") == "de"


def test_round_trip_codes():
    assert L.whisper_to_nllb("es") == "spa_Latn"
    assert L.nllb_to_whisper("spa_Latn") == "es"
    assert L.whisper_to_nllb("la") is None
