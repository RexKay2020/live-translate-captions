"""How many CPU threads the speech and translation models should use.

faster-whisper and CTranslate2 use 4 threads unless told otherwise, so a laptop with 8 or 12
cores left most of them idle. Using the real (physical) cores makes each caption come sooner.
Hyper-threads add little for this kind of maths, and the efficiency cores of Apple and newer
Intel chips are slower, so we count only the fast physical cores where the system tells us.
"""

from __future__ import annotations

import os
import subprocess
import sys
from functools import lru_cache

MAX_THREADS = 8   # beyond this the speech model barely gets faster and the PC gets busy


def _mac_performance_cores() -> int | None:
    for key in ("hw.perflevel0.physicalcpu", "hw.physicalcpu"):
        try:
            out = subprocess.run(["sysctl", "-n", key], capture_output=True, text=True, timeout=2).stdout
            n = int(out.strip())
            if n > 0:
                return n
        except Exception:
            pass
    return None


def _windows_physical_cores() -> int | None:
    try:
        import ctypes
        from ctypes import wintypes

        k32 = ctypes.windll.kernel32
        size = wintypes.DWORD(0)
        RelationProcessorCore = 0
        k32.GetLogicalProcessorInformationEx(RelationProcessorCore, None, ctypes.byref(size))
        buf = (ctypes.c_byte * size.value)()
        if not k32.GetLogicalProcessorInformationEx(RelationProcessorCore, buf, ctypes.byref(size)):
            return None
        count, off = 0, 0
        raw = bytes(buf)
        while off < size.value:
            rel = int.from_bytes(raw[off:off + 4], "little")
            length = int.from_bytes(raw[off + 4:off + 8], "little")
            if rel == RelationProcessorCore:
                count += 1
            off += max(length, 1)
        return count or None
    except Exception:
        return None


@lru_cache(maxsize=1)
def physical_cores() -> int:
    n = None
    if sys.platform == "darwin":
        n = _mac_performance_cores()
    elif sys.platform == "win32":
        n = _windows_physical_cores()
    else:
        try:
            ids = set()
            with open("/proc/cpuinfo") as f:
                phys = core = None
                for line in f:
                    if line.startswith("physical id"):
                        phys = line.split(":")[1].strip()
                    elif line.startswith("core id"):
                        core = line.split(":")[1].strip()
                        ids.add((phys, core))
            n = len(ids) or None
        except Exception:
            n = None
    logical = os.cpu_count() or 2
    return max(1, min(n or logical, logical))


def model_threads() -> int:
    """Threads for the speech and translation models (they take turns, so each can use them all)."""
    env = os.environ.get("LTC_THREADS")
    if env and env.isdigit() and int(env) > 0:
        return int(env)
    return max(2, min(MAX_THREADS, max(4, physical_cores()) if (os.cpu_count() or 2) >= 4 else 2))
