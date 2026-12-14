# PyInstaller spec: builds one folder with two programs that share the same files:
#   LiveTranslateCaptions.exe  - the app (no console window)
#   ltc-cli.exe                - same app with a console, for command-line use and tests
import os
from PyInstaller.utils.hooks import collect_data_files, collect_dynamic_libs, collect_submodules

root = os.path.abspath(os.path.join(SPECPATH, ".."))
datas = []
binaries = []
for pkg in ("faster_whisper", "soundcard", "onnxruntime", "langdetect", "docx", "uroman"):
    datas += collect_data_files(pkg)
for pkg in ("ctranslate2", "onnxruntime", "av", "sentencepiece"):
    binaries += collect_dynamic_libs(pkg)
datas += [(os.path.join(root, "livesubs", "LICENSES.txt"), "livesubs")]
hidden = (collect_submodules("soundcard") + collect_submodules("livesubs") + collect_submodules("uroman")
          + collect_submodules("langdetect") + collect_submodules("docx")
          + ["PIL.ImageGrab", "comtypes", "comtypes.client", "comtypes.automation", "lxml.etree"])

a = Analysis(
    [os.path.join(root, "run_app.py")],
    pathex=[root],
    binaries=binaries,
    datas=datas,
    hiddenimports=hidden,
    excludes=["torch", "tensorflow", "matplotlib", "scipy", "pandas", "IPython", "pytest"],
    noarchive=False,
)
pyz = PYZ(a.pure)
icon = os.path.join(root, "packaging", "icon.ico")
icon = icon if os.path.exists(icon) else None

gui = EXE(pyz, a.scripts, [], exclude_binaries=True, name="LiveTranslateCaptions", console=False,
          icon=icon, upx=False)
cli = EXE(pyz, a.scripts, [], exclude_binaries=True, name="ltc-cli", console=True, icon=icon, upx=False)
coll = COLLECT(gui, cli, a.binaries, a.datas, name="LiveTranslateCaptions", upx=False)
