"""User settings, saved as JSON in the app's data folder."""

from __future__ import annotations

import json
import logging
import os
import sys
from dataclasses import asdict, dataclass, fields

from .models import data_dir

log = logging.getLogger(__name__)


@dataclass
class Settings:
    source_lang: str = "auto"
    target_lang: str = "eng_Latn"
    audio_source: str = "loopback"     # loopback | microphone
    device_id: str = ""                # empty = system default
    asr_model: str = "auto"
    compute_device: str = "auto"       # auto | cpu | cuda
    show_original: bool = False
    show_partials: bool = True
    quick_partials: bool = True        # a tiny extra model writes the in-progress words sooner
    lock_language: bool = True
    whisper_direct_english: bool = True   # English captions: Whisper translates (faster)
    font_size: int = 26
    font_family: str = "Helvetica Neue" if sys.platform == "darwin" else "Segoe UI"
    text_color: str = "#FFFFFF"
    bg_opacity: float = 0.78
    lines: int = 2
    click_through: bool = False
    overlay_x: int = -1
    overlay_y: int = -1
    overlay_w: int = 0                    # 0 = most of the screen's width
    overlay_h: int = 150
    speak_captions: bool = False          # read the captions aloud (voice-over)
    voice_engine: str = "auto"            # auto | offline | windows (= the computer's own voices)
    speech_rate: float = 1.0
    speech_device: str = ""               # speaker for the voice; empty = default
    pair_a: str = "eng_Latn"              # conversation: person A's language
    pair_b: str = "fra_Latn"              # conversation: person B's language
    speak_from: str = "auto"              # Speak text tab
    doc_target: str = "eng_Latn"          # Documents tab
    settings_version: int = 3

    @staticmethod
    def path() -> str:
        return os.path.join(data_dir(), "settings.json")

    @classmethod
    def load(cls) -> "Settings":
        try:
            with open(cls.path(), encoding="utf-8") as f:
                raw = json.load(f)
            known = {f.name for f in fields(cls)}
            s = cls(**{k: v for k, v in raw.items() if k in known})
            if raw.get("settings_version", 1) < 2:
                # 1.0.2 made the fastest choices automatic: reset the speed options once.
                d = cls()
                s.asr_model, s.compute_device = d.asr_model, d.compute_device
                s.whisper_direct_english, s.show_partials = d.whisper_direct_english, d.show_partials
            if raw.get("settings_version", 1) < 3 and s.overlay_w == 1000:
                s.overlay_w = 0   # 1.0.5: the caption bar starts wide unless it was resized before
            s.settings_version = cls.settings_version
            return s
        except FileNotFoundError:
            return cls()
        except Exception as e:
            log.warning("Ignoring unreadable settings: %s", e)
            return cls()

    def save(self):
        try:
            with open(self.path(), "w", encoding="utf-8") as f:
                json.dump(asdict(self), f, indent=2)
        except Exception as e:
            log.warning("Could not save settings: %s", e)
