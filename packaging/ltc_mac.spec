# PyInstaller spec for the Mac app: builds "Live Translate Captions.app" holding two programs
# that share the same files:
#   Contents/MacOS/LiveTranslateCaptions  - the app (what Finder opens)
#   Contents/MacOS/ltc-cli                - same app for the command line and the automated tests
import os
import sys

from PyInstaller.utils.hooks import collect_data_files, collect_dynamic_libs, collect_submodules

root = os.path.abspath(os.path.join(SPECPATH, ".."))
sys.path.insert(0, root)
from livesubs import __version__  # noqa: E402

datas = []
binaries = []
for pkg in ("faster_whisper", "soundcard", "onnxruntime", "langdetect", "docx", "uroman"):
    datas += collect_data_files(pkg)
for pkg in ("ctranslate2", "onnxruntime", "av", "sentencepiece"):
    binaries += collect_dynamic_libs(pkg)
datas += [(os.path.join(root, "livesubs", "LICENSES.txt"), "livesubs"),
          (os.path.join(root, "livesubs", "LICENSES.txt"), ".")]
hidden = (collect_submodules("soundcard") + collect_submodules("livesubs") + collect_submodules("uroman")
          + collect_submodules("langdetect") + collect_submodules("docx")
          + ["PIL.ImageGrab", "lxml.etree", "objc", "Foundation", "AppKit", "Quartz", "CoreMedia",
             "ScreenCaptureKit"])

a = Analysis(
    [os.path.join(root, "packaging", "mac", "run_app_mac.py")],
    pathex=[root],
    binaries=binaries,
    datas=datas,
    hiddenimports=hidden,
    excludes=["torch", "tensorflow", "matplotlib", "scipy", "pandas", "IPython", "pytest", "comtypes"],
    noarchive=False,
)
pyz = PYZ(a.pure)
icon = os.path.join(root, "packaging", "icon.icns")
icon = icon if os.path.exists(icon) else None

gui = EXE(pyz, a.scripts, [], exclude_binaries=True, name="LiveTranslateCaptions", console=False,
          argv_emulation=False, icon=icon, upx=False)
cli = EXE(pyz, a.scripts, [], exclude_binaries=True, name="ltc-cli", console=True, argv_emulation=False,
          icon=icon, upx=False)
coll = COLLECT(gui, cli, a.binaries, a.datas, name="LiveTranslateCaptions", upx=False)
app = BUNDLE(
    coll,
    name="Live Translate Captions.app",
    icon=icon,
    bundle_identifier="org.livetranslatecaptions.app",
    version=__version__,
    info_plist={
        "CFBundleName": "Live Translate Captions",
        "CFBundleDisplayName": "Live Translate Captions",
        "CFBundleShortVersionString": __version__,
        "CFBundleVersion": __version__,
        "LSMinimumSystemVersion": "12.0",
        "LSApplicationCategoryType": "public.app-category.utilities",
        "NSHighResolutionCapable": True,
        "NSMicrophoneUsageDescription": "Live Translate Captions listens to the microphone to caption and "
                                        "translate what people say (Conversation and Microphone modes). "
                                        "Nothing leaves your Mac.",
        "NSAudioCaptureUsageDescription": "Live Translate Captions listens to the sound your Mac plays to "
                                          "caption and translate it. Nothing leaves your Mac.",
        "NSHumanReadableCopyright": "Free, non-commercial. See LICENSES.txt.",
    },
)
