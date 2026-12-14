# Live Translate Captions

Live, translated captions for anything your computer is playing: a film in VLC, a YouTube video, a video call.
It listens to the computer's sound, works out what is being said, translates it into the language you pick,
and shows it in a caption bar that floats over your video, much like Windows Live Captions.

- Hears about 100 spoken languages and detects the language by itself.
- Translates into about 130 languages (any language to any language, not only English).
- Runs on your own computer with free models. After the first download it works without internet.
- Can also turn a video file into a translated `.srt` subtitle file that VLC can load.

## Install on Windows

1. Run `LiveTranslateCaptions-Setup-1.0.1.exe`. No admin rights are needed.
   Windows may show "Windows protected your PC" because the app isn't signed: click **More info**, then **Run anyway**.
2. Open **Live Translate Captions** from the Start menu or the desktop.

There is also a portable zip: unzip it anywhere and run `LiveTranslateCaptions.exe`.

## Use it

1. **Listen to:** keep *System audio (what you hear)* to caption what's playing. Pick *Microphone* to caption people in the room.
2. **Spoken language:** leave on *Auto-detect*, or pick the film's language for slightly better accuracy.
3. **Captions in:** the language you want to read.
4. Press **Start live captions**, then play your video.

The installer already contains the default speech model (*Base*) and the translation model, so the app works offline from the first start. Other speech models, and *Small* on a PC with an NVIDIA graphics card, are downloaded the first time you pick them.

The caption bar:
- Drag it anywhere; drag the small corner ◢ to resize.
- Tick **Let clicks pass through the caption bar** so you can click the video underneath. Untick it to move the bar again.
- Change text size, background, number of lines, and whether the original words are shown, from the main window.

**Make subtitle file…** turns a whole video into a translated `.srt` next to the video. In VLC: *Subtitle > Add Subtitle File…*.
This is more accurate than live mode because it can read the whole film at once.

## Speed and accuracy

| Speech model | Download | Good for |
|---|---|---|
| Tiny | 75 MB | very old laptops; rough captions |
| **Base** | 145 MB | **laptops without a graphics card (chosen automatically)** |
| **Small** | 485 MB | **PCs with an NVIDIA graphics card (chosen automatically), or fast desktops** |
| Medium | 1.5 GB | fast PCs; clearer captions |
| Large v3 Turbo | 1.6 GB | NVIDIA graphics card |

The translation model (NLLB-200, 630 MB) is shared by all of them.
In our Windows tests on a 4-core cloud PC with no graphics card, captions appeared about 2.5 to 4 seconds after each sentence with *Base*. *Small* was more accurate but fell behind live speech on that PC (8 to 12 seconds), so pick it only on a faster machine or with a graphics card. For a film you can also use *Make subtitle file…*, which has no delay at all.
Loud music, overlapping voices and strong accents lower accuracy, as with any automatic captions.

## If something goes wrong

- **No captions while a film plays:** check that "Listen to" is *System audio* and "Device" is the
  speakers or headphones you are actually hearing the film on.
- **Microphone mode says Windows is blocking it:** open Settings > Privacy & security > Microphone
  and turn on "Let desktop apps access your microphone".
- **Captions lag behind:** pick *Base* or *Tiny* under Speech model, or turn off "Show words while
  the sentence is still being spoken".
- **Windows says "Windows protected your PC" when installing:** the app isn't code-signed yet.
  Click *More info*, then *Run anyway*.
- A log file is kept at `%LOCALAPPDATA%\LiveTranslateCaptions\app.log`.

## Mac and Android

See [docs/ROADMAP.md](docs/ROADMAP.md).

## Command line

`ltc-cli.exe` (installed next to the app) runs the same engine without the window:

```
ltc-cli.exe --file film.mkv --target fr            # print live-style captions for a file
ltc-cli.exe --make-srt film.mkv --target Spanish   # write film.es.srt
ltc-cli.exe --listen 60 --target ja                # caption system audio for 60 s
ltc-cli.exe --list-languages
```

## Offline use

The default models come with the app. Models you download later are saved in
`%LOCALAPPDATA%\LiveTranslateCaptions\models`. To give a PC without internet more models,
copy them into the `models` folder next to `LiveTranslateCaptions.exe`.

## Licences

App code: MIT. Speech model: Whisper (MIT). Translation model: Meta NLLB-200 (CC-BY-NC 4.0, non-commercial use).
Test speech: Google FLEURS (CC-BY 4.0).

## For developers

```
pip install -r requirements.txt pytest
python -m pytest tests --ignore=tests/e2e
python -m livesubs                     # start the app
```

The GitHub Actions workflow builds the Windows app with PyInstaller, runs it on real recorded speech in
four languages, plays audio through a virtual sound card to test live system-audio capture, opens the
caption window and takes a screenshot, and builds and test-installs the Inno Setup installer.
