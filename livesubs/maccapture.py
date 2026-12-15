"""macOS system sound: record what every app plays, except this one.

Uses Apple's ScreenCaptureKit (macOS 13 Ventura and newer) through PyObjC. It
needs no extra install, only the "Screen & System Audio Recording" permission,
which macOS asks for the first time. Our own process is left out, so the film
voice-over is not heard back (the same as Windows process loopback).

Only sound is used: the video part of the stream is set to a tiny 2x2 picture
at one frame a second, and those frames are thrown away.
"""

from __future__ import annotations

import ctypes
import logging
import platform
import sys
import threading
import time

import numpy as np

log = logging.getLogger(__name__)

RATE = 48000
CHANNELS = 2

PERMISSION_HELP = ("macOS needs your permission to hear the sound on this Mac. Open System Settings > "
                   "Privacy & Security > Screen & System Audio Recording, turn on Live Translate Captions, "
                   "then quit the app and open it again.")


def macos_version() -> tuple[int, ...]:
    try:
        return tuple(int(x) for x in platform.mac_ver()[0].split(".") if x.isdigit())
    except Exception:
        return ()


def supported() -> bool:
    if sys.platform != "darwin" or macos_version() < (13,):
        return False
    try:
        import ScreenCaptureKit  # noqa: F401

        return True
    except Exception as e:  # pragma: no cover - depends on the Mac
        log.info("ScreenCaptureKit unavailable: %s", e)
        return False


def has_permission() -> bool | None:
    """True/False when macOS can tell us, None when it can't."""
    try:
        import Quartz

        return bool(Quartz.CGPreflightScreenCaptureAccess())
    except Exception:
        return None


def request_permission() -> bool | None:
    """Show macOS's own permission prompt (only shown once per app)."""
    try:
        import Quartz

        return bool(Quartz.CGRequestScreenCaptureAccess())
    except Exception:
        return None


def _wait(fn, what: str, timeout: float = 10.0):
    """Call an Objective-C method that takes a completion handler; return the handler's args."""
    done = threading.Event()
    box: list = []

    def handler(*args):
        box.extend(args)
        done.set()

    fn(handler)
    if not done.wait(timeout):
        raise OSError(f"{what} timed out")
    return box


class _ASBD(ctypes.Structure):
    _fields_ = [("mSampleRate", ctypes.c_double), ("mFormatID", ctypes.c_uint32),
                ("mFormatFlags", ctypes.c_uint32), ("mBytesPerPacket", ctypes.c_uint32),
                ("mFramesPerPacket", ctypes.c_uint32), ("mBytesPerFrame", ctypes.c_uint32),
                ("mChannelsPerFrame", ctypes.c_uint32), ("mBitsPerChannel", ctypes.c_uint32),
                ("mReserved", ctypes.c_uint32)]


class CoreMediaC:
    """The few CoreMedia calls we need, straight from Apple's framework via ctypes.

    PyObjC's own CoreMedia module needs Swift libraries that a packaged app can't
    always find (Intel Macs), and these plain C functions are all we use.
    """

    PATH = "/System/Library/Frameworks/CoreMedia.framework/CoreMedia"

    def __init__(self):
        lib = ctypes.CDLL(self.PATH)
        vp = ctypes.c_void_p

        def fn(name, res, *args):
            f = getattr(lib, name)
            f.restype = res
            f.argtypes = list(args)
            return f

        self._num = fn("CMSampleBufferGetNumSamples", ctypes.c_long, vp)
        self._data = fn("CMSampleBufferGetDataBuffer", vp, vp)
        self._len = fn("CMBlockBufferGetDataLength", ctypes.c_size_t, vp)
        self._copy = fn("CMBlockBufferCopyDataBytes", ctypes.c_int32, vp, ctypes.c_size_t, ctypes.c_size_t, vp)
        self._fmt = fn("CMSampleBufferGetFormatDescription", vp, vp)
        self._asbd = fn("CMAudioFormatDescriptionGetStreamBasicDescription", ctypes.POINTER(_ASBD), vp)

    @staticmethod
    def ptr(obj) -> int:
        """The raw CMSampleBufferRef behind PyObjC's proxy."""
        if isinstance(obj, int):
            return obj
        # without PyObjC's CoreMedia types (Intel Macs) the buffer arrives as a bare objc.ObjCPointer
        raw = getattr(obj, "pointerAsInteger", None)
        if raw is not None:
            return int(raw)
        try:
            return int(obj.__c_void_p__().value)
        except Exception:
            pass
        try:
            import objc

            return int(objc.pyobjc_id(obj))
        except Exception as e:
            raise TypeError(f"unexpected sound buffer type {type(obj).__name__}") from e

    def num_samples(self, p) -> int:
        return int(self._num(p))

    def data_buffer(self, p):
        return self._data(p)

    def copy_bytes(self, bb) -> bytes:
        n = int(self._len(bb))
        buf = ctypes.create_string_buffer(n)
        status = self._copy(bb, 0, n, buf)
        if status != 0:
            raise OSError(f"CoreMedia could not copy the sound (error {status})")
        return buf.raw

    def layout(self, p) -> tuple[bool, int]:
        """(non_interleaved, channels), defaulting to ScreenCaptureKit's float planar stereo."""
        fd = self._fmt(p)
        if fd:
            a = self._asbd(fd)
            if a:
                return bool(a.contents.mFormatFlags & 0x20), int(a.contents.mChannelsPerFrame) or CHANNELS
        return True, CHANNELS


_CM: CoreMediaC | None = None


def _coremedia() -> CoreMediaC:
    global _CM
    if _CM is None:
        _CM = CoreMediaC()
    return _CM


def sample_buffer_to_mono(sbuf, cm=None) -> np.ndarray:
    """Float32 mono samples from a CMSampleBuffer of ScreenCaptureKit audio."""
    cm = cm or _coremedia()
    p = cm.ptr(sbuf)
    n = cm.num_samples(p)
    bb = cm.data_buffer(p)
    if not n or not bb:
        return np.zeros(0, np.float32)
    a = np.frombuffer(cm.copy_bytes(bb), dtype=np.float32)
    planar, ch = cm.layout(p)
    ch = max(1, min(ch, len(a) // n if n else 1))
    a = a[: n * ch]
    if ch == 1:
        return a.copy()
    if planar:
        return a.reshape(ch, n).mean(axis=0)
    return a.reshape(n, ch).mean(axis=1)


def _classes():
    """Objective-C helper classes, made once (PyObjC can't redefine a class)."""
    global _OUT, _DELEGATE
    if _OUT is not None:
        return _OUT, _DELEGATE
    import objc
    import ScreenCaptureKit as SCK
    from Foundation import NSObject

    import warnings

    # without PyObjC's CoreMedia types each buffer comes as a bare pointer, with a warning each time
    if hasattr(objc, "ObjCPointerWarning"):
        warnings.filterwarnings("ignore", category=objc.ObjCPointerWarning)

    def proto(name):
        try:
            return [objc.protocolNamed(name)]
        except Exception:
            return []

    audio_type = int(getattr(SCK, "SCStreamOutputTypeAudio", 1))

    class LTCAudioOutput(NSObject, protocols=proto("SCStreamOutput")):
        def initWithSink_(self, sink):
            self = objc.super(LTCAudioOutput, self).init()
            if self is None:
                return None
            self.sink = sink
            self.on_error = None
            self.failures = 0
            return self

        def stream_didOutputSampleBuffer_ofType_(self, stream, sbuf, kind):
            if int(kind) != audio_type:
                return
            try:
                self.sink(sample_buffer_to_mono(sbuf))
                self.failures = 0
            except Exception as e:  # never let an exception reach Objective-C
                self.failures += 1
                if self.failures <= 3:
                    log.warning("Dropped a sound buffer: %s", e)
                if self.failures == 25 and self.on_error is not None:
                    self.on_error(f"the app could not read the sound macOS sent ({e})")

    class LTCStreamDelegate(NSObject, protocols=proto("SCStreamDelegate")):
        def initWithOnStop_(self, on_stop):
            self = objc.super(LTCStreamDelegate, self).init()
            if self is None:
                return None
            self.on_stop = on_stop
            return self

        def stream_didStopWithError_(self, stream, error):
            self.on_stop(str(error.localizedDescription()) if error is not None else "stopped")

    _OUT, _DELEGATE = LTCAudioOutput, LTCStreamDelegate
    return _OUT, _DELEGATE


_OUT = None
_DELEGATE = None


def _describe(err) -> str:
    try:
        return f"{err.localizedDescription()} (code {err.code()})"
    except Exception:
        return str(err)


class SystemAudioCapture:
    """Context manager: 48 kHz audio of every app except this one, pushed to ``sink`` as mono float32."""

    def __init__(self, sink, exclude_self: bool = True):
        self.sink = sink
        self.exclude_self = exclude_self
        self.stream = None
        self.error: str | None = None

    def __enter__(self):
        import ScreenCaptureKit as SCK

        if has_permission() is False:
            request_permission()
        try:
            content, err = _wait(SCK.SCShareableContent.getShareableContentWithCompletionHandler_,
                                 "Looking for the Mac's screen")
        except OSError:
            raise
        if err is not None or content is None:
            raise PermissionError(f"{PERMISSION_HELP} ({_describe(err)})")
        displays = list(content.displays() or [])
        if not displays:
            raise OSError("macOS reported no screen to record the sound from.")
        flt = SCK.SCContentFilter.alloc().initWithDisplay_excludingWindows_(displays[0], [])
        cfg = SCK.SCStreamConfiguration.alloc().init()
        cfg.setCapturesAudio_(True)
        cfg.setExcludesCurrentProcessAudio_(bool(self.exclude_self))
        cfg.setSampleRate_(RATE)
        cfg.setChannelCount_(CHANNELS)
        cfg.setWidth_(2)
        cfg.setHeight_(2)
        try:
            import CoreMedia as CM

            cfg.setMinimumFrameInterval_(CM.CMTimeMake(1, 1))
        except Exception:
            pass
        cfg.setQueueDepth_(3)
        out_cls, del_cls = _classes()
        self._out = out_cls.alloc().initWithSink_(self.sink)
        self._out.on_error = self._stopped
        self._del = del_cls.alloc().initWithOnStop_(self._stopped)
        self.stream = SCK.SCStream.alloc().initWithFilter_configuration_delegate_(flt, cfg, self._del)
        res = self.stream.addStreamOutput_type_sampleHandlerQueue_error_(
            self._out, int(getattr(SCK, "SCStreamOutputTypeAudio", 1)), None, None)
        ok = res[0] if isinstance(res, tuple) else res
        if not ok:
            raise OSError(f"Could not add the sound output ({_describe(res[1]) if isinstance(res, tuple) else ''})")
        (err,) = _wait(self.stream.startCaptureWithCompletionHandler_, "Starting the sound capture")
        if err is not None:
            msg = _describe(err)
            if "declined" in msg.lower() or "permission" in msg.lower() or "-3801" in msg:
                raise PermissionError(f"{PERMISSION_HELP} ({msg})")
            raise OSError(f"Could not start recording the Mac's sound: {msg}")
        log.info("Recording the Mac's sound with ScreenCaptureKit (own sound left out: %s)", self.exclude_self)
        return self

    def _stopped(self, why: str):
        self.error = why
        log.warning("Sound capture stopped by macOS: %s", why)

    def __exit__(self, *exc):
        if self.stream is not None:
            try:
                _wait(self.stream.stopCaptureWithCompletionHandler_, "Stopping the sound capture", 5)
            except Exception:
                pass
            self.stream = None
        return False


def run_capture(stop: threading.Event, deliver, resampler_cls, exclude_self: bool = True):
    """Feed 16 kHz mono chunks to ``deliver`` until ``stop`` is set. Raises if capture can't start.

    macOS sends nothing while the Mac is silent, so silence is filled in to keep the
    timeline moving (otherwise the last caption would wait for the next sound).
    """
    import queue

    q: queue.Queue = queue.Queue()
    rs = resampler_cls(RATE)
    with SystemAudioCapture(q.put, exclude_self=exclude_self) as cap:
        last = time.monotonic()
        while not stop.is_set():
            if cap.error:
                raise OSError(f"macOS stopped the sound recording: {cap.error}")
            try:
                block = q.get(timeout=0.1)
            except queue.Empty:
                block = None
            now = time.monotonic()
            if block is not None and len(block):
                deliver(rs.process(block))
                last = now
            elif now - last >= 0.3:
                deliver(np.zeros(int(16000 * (now - last)), np.float32))
                last = now
