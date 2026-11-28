# PyInstaller build for Windows (folder, wrapped by Inno Setup) and macOS (.app, wrapped in a .dmg).
# Run from the repository root:  pyinstaller packaging/call_transcriber.spec --noconfirm
# Needs build/models/base.en and small.en (packaging/fetch_model.py) and build/licenses (packaging/collect_licenses.py).

import re
import sys
from pathlib import Path

from PyInstaller.utils.hooks import collect_data_files, collect_dynamic_libs

ROOT = Path(SPECPATH).parent
APP_NAME = "Call Transcriber"
WIN_NAME = "CallTranscriber"
VERSION = re.search(r'__version__ = "([^"]+)"', (ROOT / "src/call_transcriber/__init__.py").read_text()).group(1)
MODELS = ROOT / "build" / "models"
BUNDLED = ("base.en", "small.en")  # Fast (the default) and Standard; Best is downloaded on request
LICENSES = ROOT / "build" / "licenses"
is_mac = sys.platform == "darwin"

for needed, how in (*((MODELS / m / "model.bin", "packaging/fetch_model.py") for m in BUNDLED),
                    (LICENSES, "packaging/collect_licenses.py")):
    if not needed.exists():
        raise SystemExit(f"Missing {needed}: run python {how} first")

datas = [
    *((str(MODELS / m), f"models/{m}") for m in BUNDLED),
    (str(ROOT / "src" / "call_transcriber" / "resources"), "call_transcriber/resources"),
    (str(LICENSES), "licenses"),
]
datas += collect_data_files("faster_whisper")  # assets/silero_vad_v6.onnx for vad_filter
binaries = collect_dynamic_libs("ctranslate2") + collect_dynamic_libs("onnxruntime")
# PyAV's FFmpeg libraries are collected by the av hook (av/.dylibs on macOS, av.libs on Windows).

a = Analysis(
    [str(ROOT / "packaging" / "launcher.py")],
    pathex=[str(ROOT / "src")],
    binaries=binaries,
    datas=datas,
    hiddenimports=["call_transcriber.gui.app", "call_transcriber.core.selftest"],
    excludes=["tkinter", "matplotlib", "IPython", "pytest", "PyInstaller"],
    noarchive=False,
)
pyz = PYZ(a.pure)

exe = EXE(
    pyz,
    a.scripts,
    [],
    exclude_binaries=True,
    name=APP_NAME if is_mac else WIN_NAME,
    console=False,
    icon=str(ROOT / "packaging" / "icons" / ("app.icns" if is_mac else "app.ico")),
    upx=False,
    argv_emulation=False,
)
coll = COLLECT(exe, a.binaries, a.datas, name=APP_NAME if is_mac else WIN_NAME, upx=False)

if is_mac:
    app = BUNDLE(
        coll,
        name=f"{APP_NAME}.app",
        icon=str(ROOT / "packaging" / "icons" / "app.icns"),
        bundle_identifier="com.calltranscriber.app",
        version=VERSION,
        info_plist={
            "CFBundleDisplayName": APP_NAME,
            "CFBundleShortVersionString": VERSION,
            "CFBundleVersion": VERSION,
            "LSMinimumSystemVersion": "13.0",
            "LSApplicationCategoryType": "public.app-category.business",
            "NSHighResolutionCapable": True,
            "NSRequiresAquaSystemAppearance": False,
        },
    )
