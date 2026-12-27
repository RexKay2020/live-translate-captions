"""Where models live and how they get downloaded.

Models are downloaded once from Hugging Face into the user's data folder
(``%LOCALAPPDATA%\\LiveTranslateCaptions\\models`` on Windows). A ``models``
folder next to the program is also checked first, so the app can be used fully
offline by copying the models there.
"""

from __future__ import annotations

import logging
import os
import sys
import threading
import time
from dataclasses import dataclass
from typing import Callable

log = logging.getLogger(__name__)

APP_DIR_NAME = "LiveTranslateCaptions"


@dataclass(frozen=True)
class ModelSpec:
    key: str
    repo: str
    label: str
    approx_mb: int
    kind: str  # "asr" or "mt"


ASR_MODELS: dict[str, ModelSpec] = {
    "tiny": ModelSpec("tiny", "Systran/faster-whisper-tiny", "Tiny (fastest, lowest accuracy)", 75, "asr"),
    "base": ModelSpec("base", "Systran/faster-whisper-base", "Base (fast, good without a graphics card)", 145, "asr"),
    "small": ModelSpec("small", "Systran/faster-whisper-small", "Small (more accurate, needs a fast PC or GPU)", 485, "asr"),
    "medium": ModelSpec("medium", "Systran/faster-whisper-medium", "Medium (more accurate, slower)", 1530, "asr"),
    "large-v3-turbo": ModelSpec("large-v3-turbo", "mobiuslabsgmbh/faster-whisper-large-v3-turbo",
                                "Large v3 Turbo (best, needs a strong PC or GPU)", 1620, "asr"),
}

AUTO_ASR_LABEL = "Automatic (Base on CPU, Small with an NVIDIA GPU)"


def resolve_asr_model(name: str, device: str = "auto") -> str:
    """Turn "auto" into a concrete model: Small needs a GPU to keep up live, Base runs fine on a CPU."""
    if name != "auto":
        return name
    if device != "cpu":
        try:
            import ctranslate2

            if ctranslate2.get_cuda_device_count() > 0:
                return "small"
        except Exception:
            pass
    return "base"


MT_MODELS: dict[str, ModelSpec] = {
    "nllb-600m": ModelSpec("nllb-600m", "JustFrederik/nllb-200-distilled-600M-ct2-int8",
                           "NLLB-200 600M (200 languages, offline)", 630, "mt"),
}

MT_FILES = ["config.json", "model.bin", "sentencepiece.bpe.model", "shared_vocabulary.txt"]


def program_dir() -> str:
    if getattr(sys, "frozen", False):
        return os.path.dirname(sys.executable)
    return os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def data_dir() -> str:
    if sys.platform == "win32":
        base = os.environ.get("LOCALAPPDATA") or os.path.expanduser("~\\AppData\\Local")
    elif sys.platform == "darwin":
        base = os.path.expanduser("~/Library/Application Support")
    else:
        base = os.environ.get("XDG_DATA_HOME") or os.path.expanduser("~/.local/share")
    path = os.environ.get("LTC_DATA_DIR") or os.path.join(base, APP_DIR_NAME)
    os.makedirs(path, exist_ok=True)
    return path


def models_dirs() -> list[str]:
    dirs = []
    if os.environ.get("LTC_MODELS_DIR"):
        dirs.append(os.environ["LTC_MODELS_DIR"])
    dirs.append(os.path.join(program_dir(), "models"))
    if sys.platform == "darwin" and getattr(sys, "frozen", False):
        # Mac app: Contents/MacOS/<exe>, models in Contents/Resources/models (the full download)
        dirs.append(os.path.normpath(os.path.join(program_dir(), "..", "Resources", "models")))
    dirs.append(os.path.join(data_dir(), "models"))
    return dirs


def _folder_name(spec: ModelSpec) -> str:
    return spec.repo.replace("/", "--")


def _is_complete(path: str) -> bool:
    return os.path.isfile(os.path.join(path, "model.bin")) and os.path.isfile(os.path.join(path, "config.json"))


def find_local(spec: ModelSpec) -> str | None:
    for d in models_dirs():
        for name in (_folder_name(spec), spec.key):
            p = os.path.join(d, name)
            if _is_complete(p):
                return p
    return None


def _dir_size(path: str) -> int:
    total = 0
    for root, _, files in os.walk(path):
        for f in files:
            try:
                total += os.path.getsize(os.path.join(root, f))
            except OSError:
                pass
    return total


ProgressCb = Callable[[str], None]
FractionCb = Callable[[int, int], None]   # (bytes so far, bytes expected)

_locks: dict[str, threading.Lock] = {}
_locks_guard = threading.Lock()


def _lock_for(spec: ModelSpec) -> threading.Lock:
    with _locks_guard:
        return _locks.setdefault(spec.repo, threading.Lock())


def ensure_model(spec: ModelSpec, progress: ProgressCb | None = None,
                 fraction: FractionCb | None = None) -> str:
    """Return a local folder holding the model, downloading it if needed.

    Two callers asking for the same model at once (the first-start download and the Start
    button) share one download: the second waits for the first, then finds the files."""
    local = find_local(spec)
    if local:
        return local
    with _lock_for(spec):
        local = find_local(spec)
        if local:
            return local
        return _download(spec, progress, fraction)


QUICK_PARTIAL_MODEL = "tiny"   # writes the in-progress words quickly; the main model writes the finished line


def partial_model_for(asr_model: str) -> str | None:
    """The quick model for in-progress words, when it helps: only beside a bigger model on the CPU."""
    return QUICK_PARTIAL_MODEL if asr_model in ("base", "small") else None


def first_start_models(device: str = "auto") -> list[ModelSpec]:
    """The models the app needs with its standard settings: the automatic speech model, NLLB,
    and on a computer without an NVIDIA graphics card the quick model for in-progress words."""
    main = resolve_asr_model("auto", device)
    specs = [ASR_MODELS[main], MT_MODELS["nllb-600m"]]
    quick = partial_model_for(main) if main == "base" else None
    if quick:
        specs.append(ASR_MODELS[quick])
    return specs


def missing_models(device: str = "auto") -> list[ModelSpec]:
    return [m for m in first_start_models(device) if find_local(m) is None]


def download_models(specs: list[ModelSpec], fraction: Callable[[float, str], None] | None = None) -> None:
    """Download several models one after another, reporting overall progress 0..1 with a label."""
    total = sum(m.approx_mb for m in specs) or 1
    done_mb = 0
    for m in specs:
        name = m.label.split(" (")[0]

        def each(got: int, expected: int, m=m, name=name, before=done_mb):
            if fraction:
                part = min(got, expected) / max(expected, 1) * m.approx_mb
                fraction(min(0.99, (before + part) / total),
                         f"{name} model: {min(got, expected) / 1048576:.0f} of {m.approx_mb} MB")

        ensure_model(m, fraction=each)
        done_mb += m.approx_mb
    if fraction:
        fraction(1.0, "Done")


def _download(spec: ModelSpec, progress: ProgressCb | None, fraction: FractionCb | None) -> str:
    from huggingface_hub import snapshot_download

    target = os.path.join(data_dir(), "models", _folder_name(spec))
    os.makedirs(target, exist_ok=True)
    patterns = MT_FILES if spec.kind == "mt" else ["config.json", "model.bin", "tokenizer.json",
                                                   "vocabulary.*", "preprocessor_config.json"]
    done = threading.Event()
    expected = spec.approx_mb * 1024 * 1024

    def reporter():
        while not done.wait(0.5):
            got = _dir_size(target)   # includes the partly downloaded files under .cache
            if fraction:
                fraction(got, expected)
            if progress:
                pct = min(99, int(100 * got / max(expected, 1)))
                progress(f"Downloading {spec.label.split(' (')[0]} model… {pct}% "
                         f"(about {spec.approx_mb} MB, first time only)")

    t = threading.Thread(target=reporter, daemon=True)
    t.start()
    last_err = None
    try:
        for attempt in range(3):
            try:
                snapshot_download(spec.repo, local_dir=target, allow_patterns=patterns)
                break
            except Exception as e:  # network hiccup: retry
                last_err = e
                log.warning("Download attempt %d failed: %s", attempt + 1, e)
                time.sleep(2 * (attempt + 1))
        else:
            raise RuntimeError(f"Could not download {spec.repo}: {last_err}. "
                               "Check your internet connection and try again.")
    finally:
        done.set()
    if not _is_complete(target):
        raise RuntimeError(f"Model download incomplete: {target}")
    if progress:
        progress(f"{spec.label.split(' (')[0]} model ready")
    return target
