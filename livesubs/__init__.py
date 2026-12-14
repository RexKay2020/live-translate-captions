"""Live Translate Captions: live, translated captions for any audio on your computer."""

import os as _os
import sys as _sys

__version__ = "1.0.2"

# The windowed .exe has no console, so sys.stdout / sys.stderr are None. Libraries that print
# progress bars (the model downloader) then crash with "'NoneType' object has no attribute
# 'write'". Give them a harmless place to write, and switch the download bars off.
for _name in ("stdout", "stderr"):
    if getattr(_sys, _name) is None:
        setattr(_sys, _name, open(_os.devnull, "w", encoding="utf-8"))
_os.environ.setdefault("HF_HUB_DISABLE_PROGRESS_BARS", "1")
_os.environ.setdefault("TQDM_DISABLE", "1")
