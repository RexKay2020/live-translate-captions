# Mac and Android plan

## Mac (next)

Most of the app is plain Python and already runs on macOS: speech recognition (Whisper),
translation (NLLB), the sentence splitter and the caption window. Only the "what you hear"
capture is Windows-specific.

1. System sound: macOS has no built-in loopback like Windows. Two routes:
   - macOS 13 and newer: capture app audio with ScreenCaptureKit (asks once for the
     "Screen & System Audio Recording" permission). No extra install. This is the main route.
   - Older Macs: the free BlackHole virtual sound device plus a Multi-Output Device, so you
     still hear the film while the app listens.
2. Speed: on Apple Silicon, use whisper.cpp or MLX Whisper with the Metal GPU, which is much
   faster than the CPU path. Translation stays on NLLB through CTranslate2.
3. Caption window: the same window, with a native "float above full-screen apps" setting and
   click-through through the AppKit window flags.
4. Packaging: a signed and notarised `.app` in a `.dmg` (needs an Apple Developer account,
   99 USD a year). A macOS build machine in GitHub Actions can build and test it like the
   Windows one.
5. Testing: automated tests on a macOS runner, then a check on a real Mac with VLC.

## Android (after Mac)

Android needs a native app (Kotlin); the Python desktop app can't be reused as is.

1. Sound: Android 10 and newer can capture other apps' sound with AudioPlaybackCapture
   (MediaProjection). The user approves a "start recording" prompt each session. Apps that
   opt out of capture (some streaming apps with DRM) can't be heard; VLC and most video
   players allow it. Microphone mode works everywhere as a fallback.
2. Speech: whisper.cpp (or sherpa-onnx) with the Tiny or Base model on the phone.
3. Translation: NLLB-600M is large for a phone. Options: Google ML Kit on-device translation
   (free, about 60 languages, 30 MB each), or a smaller NLLB/Opus-MT model through ONNX.
4. Captions: a floating overlay bubble over the video ("display over other apps"
   permission), with the same size, background and language settings.
5. Testing: emulator tests in CI, then a real phone with VLC for Android.
