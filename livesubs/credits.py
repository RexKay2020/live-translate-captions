"""Credits and licences shown on the About tab (the same text ships as LICENSES.txt)."""

from __future__ import annotations

import os
import sys


def licenses_text() -> str:
    here = os.path.dirname(os.path.abspath(__file__))
    for p in (os.path.join(here, "LICENSES.txt"),
              os.path.join(getattr(sys, "_MEIPASS", here), "livesubs", "LICENSES.txt"),
              os.path.join(os.path.dirname(sys.executable), "LICENSES.txt"),
              os.path.join(os.path.dirname(sys.executable), "..", "Resources", "LICENSES.txt")):
        try:
            with open(p, encoding="utf-8") as f:
                return f.read()
        except OSError:
            continue
    return "See LICENSES.txt in the app folder."
