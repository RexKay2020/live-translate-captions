"""Windows process loopback: record what every app plays *except this one*.

Used for the film voice-over, so the app doesn't hear (and re-translate) its
own voice. Needs Windows 10 version 2004 or newer. Written with plain ctypes
against the documented WASAPI interfaces (ActivateAudioInterfaceAsync with
AUDIOCLIENT_ACTIVATION_TYPE_PROCESS_LOOPBACK).
"""

from __future__ import annotations

import ctypes as C
import logging
import os
import sys
import threading
import time
import uuid

import numpy as np

log = logging.getLogger(__name__)

HRESULT = C.c_long
S_OK = 0
E_NOINTERFACE = -2147467262  # 0x80004002


class GUID(C.Structure):
    _fields_ = [("Data1", C.c_ulong), ("Data2", C.c_ushort), ("Data3", C.c_ushort), ("Data4", C.c_ubyte * 8)]


def _guid(s: str) -> GUID:
    return GUID.from_buffer_copy(uuid.UUID(s).bytes_le)


IID_IUnknown = _guid("00000000-0000-0000-C000-000000000046")
IID_IAgileObject = _guid("94ea2b94-e9cc-49e0-c0ff-ee64ca8f5b90")
IID_Handler = _guid("41D949AB-9862-444A-80F6-C261334DA5EB")
IID_IAudioClient = _guid("1CB9AD4C-DBFA-4c32-B178-C2F568A703B2")
IID_IAudioCaptureClient = _guid("C8ADBD64-E71E-48a0-A4DE-185C395CD317")


class WAVEFORMATEX(C.Structure):
    _pack_ = 1
    _fields_ = [("wFormatTag", C.c_ushort), ("nChannels", C.c_ushort), ("nSamplesPerSec", C.c_ulong),
                ("nAvgBytesPerSec", C.c_ulong), ("nBlockAlign", C.c_ushort), ("wBitsPerSample", C.c_ushort),
                ("cbSize", C.c_ushort)]


class ACTIVATION_PARAMS(C.Structure):
    _fields_ = [("ActivationType", C.c_int), ("TargetProcessId", C.c_ulong), ("ProcessLoopbackMode", C.c_int)]


class PROPVARIANT_BLOB(C.Structure):
    _fields_ = [("vt", C.c_ushort), ("r1", C.c_ushort), ("r2", C.c_ushort), ("r3", C.c_ushort),
                ("cbSize", C.c_ulong), ("pad", C.c_ulong), ("pBlobData", C.c_void_p)]


def _vcall(ptr, index: int, restype, argtypes: list, *args):
    vtbl = C.cast(ptr, C.POINTER(C.POINTER(C.c_void_p)))[0]
    fn = C.WINFUNCTYPE(restype, C.c_void_p, *argtypes)(vtbl[index])
    return fn(ptr, *args)


def _check(hr: int, what: str):
    if hr < 0:
        raise OSError(f"{what} failed (0x{hr & 0xFFFFFFFF:08x})")


# ---------------------------------------------------------------- completion handler (a tiny COM object)
_QI = C.WINFUNCTYPE(HRESULT, C.c_void_p, C.POINTER(GUID), C.POINTER(C.c_void_p))
_REF = C.WINFUNCTYPE(C.c_ulong, C.c_void_p)
_DONE = C.WINFUNCTYPE(HRESULT, C.c_void_p, C.c_void_p)


class _VTBL(C.Structure):
    _fields_ = [("qi", _QI), ("addref", _REF), ("release", _REF), ("completed", _DONE)]


class _OBJ(C.Structure):
    _fields_ = [("lpVtbl", C.POINTER(_VTBL))]


class _Handler:
    def __init__(self):
        self.done = threading.Event()
        self.op = None

        def qi(this, riid, ppv):
            r = bytes(riid.contents)
            if r in (bytes(IID_IUnknown), bytes(IID_IAgileObject), bytes(IID_Handler)):
                ppv[0] = this
                return S_OK
            ppv[0] = None
            return E_NOINTERFACE

        def addref(this):
            return 1

        def completed(this, op):
            self.op = op
            self.done.set()
            return S_OK

        self._fns = (_QI(qi), _REF(addref), _REF(addref), _DONE(completed))  # keep alive
        self.vtbl = _VTBL(*self._fns)
        self.obj = _OBJ(C.pointer(self.vtbl))

    @property
    def ptr(self):
        return C.addressof(self.obj)


def supported() -> bool:
    if sys.platform != "win32":
        return False
    try:
        return sys.getwindowsversion().build >= 19041
    except Exception:
        return False


class ProcessLoopbackCapture:
    """Context manager yielding 48 kHz stereo int16 blocks of all audio except this process's."""

    RATE, CH = 48000, 2

    def __init__(self, exclude_pid: int | None = None):
        self.pid = exclude_pid or os.getpid()
        self.client = None
        self.capture = None
        self.event = None

    def __enter__(self):
        mmdev = C.WinDLL("Mmdevapi")
        k32 = C.WinDLL("kernel32")
        params = ACTIVATION_PARAMS(1, self.pid, 1)  # PROCESS_LOOPBACK, EXCLUDE_TARGET_PROCESS_TREE
        pv = PROPVARIANT_BLOB(vt=65, cbSize=C.sizeof(params), pBlobData=C.cast(C.pointer(params), C.c_void_p))
        handler = _Handler()
        op = C.c_void_p()
        fn = mmdev.ActivateAudioInterfaceAsync
        fn.restype = HRESULT
        fn.argtypes = [C.c_wchar_p, C.POINTER(GUID), C.POINTER(PROPVARIANT_BLOB), C.c_void_p, C.POINTER(C.c_void_p)]
        _check(fn("VAD\\Process_Loopback", C.byref(IID_IAudioClient), C.byref(pv), handler.ptr, C.byref(op)),
               "ActivateAudioInterfaceAsync")
        if not handler.done.wait(5):
            raise OSError("Process loopback activation timed out")
        act_hr, unk = HRESULT(), C.c_void_p()
        _check(_vcall(op, 3, HRESULT, [C.POINTER(HRESULT), C.POINTER(C.c_void_p)], C.byref(act_hr), C.byref(unk)),
               "GetActivateResult")
        _check(act_hr.value, "Process loopback activation")
        self.client = unk
        self._keep = (handler, params, pv, op)
        fmt = WAVEFORMATEX(1, self.CH, self.RATE, self.RATE * self.CH * 2, self.CH * 2, 16, 0)
        flags = 0x00020000 | 0x00040000 | 0x80000000 | 0x08000000  # LOOPBACK|EVENTCALLBACK|AUTOCONVERT|SRC
        _check(_vcall(self.client, 3, HRESULT, [C.c_int, C.c_ulong, C.c_longlong, C.c_longlong,
                                                C.POINTER(WAVEFORMATEX), C.c_void_p],
                      0, flags, 2_000_000, 0, C.byref(fmt), None), "IAudioClient.Initialize")
        k32.CreateEventW.restype = C.c_void_p
        self.event = k32.CreateEventW(None, False, False, None)
        _check(_vcall(self.client, 13, HRESULT, [C.c_void_p], self.event), "SetEventHandle")
        cap = C.c_void_p()
        _check(_vcall(self.client, 14, HRESULT, [C.POINTER(GUID), C.POINTER(C.c_void_p)],
                      C.byref(IID_IAudioCaptureClient), C.byref(cap)), "GetService")
        self.capture = cap
        _check(_vcall(self.client, 10, HRESULT, []), "Start")
        self._k32 = k32
        return self

    def read(self, timeout_ms: int = 100) -> np.ndarray:
        """All audio that arrived since the last call (may be empty)."""
        self._k32.WaitForSingleObject(C.c_void_p(self.event), timeout_ms)
        blocks = []
        while True:
            n = C.c_uint32()
            _check(_vcall(self.capture, 5, HRESULT, [C.POINTER(C.c_uint32)], C.byref(n)), "GetNextPacketSize")
            if n.value == 0:
                break
            data, frames, flags = C.c_void_p(), C.c_uint32(), C.c_ulong()
            _check(_vcall(self.capture, 3, HRESULT, [C.POINTER(C.c_void_p), C.POINTER(C.c_uint32),
                                                     C.POINTER(C.c_ulong), C.c_void_p, C.c_void_p],
                          C.byref(data), C.byref(frames), C.byref(flags), None, None), "GetBuffer")
            count = frames.value * self.CH
            if flags.value & 0x2 or not data.value:  # AUDCLNT_BUFFERFLAGS_SILENT
                blocks.append(np.zeros(count, np.int16))
            else:
                blocks.append(np.ctypeslib.as_array(C.cast(data, C.POINTER(C.c_int16)), (count,)).copy())
            _vcall(self.capture, 4, HRESULT, [C.c_uint32], frames.value)
        if not blocks:
            return np.zeros((0, self.CH), np.float32)
        return (np.concatenate(blocks).astype(np.float32) / 32768.0).reshape(-1, self.CH)

    def __exit__(self, *exc):
        try:
            if self.client:
                _vcall(self.client, 11, HRESULT, [])
                _vcall(self.client, 2, C.c_ulong, [])
            if self.capture:
                _vcall(self.capture, 2, C.c_ulong, [])
            if self.event:
                self._k32.CloseHandle(C.c_void_p(self.event))
        except Exception:  # pragma: no cover
            pass
        return False


def run_capture(stop: threading.Event, deliver, resampler_cls):
    """Feed 16 kHz mono chunks to ``deliver`` until ``stop`` is set. Raises if unavailable.

    When nothing is playing Windows sends no packets, so silence is filled in to
    keep the timeline moving (the caption of the last line would hang otherwise).
    """
    rs = resampler_cls(ProcessLoopbackCapture.RATE)
    with ProcessLoopbackCapture() as cap:
        log.info("Recording all apps except this one (process loopback)")
        last = time.monotonic()
        while not stop.is_set():
            block = cap.read(100)
            now = time.monotonic()
            if len(block):
                deliver(rs.process(block))
                last = now
            elif now - last >= 0.3:
                deliver(np.zeros(int(16000 * (now - last)), np.float32))
                last = now
