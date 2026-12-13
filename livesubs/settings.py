"""User settings, saved as JSON in the app's data folder."""

from __future__ import annotations

import json
import logging
import os
from dataclasses import asdict, dataclass, fields

from .models import data_dir

log = logging.getLogger(__name__)


@dataclass
class Settings:
    source_lang: str = "auto"
    target_lang: str = "eng_Latn"
    audio_source: str = "loopback"     # loopback | microphone
    device_id: str = ""                # empty = system default
    asr_model: str = "small"
    compute_device: str = "auto"       # auto | cpu | cuda
    show_original: bool = False
    show_partials: bool = True
    lock_language: bool = True
    whisper_direct_english: bool = False
    font_size: int = 26
    font_family: str = "Segoe UI"
    text_color: str = "#FFFFFF"
    bg_opacity: float = 0.78
    lines: int = 2
    click_through: bool = False
    overlay_x: int = -1
    overlay_y: int = -1
    overlay_w: int = 1000
    overlay_h: int = 150

    @staticmethod
    def path() -> str:
        return os.path.join(data_dir(), "settings.json")

    @classmethod
    def load(cls) -> "Settings":
        try:
            with open(cls.path(), encoding="utf-8") as f:
                raw = json.load(f)
            known = {f.name for f in fields(cls)}
            return cls(**{k: v for k, v in raw.items() if k in known})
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
