"""Audio input: system ("what you hear") loopback, microphone, or a media file.

Every source delivers mono float32 chunks at 16 kHz to a callback, which is the
format Whisper and the VAD expect.
"""

from __future__ import annotations

import logging
import sys
import threading
import time
import warnings
from dataclasses import dataclass
from typing import Callable

import numpy as np

log = logging.getLogger(__name__)

SAMPLE_RATE = 16000
ChunkCallback = Callable[[np.ndarray], None]


# --------------------------------------------------------------------------- resampling
def to_mono(data: np.ndarray) -> np.ndarray:
    data = np.asarray(data, dtype=np.float32)
    if data.ndim == 2:
        data = data.mean(axis=1)
    return data


class Resampler:
    """Streaming resampler to 16 kHz.

    Integer ratios (48k, 32k, 96k...) use a short windowed-sinc low-pass filter
    followed by decimation; other rates (44.1k) use linear interpolation after
    the same low-pass. Good enough for speech recognition and cheap on CPU.
    """

    def __init__(self, in_rate: int, out_rate: int = SAMPLE_RATE):
        self.in_rate = int(in_rate)
        self.out_rate = int(out_rate)
        self.ratio = self.in_rate / self.out_rate
        self._pos = 0.0  # fractional read position (linear path)
        self._carry = np.zeros(0, dtype=np.float32)
        self._phase = 0  # integer decimation phase
        if self.in_rate != self.out_rate:
            cutoff = 0.45 * self.out_rate / self.in_rate  # normalised (cycles/sample)
            taps = 63
            n = np.arange(taps) - (taps - 1) / 2
            h = 2 * cutoff * np.sinc(2 * cutoff * n) * np.hamming(taps)
            self._fir = (h / h.sum()).astype(np.float32)
        else:
            self._fir = None
        self._hist = np.zeros(0 if self._fir is None else len(self._fir) - 1, dtype=np.float32)

    def process(self, x: np.ndarray) -> np.ndarray:
        x = to_mono(x)
        if self._fir is None:
            return x.copy()
        buf = np.concatenate([self._hist, x])
        y = np.convolve(buf, self._fir, mode="valid").astype(np.float32)
        self._hist = buf[len(buf) - (len(self._fir) - 1):]
        if abs(self.ratio - round(self.ratio)) < 1e-9:
            step = int(round(self.ratio))
            out = y[self._phase::step]
            consumed = len(y) - self._phase
            self._phase = (-consumed) % step
            return out
        # fractional ratio: linear interpolation
        buf2 = np.concatenate([self._carry, y])
        positions = np.arange(self._pos, len(buf2) - 1, self.ratio)
        out = np.interp(positions, np.arange(len(buf2)), buf2).astype(np.float32)
        next_pos = (positions[-1] + self.ratio) if len(positions) else self._pos
        keep_from = int(np.floor(next_pos))
        self._carry = buf2[keep_from:]
        self._pos = next_pos - keep_from
        return out


# --------------------------------------------------------------------------- devices
@dataclass
class DeviceInfo:
    id: str
    name: str
    kind: str  # "loopback" or "microphone"


def _sc():
    import soundcard as sc  # imported lazily: it needs an audio backend at import

    warnings.filterwarnings("ignore", category=getattr(sc, "SoundcardRuntimeWarning", Warning))
    return sc


IS_MAC = sys.platform == "darwin"
MAC_SYSTEM_ID = "mac-system-sound"


def list_devices() -> list[DeviceInfo]:
    out: list[DeviceInfo] = []
    if IS_MAC:
        # macOS has no per-speaker loopback: one entry records every app's sound (ScreenCaptureKit).
        out.append(DeviceInfo(id=MAC_SYSTEM_ID, name="All sound on this Mac (what you hear)", kind="loopback"))
    try:
        sc = _sc()
    except Exception as e:  # pragma: no cover - depends on host audio stack
        log.warning("Audio backend unavailable: %s", e)
        return out
    try:
        for spk in ([] if IS_MAC else sc.all_speakers()):
            out.append(DeviceInfo(id=str(spk.id), name=f"{spk.name} (what you hear)", kind="loopback"))
    except Exception as e:  # pragma: no cover
        log.warning("Could not list speakers: %s", e)
    try:
        for mic in sc.all_microphones(include_loopback=False):
            out.append(DeviceInfo(id=str(mic.id), name=mic.name, kind="microphone"))
    except Exception as e:  # pragma: no cover
        log.warning("Could not list microphones: %s", e)
    return out


def preload_soundcard():
    """Import soundcard early, on the main thread, before anything else touches COM.

    On Windows soundcard initialises COM when it is first imported and treats
    "already initialised" as an error, so it must be imported before we call
    CoInitializeEx ourselves on any thread.
    """
    try:
        _sc()
        return True
    except Exception as e:  # pragma: no cover - depends on host audio stack
        log.warning("Audio backend unavailable: %s", e)
        return False


def _com_init():
    """WASAPI needs COM initialised on every thread that records (Windows only)."""
    if sys.platform == "win32":
        try:
            import ctypes

            ctypes.windll.ole32.CoInitializeEx(None, 0x0)  # COINIT_MULTITHREADED
        except Exception:  # pragma: no cover
            pass


_AUDIO_ERRORS = {
    "0x80070005": "Windows is blocking the microphone. Open Settings > Privacy & security > Microphone "
                  "and turn on 'Let desktop apps access your microphone'.",
    "0x8889000a": "another app is using this sound device on its own. Close that app or pick another device.",
    "0x88890004": "the sound device was unplugged or switched off. Pick another device and press Start again.",
}

_MAC_MIC_HELP = ("macOS is blocking the microphone. Open System Settings > Privacy & Security > Microphone, "
                 "turn on Live Translate Captions, then quit the app and open it again.")


def friendly_audio_error(e: Exception) -> str:
    text = str(e)
    if IS_MAC and isinstance(e, PermissionError):
        return text
    if IS_MAC and ("microphone" in text.lower() and ("denied" in text.lower() or "permission" in text.lower())):
        return _MAC_MIC_HELP
    for code, msg in _AUDIO_ERRORS.items():
        if code in text.lower():
            return f"{msg} ({code})"
    return text


class AudioSource:
    """Base class: start(callback) / stop()."""

    name = "audio"

    def __init__(self):
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None
        self.error: str | None = None
        self.seconds_in = 0.0   # audio delivered so far (16 kHz seconds)
        self.peak = 0.0         # loudest sample seen

    def _deliver(self, callback: ChunkCallback, chunk: np.ndarray):
        if len(chunk):
            self.seconds_in += len(chunk) / 16000
            self.peak = max(self.peak, float(np.max(np.abs(chunk))))
        callback(chunk)

    def start(self, callback: ChunkCallback, on_error: Callable[[str], None] | None = None):
        self._stop.clear()
        self.error = None

        def runner():
            try:
                self._run(callback)
            except Exception as e:
                log.exception("Audio source failed")
                self.error = str(e)
                if on_error:
                    on_error(f"Audio capture stopped: {friendly_audio_error(e)}")

        self._thread = threading.Thread(target=runner, name=f"audio-{self.name}", daemon=True)
        self._thread.start()

    def stop(self):
        self._stop.set()
        if self._thread and self._thread is not threading.current_thread():
            self._thread.join(timeout=1.5)

    @property
    def running(self) -> bool:
        return bool(self._thread and self._thread.is_alive())

    def _run(self, callback: ChunkCallback):  # pragma: no cover - abstract
        raise NotImplementedError


def _native_id(device_id):
    """CoreAudio names devices by number; the lists we show carry it as text."""
    if IS_MAC and isinstance(device_id, str) and device_id.isdigit():
        return int(device_id)
    return device_id


class SoundcardSource(AudioSource):
    """Loopback ("what you hear") or microphone capture through the soundcard library.

    On Windows this uses WASAPI loopback, so it captures whatever any app
    (VLC, a browser, Netflix...) sends to the speakers or headphones.
    """

    def __init__(self, kind: str = "loopback", device_id: str | None = None,
                 capture_rate: int = 48000, block_seconds: float = 0.1):
        super().__init__()
        self.kind = kind
        self.device_id = device_id
        self.capture_rate = capture_rate
        self.block = int(capture_rate * block_seconds)
        self.name = kind
        self.excludes_self = False

    def _open(self):
        sc = _sc()
        dev_id = _native_id(self.device_id)
        if self.kind == "loopback":
            if dev_id:
                spk = sc.get_speaker(dev_id)
            else:
                spk = sc.default_speaker()
            return sc.get_microphone(id=str(spk.id), include_loopback=True)
        if dev_id:
            return sc.get_microphone(dev_id, include_loopback=False)
        return sc.default_microphone()

    def _run(self, callback: ChunkCallback):
        if IS_MAC and self.kind == "loopback":
            self._run_mac(callback)
            return
        _sc()          # import first (see preload_soundcard), then join COM on this thread
        _com_init()
        dev = self._open()
        log.info("Recording from %s (%s)", getattr(dev, "name", dev), self.kind)
        rs = Resampler(self.capture_rate)
        next_log = 10.0
        # CoreAudio takes at most 512 frames per hardware buffer; we still read self.block at a time
        hw_block = min(self.block, 512) if IS_MAC else self.block
        with dev.recorder(samplerate=self.capture_rate, channels=2 if self.kind == "loopback" else 1,
                          blocksize=hw_block) as rec:
            while not self._stop.is_set():
                data = rec.record(numframes=self.block)
                if data is None or len(data) == 0:
                    continue
                self._deliver(callback, rs.process(data))
                if self.seconds_in >= next_log:
                    log.info("Captured %.0f s of audio so far, loudest %.3f", self.seconds_in, self.peak)
                    next_log += 10.0


    def _run_mac(self, callback: ChunkCallback):
        """Every app's sound on a Mac, our own left out (ScreenCaptureKit, macOS 13+)."""
        from . import maccapture

        if not maccapture.supported():
            raise OSError("Hearing the Mac's own sound needs macOS 13 (Ventura) or newer. On older Macs, "
                          "install the free BlackHole sound driver, send your sound to it, and pick "
                          "\"BlackHole 2ch\" under Microphone.")
        self.excludes_self = True
        maccapture.run_capture(self._stop, lambda c: self._deliver(callback, c), Resampler)


class OthersLoopbackSource(SoundcardSource):
    """System audio from every app except this one (so a voice-over isn't heard back).

    Falls back to ordinary loopback on Windows versions without process
    loopback; ``excludes_self`` then says False and the caller must mute the
    capture while the app is speaking.
    """

    def __init__(self, device_id: str | None = None):
        super().__init__(kind="loopback", device_id=device_id)
        self.name = "loopback-others"
        self.excludes_self = False

    def _run(self, callback: ChunkCallback):
        if IS_MAC:
            super()._run(callback)   # the Mac capture always leaves our own sound out
            return
        from . import procloop

        if procloop.supported() and not self.device_id:
            _com_init()
            try:
                self.excludes_self = True
                procloop.run_capture(self._stop, lambda c: self._deliver(callback, c), Resampler)
                return
            except Exception as e:
                self.excludes_self = False
                log.warning("Process loopback unavailable (%s); using normal loopback", e)
        super()._run(callback)


def decode_file(path: str) -> np.ndarray:
    """Decode any media file (mp3, mp4, mkv, wav...) to 16 kHz mono float32."""
    import av

    out = []
    with av.open(path, mode="r") as container:
        stream = next((s for s in container.streams if s.type == "audio"), None)
        if stream is None:
            raise ValueError(f"No audio track in {path}")
        resampler = av.AudioResampler(format="s16", layout="mono", rate=SAMPLE_RATE)
        for frame in container.decode(stream):
            for f in resampler.resample(frame):
                out.append(f.to_ndarray().reshape(-1))
        for f in resampler.resample(None):
            out.append(f.to_ndarray().reshape(-1))
    if not out:
        return np.zeros(0, np.float32)
    return (np.concatenate(out).astype(np.float32) / 32768.0)


class FileSource(AudioSource):
    """Plays a media file into the pipeline (used for demos and automated tests).

    ``speed`` = 1.0 feeds audio in real time; 0 feeds it as fast as possible.
    """

    def __init__(self, path: str, speed: float = 1.0, chunk_seconds: float = 0.1,
                 tail_silence: float = 1.5):
        super().__init__()
        self.path = path
        self.speed = speed
        self.chunk = int(SAMPLE_RATE * chunk_seconds)
        self.tail = tail_silence
        self.name = "file"
        self.finished = threading.Event()

    def _run(self, callback: ChunkCallback):
        audio = decode_file(self.path)
        audio = np.concatenate([audio, np.zeros(int(self.tail * SAMPLE_RATE), np.float32)])
        t0 = time.perf_counter()
        for i in range(0, len(audio), self.chunk):
            if self._stop.is_set():
                break
            callback(audio[i:i + self.chunk])
            if self.speed > 0:
                target = t0 + (i + self.chunk) / SAMPLE_RATE / self.speed
                delay = target - time.perf_counter()
                if delay > 0:
                    time.sleep(delay)
        self.finished.set()


def make_source(kind: str, device_id: str | None = None, path: str | None = None,
                speed: float = 1.0) -> AudioSource:
    if kind == "loopback-others":
        return OthersLoopbackSource(device_id=device_id)
    if kind == "file":
        if not path:
            raise ValueError("file source needs a path")
        return FileSource(path, speed=speed)
    return SoundcardSource(kind=kind, device_id=device_id)
