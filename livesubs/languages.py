"""Language tables.

Whisper detects/transcribes ~100 languages (ISO 639-1 style codes).
NLLB-200 translates between 200 languages (FLORES-200 codes such as ``fra_Latn``).
This module maps between the two so any detected spoken language can be
translated into any target language.
"""

from __future__ import annotations

# whisper code -> (English name, NLLB code or None when NLLB has no equivalent)
WHISPER_LANGUAGES: dict[str, tuple[str, str | None]] = {
    "af": ("Afrikaans", "afr_Latn"),
    "am": ("Amharic", "amh_Ethi"),
    "ar": ("Arabic", "arb_Arab"),
    "as": ("Assamese", "asm_Beng"),
    "az": ("Azerbaijani", "azj_Latn"),
    "ba": ("Bashkir", "bak_Cyrl"),
    "be": ("Belarusian", "bel_Cyrl"),
    "bg": ("Bulgarian", "bul_Cyrl"),
    "bn": ("Bengali", "ben_Beng"),
    "bo": ("Tibetan", "bod_Tibt"),
    "br": ("Breton", None),
    "bs": ("Bosnian", "bos_Latn"),
    "ca": ("Catalan", "cat_Latn"),
    "cs": ("Czech", "ces_Latn"),
    "cy": ("Welsh", "cym_Latn"),
    "da": ("Danish", "dan_Latn"),
    "de": ("German", "deu_Latn"),
    "el": ("Greek", "ell_Grek"),
    "en": ("English", "eng_Latn"),
    "es": ("Spanish", "spa_Latn"),
    "et": ("Estonian", "est_Latn"),
    "eu": ("Basque", "eus_Latn"),
    "fa": ("Persian", "pes_Arab"),
    "fi": ("Finnish", "fin_Latn"),
    "fo": ("Faroese", "fao_Latn"),
    "fr": ("French", "fra_Latn"),
    "gl": ("Galician", "glg_Latn"),
    "gu": ("Gujarati", "guj_Gujr"),
    "ha": ("Hausa", "hau_Latn"),
    "haw": ("Hawaiian", None),
    "he": ("Hebrew", "heb_Hebr"),
    "hi": ("Hindi", "hin_Deva"),
    "hr": ("Croatian", "hrv_Latn"),
    "ht": ("Haitian Creole", "hat_Latn"),
    "hu": ("Hungarian", "hun_Latn"),
    "hy": ("Armenian", "hye_Armn"),
    "id": ("Indonesian", "ind_Latn"),
    "is": ("Icelandic", "isl_Latn"),
    "it": ("Italian", "ita_Latn"),
    "ja": ("Japanese", "jpn_Jpan"),
    "jw": ("Javanese", "jav_Latn"),
    "ka": ("Georgian", "kat_Geor"),
    "kk": ("Kazakh", "kaz_Cyrl"),
    "km": ("Khmer", "khm_Khmr"),
    "kn": ("Kannada", "kan_Knda"),
    "ko": ("Korean", "kor_Hang"),
    "la": ("Latin", None),
    "lb": ("Luxembourgish", "ltz_Latn"),
    "ln": ("Lingala", "lin_Latn"),
    "lo": ("Lao", "lao_Laoo"),
    "lt": ("Lithuanian", "lit_Latn"),
    "lv": ("Latvian", "lvs_Latn"),
    "mg": ("Malagasy", "plt_Latn"),
    "mi": ("Maori", "mri_Latn"),
    "mk": ("Macedonian", "mkd_Cyrl"),
    "ml": ("Malayalam", "mal_Mlym"),
    "mn": ("Mongolian", "khk_Cyrl"),
    "mr": ("Marathi", "mar_Deva"),
    "ms": ("Malay", "zsm_Latn"),
    "mt": ("Maltese", "mlt_Latn"),
    "my": ("Burmese", "mya_Mymr"),
    "ne": ("Nepali", "npi_Deva"),
    "nl": ("Dutch", "nld_Latn"),
    "nn": ("Norwegian Nynorsk", "nno_Latn"),
    "no": ("Norwegian", "nob_Latn"),
    "oc": ("Occitan", "oci_Latn"),
    "pa": ("Punjabi", "pan_Guru"),
    "pl": ("Polish", "pol_Latn"),
    "ps": ("Pashto", "pbt_Arab"),
    "pt": ("Portuguese", "por_Latn"),
    "ro": ("Romanian", "ron_Latn"),
    "ru": ("Russian", "rus_Cyrl"),
    "sa": ("Sanskrit", "san_Deva"),
    "sd": ("Sindhi", "snd_Arab"),
    "si": ("Sinhala", "sin_Sinh"),
    "sk": ("Slovak", "slk_Latn"),
    "sl": ("Slovenian", "slv_Latn"),
    "sn": ("Shona", "sna_Latn"),
    "so": ("Somali", "som_Latn"),
    "sq": ("Albanian", "als_Latn"),
    "sr": ("Serbian", "srp_Cyrl"),
    "su": ("Sundanese", "sun_Latn"),
    "sv": ("Swedish", "swe_Latn"),
    "sw": ("Swahili", "swh_Latn"),
    "ta": ("Tamil", "tam_Taml"),
    "te": ("Telugu", "tel_Telu"),
    "tg": ("Tajik", "tgk_Cyrl"),
    "th": ("Thai", "tha_Thai"),
    "tk": ("Turkmen", "tuk_Latn"),
    "tl": ("Tagalog", "tgl_Latn"),
    "tr": ("Turkish", "tur_Latn"),
    "tt": ("Tatar", "tat_Cyrl"),
    "uk": ("Ukrainian", "ukr_Cyrl"),
    "ur": ("Urdu", "urd_Arab"),
    "uz": ("Uzbek", "uzn_Latn"),
    "vi": ("Vietnamese", "vie_Latn"),
    "yi": ("Yiddish", "ydd_Hebr"),
    "yo": ("Yoruba", "yor_Latn"),
    "zh": ("Chinese", "zho_Hans"),
    "yue": ("Cantonese", "yue_Hant"),
}

# Extra NLLB target languages that Whisper cannot hear but can be translated into.
EXTRA_NLLB_TARGETS: dict[str, str] = {
    "zho_Hant": "Chinese (Traditional)",
    "twi_Latn": "Twi",
    "ewe_Latn": "Ewe",
    "ibo_Latn": "Igbo",
    "zul_Latn": "Zulu",
    "xho_Latn": "Xhosa",
    "kin_Latn": "Kinyarwanda",
    "lug_Latn": "Luganda",
    "wol_Latn": "Wolof",
    "fuv_Latn": "Fulfulde (Nigerian)",
    "gaz_Latn": "Oromo",
    "tir_Ethi": "Tigrinya",
    "nya_Latn": "Chichewa",
    "sot_Latn": "Sesotho",
    "tsn_Latn": "Setswana",
    "aka_Latn": "Akan",
    "kik_Latn": "Kikuyu",
    "luo_Latn": "Luo",
    "pap_Latn": "Papiamento",
    "epo_Latn": "Esperanto",
    "gle_Latn": "Irish",
    "gla_Latn": "Scottish Gaelic",
    "kir_Cyrl": "Kyrgyz",
    "ckb_Arab": "Kurdish (Sorani)",
    "kmr_Latn": "Kurdish (Kurmanji)",
    "uig_Arab": "Uyghur",
    "ory_Orya": "Odia",
    "ceb_Latn": "Cebuano",
    "ilo_Latn": "Ilocano",
    "smo_Latn": "Samoan",
    "fij_Latn": "Fijian",
    "hne_Deva": "Chhattisgarhi",
    "mai_Deva": "Maithili",
}

AUTO = "auto"


def source_choices() -> list[tuple[str, str]]:
    """(code, label) for the spoken-language picker. First entry is auto-detect."""
    items = sorted(((c, n) for c, (n, _) in WHISPER_LANGUAGES.items()), key=lambda x: x[1])
    return [(AUTO, "Auto-detect")] + items


def target_choices() -> list[tuple[str, str]]:
    """(nllb_code, label) for the caption-language picker."""
    seen: dict[str, str] = {}
    for _, (name, nllb) in WHISPER_LANGUAGES.items():
        if nllb and nllb not in seen:
            seen[nllb] = name
    for code, name in EXTRA_NLLB_TARGETS.items():
        seen.setdefault(code, name)
    seen["zho_Hans"] = "Chinese (Simplified)"
    return sorted(seen.items(), key=lambda x: x[1])


def whisper_to_nllb(code: str | None) -> str | None:
    if not code:
        return None
    entry = WHISPER_LANGUAGES.get(code)
    return entry[1] if entry else None


def nllb_to_whisper(nllb: str) -> str | None:
    """Best whisper code for an NLLB code (used to skip translating same->same)."""
    if nllb == "zho_Hant":
        return "zh"
    for c, (_, n) in WHISPER_LANGUAGES.items():
        if n == nllb:
            return c
    return None


def language_name(code: str | None) -> str:
    if not code:
        return "?"
    if code in WHISPER_LANGUAGES:
        return WHISPER_LANGUAGES[code][0]
    for c, n in target_choices():
        if c == code:
            return n
    return code


def resolve_target(value: str) -> str:
    """Accept an NLLB code, a whisper code (``fr``) or an English name (``French``)."""
    if value in dict(target_choices()):
        return value
    if value in WHISPER_LANGUAGES and WHISPER_LANGUAGES[value][1]:
        return WHISPER_LANGUAGES[value][1]  # type: ignore[return-value]
    low = value.strip().lower()
    for c, n in target_choices():
        if n.lower() == low:
            return c
    raise ValueError(f"Unknown target language: {value!r}")


def resolve_source(value: str | None) -> str:
    if not value or value.lower() in ("auto", "auto-detect"):
        return AUTO
    if value in WHISPER_LANGUAGES:
        return value
    low = value.strip().lower()
    for c, (n, _) in WHISPER_LANGUAGES.items():
        if n.lower() == low:
            return c
    raise ValueError(f"Unknown spoken language: {value!r}")


# Spoken languages the small Whisper models translate straight into English well. For the rest
# (Japanese, Chinese, Arabic, Hindi, ...) the app transcribes them and uses NLLB instead; tests showed
# Base's own translation of Japanese is often left in Japanese.
DIRECT_ENGLISH_OK = {"en", "es", "fr", "de", "it", "pt", "nl", "ca", "gl", "ro", "sv", "da", "no", "nn", "pl",
                     "cs", "sk", "ru", "uk"}
