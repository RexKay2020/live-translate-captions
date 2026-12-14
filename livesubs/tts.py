"""Text to speech: reads translated text aloud, offline.

Two kinds of voice:

* **Offline voices** from Meta's MMS-TTS project (CC-BY-NC 4.0), run with
  onnxruntime. They cover about 80 of the caption languages, Twi, Ewe and
  Hausa included. Each voice is downloaded once (about 110 MB) the first time
  it is used, from the ONNX conversion at
  huggingface.co/willwade/mms-tts-multilingual-models-onnx.
* **System voices**: on Windows the SAPI voices that come with Windows or its
  language packs, on a Mac the voices of macOS's own ``say``. They need no
  download and fill in languages MMS doesn't have (Italian, Japanese,
  Chinese...) when the computer has such a voice installed.
"""

from __future__ import annotations

import logging
import os
import queue
import re
import sys
import threading
import time
import unicodedata
from dataclasses import dataclass
from typing import Callable

import numpy as np

from .models import _dir_size, data_dir, models_dirs

log = logging.getLogger(__name__)

VOICE_REPO = "willwade/mms-tts-multilingual-models-onnx"
VOICE_MB = 110
VOICE_LICENCE = "CC-BY-NC 4.0 (Meta MMS-TTS)"

# NLLB language prefix -> MMS-TTS folder in VOICE_REPO (checked against the repo listing).
_SAME = """aka asm bak ben bod bul cat ceb cym deu ell eng eus ewe fao fij fin fra guj hat hau heb hin hne
hun ilo ind isl jav kan kaz khm kik kin kir lao lug mai mal mar mya nld nya ory pan pap pol por ron rus
smo sna som spa sun swe swh tam tat tel tgk tgl tha tur ukr vie yor""".split()
MMS_VOICES: dict[str, str] = {c: c for c in _SAME}
MMS_VOICES.update({
    "twi": "aka", "arb": "ara", "pes": "fas", "als": "sqi", "fuv": "ful", "gaz": "orm", "khk": "mon",
    "lvs": "lav", "plt": "mlg", "zsm": "zlm", "azj": "azj-script_latin", "kmr": "kmr-script_latin",
    "tuk": "tuk-script_latin", "uig": "uig-script_arabic", "urd": "urd-script_arabic",
})

# Windows language ids (primary part of the LCID) -> NLLB prefix, for picking a Windows voice.
_LCID = {0x09: "eng", 0x0C: "fra", 0x0A: "spa", 0x07: "deu", 0x10: "ita", 0x11: "jpn", 0x04: "zho",
         0x12: "kor", 0x16: "por", 0x19: "rus", 0x13: "nld", 0x15: "pol", 0x1D: "swe", 0x06: "dan",
         0x14: "nob", 0x0B: "fin", 0x05: "ces", 0x0E: "hun", 0x1F: "tur", 0x01: "arb", 0x0D: "heb",
         0x39: "hin", 0x1E: "tha", 0x2A: "vie", 0x21: "ind", 0x22: "ukr", 0x08: "ell", 0x18: "ron",
         0x1A: "hrv", 0x1B: "slk", 0x24: "slv", 0x02: "bul", 0x03: "cat", 0x3E: "zsm", 0x26: "lvs",
         0x27: "lit", 0x25: "est", 0x2D: "eus", 0x56: "glg", 0x41: "swh", 0x20: "urd", 0x29: "pes"}


def prefix(nllb: str) -> str:
    return (nllb or "").split("_")[0]


@dataclass
class Speech:
    audio: np.ndarray  # float32 mono
    rate: int
    voice: str


class VoiceError(RuntimeError):
    pass


# --------------------------------------------------------------------------- MMS (offline)
def mms_folder(nllb: str) -> str | None:
    return MMS_VOICES.get(prefix(nllb))


def find_voice(code: str) -> str | None:
    for d in models_dirs():
        p = os.path.join(d, "mms-tts", code)
        if os.path.isfile(os.path.join(p, "model.onnx")) and os.path.isfile(os.path.join(p, "tokens.txt")):
            return p
    return None


def ensure_voice(code: str, progress: Callable[[str], None] | None = None) -> str:
    local = find_voice(code)
    if local:
        return local
    from huggingface_hub import snapshot_download

    root = os.path.join(data_dir(), "models", "mms-tts")
    os.makedirs(root, exist_ok=True)
    done = threading.Event()

    def reporter():
        while not done.wait(0.5):
            if progress:
                got = _dir_size(os.path.join(root, code)) + _dir_size(os.path.join(root, ".cache"))
                pct = min(99, int(100 * got / (VOICE_MB * 1024 * 1024)))
                progress(f"Downloading the voice… {pct}% (about {VOICE_MB} MB, first time only)")

    threading.Thread(target=reporter, daemon=True).start()
    last = None
    try:
        for attempt in range(3):
            try:
                snapshot_download(VOICE_REPO, local_dir=root,
                                  allow_patterns=[f"{code}/model.onnx", f"{code}/tokens.txt"])
                break
            except Exception as e:
                last = e
                log.warning("Voice download attempt %d failed: %s", attempt + 1, e)
                time.sleep(2 * (attempt + 1))
        else:
            raise VoiceError(f"Could not download the voice: {last}. Check your internet connection.")
    finally:
        done.set()
    path = find_voice(code)
    if not path:
        raise VoiceError("The voice download was incomplete. Please try again.")
    return path


_uroman = None
_uroman_lock = threading.Lock()


def romanize(text: str, lcode: str) -> str:
    global _uroman
    with _uroman_lock:
        if _uroman is None:
            import uroman

            _uroman = uroman.Uroman()
    return _uroman.romanize_string(text, lcode=lcode)


class MMSVoice:
    """One MMS-TTS (VITS) voice in ONNX form, run with onnxruntime."""

    def __init__(self, folder: str, code: str, threads: int = 0):
        import onnxruntime as ort

        so = ort.SessionOptions()
        so.intra_op_num_threads = threads or max(1, min(4, os.cpu_count() or 2))
        self.sess = ort.InferenceSession(os.path.join(folder, "model.onnx"), so,
                                         providers=["CPUExecutionProvider"])
        meta = self.sess.get_modelmeta().custom_metadata_map or {}
        self.rate = int(meta.get("sample_rate", 16000))
        self.add_blank = str(meta.get("add_blank", "1")) != "0"
        self.code = code
        self.tokens: dict[str, int] = {}
        with open(os.path.join(folder, "tokens.txt"), encoding="utf-8") as f:
            for line in f:
                line = line.rstrip("\n")
                if not line:
                    continue
                sym, _, idx = line.rpartition(" ")
                if sym == "" and line.startswith(" "):
                    sym = " "
                if idx.isdigit():
                    self.tokens.setdefault(sym, int(idx))
        self.inputs = {i.name: i for i in self.sess.get_inputs()}
        self.label = f"Offline voice ({code})"
        log.info("Voice %s: inputs %s, %d symbols, %d Hz, metadata %s", code,
                 [(i.name, i.type, i.shape) for i in self.sess.get_inputs()], len(self.tokens), self.rate,
                 {k: v for k, v in meta.items() if len(str(v)) < 80})

    def _ids(self, text: str) -> list[int]:
        text = unicodedata.normalize("NFC", text).strip()
        letters = [c for c in text if c.isalpha()]
        known = sum(1 for c in letters if c in self.tokens or c.lower() in self.tokens)
        if letters and known / len(letters) < 0.5:  # voice was trained on romanised text
            text = romanize(text, self.code.split("-")[0])
        ids = []
        for c in text.lower():
            if c in self.tokens:
                ids.append(self.tokens[c])
            elif c.isspace() and " " in self.tokens and (not ids or ids[-1] != self.tokens[" "]):
                ids.append(self.tokens[" "])
        if self.add_blank:
            out = [0]
            for i in ids:
                out += [i, 0]
            ids = out
        return ids

    def synth(self, text: str, speed: float = 1.0) -> np.ndarray:
        ids = self._ids(text)
        if len(ids) < 3:
            return np.zeros(0, np.float32)
        feeds = {}
        for name, inp in self.inputs.items():
            n = name.lower()
            if n in ("x", "input", "input_ids", "text"):
                feeds[name] = np.array([ids], dtype=np.int64)
            elif "length" in n and "scale" not in n:
                feeds[name] = np.array([len(ids)], dtype=np.int64)
            elif n == "attention_mask":
                feeds[name] = np.ones((1, len(ids)), dtype=np.int64)
            elif n == "noise_scale":
                feeds[name] = np.array([0.667], dtype=np.float32)
            elif n in ("noise_scale_w", "noise_scale_dur", "noise_w"):
                feeds[name] = np.array([0.8], dtype=np.float32)
            elif n in ("length_scale",):
                feeds[name] = np.array([1.0 / max(0.5, speed)], dtype=np.float32)
            elif n in ("sid", "speaker_id"):
                feeds[name] = np.array([0], dtype=np.int64)
            elif n == "scales":
                feeds[name] = np.array([0.667, 1.0 / max(0.5, speed), 0.8], dtype=np.float32)
        out = self.sess.run(None, feeds)[0]
        return np.asarray(out, dtype=np.float32).reshape(-1)


# --------------------------------------------------------------------------- Windows voices
def _comtypes_client():
    """Import comtypes so that it joins the multithreaded COM setup the audio code uses
    (comtypes would otherwise start a single-threaded one on import, and the two clash)."""
    if not hasattr(sys, "coinit_flags"):
        sys.coinit_flags = 0  # COINIT_MULTITHREADED
    from .audio import _com_init

    _com_init()
    import comtypes.client

    return comtypes.client


class WindowsVoices:
    """Voices installed in Windows (SAPI 5), driven through COM with comtypes."""

    @staticmethod
    def available() -> bool:
        return sys.platform == "win32"

    @staticmethod
    def list() -> list[tuple[str, str, str]]:
        """[(voice id, description, nllb prefix)]"""
        if sys.platform != "win32":
            return []
        try:
            cc = _comtypes_client()
            v = cc.CreateObject("SAPI.SpVoice", dynamic=True)
            toks = v.GetVoices()
            out = []
            for i in range(toks.Count):
                t = toks.Item(i)
                try:
                    lcid = int(str(t.GetAttribute("Language")).split(";")[0], 16)
                except Exception:
                    lcid = 0
                out.append((t.Id, t.GetDescription(), _LCID.get(lcid & 0x3FF, "")))
            return out
        except Exception as e:  # pragma: no cover - Windows only
            log.info("No Windows voices: %s", e)
            return []

    @staticmethod
    def synth(voice_id: str, text: str, speed: float = 1.0) -> tuple[np.ndarray, int]:
        cc = _comtypes_client()
        v = cc.CreateObject("SAPI.SpVoice", dynamic=True)
        toks = v.GetVoices()
        for i in range(toks.Count):
            if toks.Item(i).Id == voice_id:
                v.Voice = toks.Item(i)
                break
        stream = cc.CreateObject("SAPI.SpMemoryStream", dynamic=True)
        fmt = cc.CreateObject("SAPI.SpAudioFormat", dynamic=True)
        fmt.Type = 22  # SAFT22kHz16BitMono
        stream.Format = fmt
        v.AudioOutputStream = stream
        v.Rate = int(max(-10, min(10, round((speed - 1.0) * 10))))
        v.Speak(text, 0)
        data = bytes(bytearray(stream.GetData()))
        return np.frombuffer(data, dtype="<i2").astype(np.float32) / 32768.0, 22050


# --------------------------------------------------------------------------- Mac voices
_SAY_LINE = None


def _say_locale_to_prefix(locale: str) -> str:
    from . import languages as L

    lang = locale.replace("-", "_").split("_")[0].lower()
    lang = {"nb": "no", "iw": "he", "in": "id", "zh": "zh"}.get(lang, lang)
    return prefix(L.whisper_to_nllb(lang) or "")


class MacVoices:
    """Voices built into macOS, used through the ``say`` command (no download, no extra install)."""

    @staticmethod
    def available() -> bool:
        return sys.platform == "darwin"

    @staticmethod
    def parse(listing: str) -> list[tuple[str, str, str]]:
        """Parse ``say -v '?'`` output into [(voice name, description, nllb prefix)]."""
        global _SAY_LINE
        if _SAY_LINE is None:
            _SAY_LINE = re.compile(r"^(?P<name>.+?)\s+(?P<loc>[a-z]{2,3}[_-][A-Za-z0-9]{2,4})\s+#")
        out = []
        for line in listing.splitlines():
            m = _SAY_LINE.match(line.strip())
            if not m:
                continue
            name, loc = m.group("name").strip(), m.group("loc")
            p = _say_locale_to_prefix(loc)
            if p:
                out.append((name, f"{name} (Mac voice, {loc})", p))
        return out

    @staticmethod
    def list() -> list[tuple[str, str, str]]:
        if sys.platform != "darwin":
            return []
        import subprocess

        try:
            r = subprocess.run(["/usr/bin/say", "-v", "?"], capture_output=True, text=True, timeout=20)
            voices = MacVoices.parse(r.stdout)
        except Exception as e:  # pragma: no cover - Mac only
            log.info("No Mac voices: %s", e)
            return []
        # The novelty voices (Bells, Bubbles, Zarvox...) are English and sort last.
        novelty = {"Albert", "Bad News", "Bahh", "Bells", "Boing", "Bubbles", "Cellos", "Good News", "Jester",
                   "Organ", "Superstar", "Trinoids", "Whisper", "Wobble", "Zarvox", "Junior", "Ralph", "Kathy",
                   "Fred"}
        return sorted(voices, key=lambda v: (v[0].split(" (")[0] in novelty,))

    @staticmethod
    def synth(voice: str, text: str, speed: float = 1.0) -> tuple[np.ndarray, int]:
        import subprocess
        import tempfile
        import wave

        rate = 22050
        words_per_min = int(max(90, min(400, 185 * speed)))
        with tempfile.TemporaryDirectory() as d:
            src, dst = os.path.join(d, "in.txt"), os.path.join(d, "out.wav")
            with open(src, "w", encoding="utf-8") as f:
                f.write(text)
            r = subprocess.run(["/usr/bin/say", "-v", voice, "-r", str(words_per_min), "-f", src, "-o", dst,
                                "--file-format=WAVE", f"--data-format=LEI16@{rate}"],
                               capture_output=True, text=True, timeout=300)
            if r.returncode != 0 or not os.path.exists(dst):
                raise VoiceError(f"The Mac voice {voice} could not speak: {r.stderr.strip()[:200]}")
            with wave.open(dst, "rb") as w:
                rate = w.getframerate()
                data = np.frombuffer(w.readframes(w.getnframes()), dtype="<i2").astype(np.float32) / 32768.0
        return data, rate


class SystemVoices:
    """The computer's own voices: SAPI on Windows, ``say`` on a Mac."""

    @staticmethod
    def kind() -> str:
        return "Mac voice" if sys.platform == "darwin" else "Windows voice"

    @staticmethod
    def list() -> list[tuple[str, str, str]]:
        return MacVoices.list() if sys.platform == "darwin" else WindowsVoices.list()

    @staticmethod
    def synth(voice_id: str, text: str, speed: float = 1.0) -> tuple[np.ndarray, int]:
        if sys.platform == "darwin":
            return MacVoices.synth(voice_id, text, speed)
        return WindowsVoices.synth(voice_id, text, speed)


# --------------------------------------------------------------------------- engine
_SENT = re.compile(r"(?<=[.!?。！？;:])\s+")


class TTS:
    """Picks a voice for a language and turns text into audio."""

    def __init__(self, on_status: Callable[[str], None] | None = None):
        self.on_status = on_status or (lambda m: None)
        self._mms: dict[str, MMSVoice] = {}
        self._lock = threading.Lock()
        self._win: list[tuple[str, str, str]] | None = None

    def windows_voices(self) -> list[tuple[str, str, str]]:
        if self._win is None:
            self._win = SystemVoices.list()
        return self._win

    def choose(self, nllb: str, engine: str = "auto") -> tuple[str, str] | None:
        """Return ("mms", code) or ("windows", voice id) for the language, or None.

        "windows" stands for the computer's own voices (Windows or Mac); "system" and
        "mac" are accepted as other names for it."""
        if engine in ("system", "mac"):
            engine = "windows"
        p = prefix(nllb)
        code = mms_folder(nllb)
        win = next((v for v in self.windows_voices() if v[2] == p), None) if engine != "offline" else None
        if engine == "windows":
            return ("windows", win[0]) if win else None
        if code:
            return ("mms", code)
        return ("windows", win[0]) if win else None

    def has_voice(self, nllb: str, engine: str = "auto") -> bool:
        return self.choose(nllb, engine) is not None

    def voice_name(self, nllb: str, engine: str = "auto") -> str:
        c = self.choose(nllb, engine)
        if c is None:
            return "no voice for this language"
        if c[0] == "mms":
            return "offline voice" + ("" if find_voice(c[1]) else f" (downloads about {VOICE_MB} MB once)")
        return next((d for i, d, _ in self.windows_voices() if i == c[1]), SystemVoices.kind())

    def prepare(self, nllb: str, engine: str = "auto"):
        c = self.choose(nllb, engine)
        if c and c[0] == "mms":
            self._get_mms(c[1])

    def _get_mms(self, code: str) -> MMSVoice:
        with self._lock:
            if code not in self._mms:
                path = ensure_voice(code, self.on_status)
                self.on_status("Loading the voice…")
                self._mms[code] = MMSVoice(path, code)
            return self._mms[code]

    def synth(self, text: str, nllb: str, engine: str = "auto", speed: float = 1.0) -> Speech:
        text = (text or "").strip()
        c = self.choose(nllb, engine)
        if c is None:
            from . import languages as L

            where = "Mac" if sys.platform == "darwin" else "PC"
            raise VoiceError(f"There is no voice for {L.language_name(nllb)} on this {where} yet.")
        if not text:
            return Speech(np.zeros(0, np.float32), 16000, c[1])
        if c[0] == "windows":
            audio, rate = SystemVoices.synth(c[1], text, speed)
            return Speech(audio, rate, c[1])
        voice = self._get_mms(c[1])
        parts = []
        gap = np.zeros(int(0.18 * voice.rate), np.float32)
        for s in [s for s in _SENT.split(text) if s.strip()] or [text]:
            # Very long sentences are split at commas so the model doesn't rush or slur.
            chunks = [s] if len(s) < 280 else [c_ for c_ in re.split(r"(?<=[,،、，])\s+", s) if c_.strip()]
            for ch in chunks:
                a = voice.synth(ch, speed)
                if len(a):
                    parts += [a, gap]
        audio = np.concatenate(parts) if parts else np.zeros(0, np.float32)
        peak = float(np.max(np.abs(audio))) if len(audio) else 0.0
        if peak > 0:
            audio = audio * (0.9 / peak)
        return Speech(audio.astype(np.float32), voice.rate, c[1])


def resample(audio: np.ndarray, rate: int, new_rate: int) -> np.ndarray:
    if rate == new_rate or not len(audio):
        return audio.astype(np.float32)
    n = int(round(len(audio) * new_rate / rate))
    return np.interp(np.linspace(0, len(audio) - 1, n), np.arange(len(audio)), audio).astype(np.float32)


def write_wav(path: str, audio: np.ndarray, rate: int):
    import wave

    pcm = (np.clip(audio, -1, 1) * 32767).astype("<i2")
    with wave.open(path, "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(rate)
        w.writeframes(pcm.tobytes())


class Player:
    """Plays speech one piece at a time on a speaker, in a background thread.

    ``speaking`` is set while audio is playing (and for a short tail after), so
    a microphone or loopback capture can ignore our own voice.
    """

    def __init__(self, device_id: str | None = None, tail: float = 0.4):
        self.device_id = device_id
        self.tail = tail
        self.q: queue.Queue = queue.Queue()
        self.speaking = threading.Event()
        self.quiet_until = 0.0
        self._thread: threading.Thread | None = None
        self._stop = threading.Event()
        self.played: list[tuple[float, float]] = []  # (start, end) wall times, for tests

    def start(self):
        if self._thread and self._thread.is_alive():
            return
        self._stop.clear()
        self._thread = threading.Thread(target=self._run, name="speech-player", daemon=True)
        self._thread.start()

    def say(self, speech: Speech, max_queue: int = 3):
        # Voice-over must not fall behind the film: drop the oldest lines if it does.
        while self.q.qsize() >= max_queue:
            try:
                self.q.get_nowait()
            except queue.Empty:
                break
        self.q.put(speech)

    def busy(self) -> bool:
        return self.speaking.is_set() or time.monotonic() < self.quiet_until or not self.q.empty()

    def wait_idle(self, timeout: float = 60):
        end = time.monotonic() + timeout
        while self.busy() and time.monotonic() < end:
            time.sleep(0.05)

    def stop(self):
        self._stop.set()
        self.q.put(None)

    def _run(self):
        from .audio import _com_init, _sc

        sc = _sc()
        _com_init()
        while not self._stop.is_set():
            sp = self.q.get()
            if sp is None:
                break
            if not len(sp.audio):
                continue
            self.speaking.set()
            t0 = time.time()
            try:
                spk = sc.get_speaker(self.device_id) if self.device_id else sc.default_speaker()
                mono = resample(sp.audio, sp.rate, 48000) * 0.9
                spk.play(np.column_stack([mono, mono]), samplerate=48000, channels=2)
            except Exception as e:
                log.warning("Could not play speech: %s", e)
            finally:
                self.played.append((t0, time.time()))
                self.quiet_until = time.monotonic() + self.tail
                self.speaking.clear()
