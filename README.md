# Live Translate Captions

Live, translated captions for anything your computer is playing: a film in VLC, a YouTube video, a video call.
It listens to the computer's sound, works out what is being said, translates it into the language you pick,
and shows it in a caption bar that floats over your video, much like Windows Live Captions.

- Hears about 100 spoken languages and detects the language by itself.
- Translates into about 130 languages (any language to any language, not only English).
- Runs on your own computer with free models. After the first download it works without internet.
- Can also turn a video file into a translated `.srt` subtitle file that VLC can load.
- **Speak text:** type or paste text, translate it and hear it read aloud, or save it as a `.wav`.
- **Conversation:** two people, two languages, one microphone. Each sentence is shown and spoken in the other person's language.
- **Voice-over for films:** read the translated captions aloud while the film plays, or make a voice-over sound track for a film file.
- **Documents:** translate `.txt`, Word `.docx` and subtitle `.srt`/`.vtt` files, keeping their layout and timings.

## Install on Windows

There are two downloads of the same app. Pick one:

- **Small** (`LiveTranslateCaptions-Setup-1.0.5-Small.exe`): quick to download. The first time you open the app it downloads
  the speech and translation models once, with a progress bar, then works offline.
- **Full** (`LiveTranslateCaptions-Setup-1.0.5-Full.exe`): the models are inside, so it works offline from the first start.
  Good for slow or paid internet at home, or for setting up several PCs from one download.

1. Run the installer you picked. No admin rights are needed.
   Windows may show "Windows protected your PC" because the app isn't signed: click **More info**, then **Run anyway**.
2. Open **Live Translate Captions** from the Start menu or the desktop.

There is also a portable zip: unzip it anywhere and run `LiveTranslateCaptions.exe`.

## Install on a Mac

Two downloads for each kind of Mac. Pick the one for your Mac's chip (Apple menu > About This Mac: *Chip* says
"Apple M1/M2/M3/M4…" for **Apple silicon**, *Processor* says "Intel" for **Intel**):

- **Small** (`LiveTranslateCaptions-1.0.5-Mac-AppleSilicon-Small.dmg` or `…-Intel-Small.dmg`): downloads the models once on first start, with a progress bar.
- **Full** (`LiveTranslateCaptions-1.0.5-Mac-AppleSilicon-Full.dmg` or `…-Intel-Full.dmg`): the models are inside; works offline from the first start.

1. Open the `.dmg` and drag **Live Translate Captions** onto **Applications**.
2. Open it from Applications. The app is free and not signed by Apple, so the first time macOS says it
   "could not verify" the app. Click **Done**, open **System Settings > Privacy & Security**, scroll down and click
   **Open Anyway**, enter your password, then **Open Anyway** again. (macOS 14 and older: Control-click the app, choose **Open**.)
   You only do this once.
3. The first time you press **Start**, macOS asks to let the app use **Screen & System Audio Recording**. Turn it on
   for Live Translate Captions, then quit (Cmd-Q) and reopen the app. The app only uses the sound; nothing leaves your Mac.
4. Conversation and Microphone mode ask for the microphone once: click **Allow**.

Needs macOS 12 or newer. Hearing the Mac's own sound needs macOS 13 (Ventura) or newer, and leaves the app's own
voice-over out automatically. On macOS 12, install the free [BlackHole](https://existential.audio/blackhole/) sound
driver, send the Mac's sound to it, and pick *Microphone > BlackHole 2ch* in the app.

On a Mac the *Voice* option *Mac voice* uses the voices that come with macOS (System Settings > Accessibility >
Spoken Content > System voice > Manage Voices to add more). Logs are in `~/Library/Application Support/LiveTranslateCaptions/app.log`.

## Use it

1. **Listen to:** keep *System audio (what you hear)* to caption what's playing. Pick *Microphone* to caption people in the room.
2. **Spoken language:** leave on *Auto-detect*, or pick the film's language for slightly better accuracy.
3. **Captions in:** the language you want to read.
4. Press **Start live captions**, then play your video.

The Full installer already contains the default speech model (*Base*) and the translation model, so the app works offline from the first start. The Small installer downloads those two models the first time it opens. Other speech models, and *Small* on a PC with an NVIDIA graphics card, are downloaded the first time you pick them.

The caption bar:
- Drag it anywhere. Drag its left or right edge to make it wider or narrower, or the corner ◢ to change its height.
- **Bar width** in the main window stretches it up to the full width of the screen (or press **Full width**). It starts at 80% of the screen.
- Tick **Let clicks pass through the caption bar** so you can click the video underneath. Untick it to move the bar again.
- Change text size, background, number of lines, and whether the original words are shown, from the main window.

**Make subtitle file…** turns a whole video into a translated `.srt` next to the video. In VLC: *Subtitle > Add Subtitle File…*.
This is more accurate than live mode because it can read the whole film at once.

## Speaking, conversation, voice-over and documents

- **Speak text tab:** pick *From* (or leave on *Detect automatically*) and *To*, then **Translate and speak**. **Save as audio…** writes a `.wav`.
- **Conversation tab:** set the language of person A and person B, press **Start conversation** and speak one at a time.
  The app works out who spoke, shows the translation and says it aloud. The microphone pauses while the app talks, so it doesn't hear itself.
- **Voice-over:** on the *Live captions* tab, tick **Read the captions aloud**. On Windows 10 (2004) and later, and on macOS 13 and later, the app listens to
  everything except its own voice, so the voice-over isn't captioned again. Turn the film down a little so the voice is clear.
  **Make voice-over track…** writes `film.<language>.voiceover.m4a`: the film's sound turned down with the translated voice over it.
  In VLC: *Media > Open Multiple Files…*, add the film, tick *Show more options*, *Play another media synchronously* and pick the `.m4a`,
  then choose it under *Audio > Audio Track*.
- **Documents tab:** choose a file and a language, then **Translate document**. The copy is saved next to it as `name.<language>.docx` (or `.txt`, `.srt`, `.vtt`).

**Voices.** The app uses Meta's free MMS voices, which cover about 1,100 languages including Twi, Ewe and Hausa. Each voice is
downloaded the first time you use it (about 110 MB). For Italian, Japanese, Chinese, Korean and a few others that MMS doesn't cover,
the app uses a voice installed in Windows (*Settings > Time & language > Speech > Add voices*), or on a Mac a voice that comes with macOS. Pick the voice under *Voice* on the
*Speak text* tab.

## Speed and accuracy

| Speech model | Download | Good for |
|---|---|---|
| Tiny | 75 MB | very old laptops; rough captions |
| **Base** | 145 MB | **laptops without a graphics card (chosen automatically)** |
| **Small** | 485 MB | **PCs with an NVIDIA graphics card (chosen automatically), or fast desktops** |
| Medium | 1.5 GB | fast PCs; clearer captions |
| Large v3 Turbo | 1.6 GB | NVIDIA graphics card |

The translation model (NLLB-200, 630 MB) is shared by all of them.
The app picks the fastest settings for your PC by itself: *Base* without a graphics card, *Small* with an NVIDIA one, and for English captions Whisper translates straight to English, which skips the translation step. You can change any of this under **Advanced settings**.

In our Windows tests on a 4-core cloud PC with no graphics card, captions appeared about 2 seconds after each phrase with *Base*. *Small* was more accurate but fell behind live speech on that PC (8 to 12 seconds), so pick it only on a faster machine or with a graphics card. For a film you can also use *Make subtitle file…*, which has no delay at all.
Loud music, overlapping voices and strong accents lower accuracy, as with any automatic captions.

## If something goes wrong

- **No captions while a film plays:** check that "Listen to" is *System audio* and "Device" is the
  speakers or headphones you are actually hearing the film on.
- **Microphone mode says Windows is blocking it:** open Settings > Privacy & security > Microphone
  and turn on "Let desktop apps access your microphone".
- **Captions lag behind:** open **Advanced settings** and pick *Tiny* under Speech model, or turn off
  "Show words while the sentence is still being spoken".
- **English captions don't show the original words:** in the fast English mode Whisper translates
  directly, so there is no original text. Untick the English option under **Advanced settings** to see both.
- **Windows says "Windows protected your PC" when installing:** the app isn't code-signed yet.
  Click *More info*, then *Run anyway*.
- A log file is kept at `%LOCALAPPDATA%\LiveTranslateCaptions\app.log`.

## Android

See [docs/ROADMAP.md](docs/ROADMAP.md).

## Command line

`ltc-cli.exe` (installed next to the app) runs the same engine without the window:

```
ltc-cli.exe --file film.mkv --target fr            # print live-style captions for a file
ltc-cli.exe --make-srt film.mkv --target Spanish   # write film.es.srt
ltc-cli.exe --listen 60 --target ja                # caption system audio for 60 s
ltc-cli.exe --list-languages
ltc-cli.exe --speak "Good morning" --target twi --play        # translate and say it
ltc-cli.exe --speak "Bonjour" --target en --wav-out hi.wav    # save as audio
ltc-cli.exe --translate-doc report.docx --target fr           # writes report.fr.docx
ltc-cli.exe --make-voiceover film.mkv --target en             # writes film.en.voiceover.m4a
ltc-cli.exe --listen 600 --target en --speak-captions          # live voice-over
ltc-cli.exe --listen 600 --pair en,fr --capture-kind microphone --speak-captions   # conversation
ltc-cli.exe --list-voices
```

## Offline use

The default models come with the app. Models you download later are saved in
`%LOCALAPPDATA%\LiveTranslateCaptions\models`. To give a PC without internet more models,
copy them into the `models` folder next to `LiveTranslateCaptions.exe`.

## Licences

App code: MIT. Speech model: Whisper (MIT). Translation model: Meta NLLB-200 (CC-BY-NC 4.0, non-commercial use).
Voices: Meta MMS-TTS (CC-BY-NC 4.0, non-commercial use). Because of these two, the app is free and may not be sold.
Test speech: Google FLEURS (CC-BY 4.0). The full list is in [livesubs/LICENSES.txt](livesubs/LICENSES.txt), which is also
shown on the app's *About* tab and installed as `LICENSES.txt`.

## For developers

```
pip install -r requirements.txt pytest
python -m pytest tests --ignore=tests/e2e
python -m livesubs                     # start the app
```

The GitHub Actions workflow builds the Windows app with PyInstaller, runs it on real recorded speech in
four languages, plays audio through a virtual sound card to test live system-audio capture, opens the
caption window and takes a screenshot, and builds and test-installs the Inno Setup installer.
