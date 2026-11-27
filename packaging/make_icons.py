"""Render the app icon: resources/icon.png, packaging/icons/app.icns (macOS) and app.ico (Windows).

Run from the repository root on a Mac:  python packaging/make_icons.py
The outputs are committed, so builds do not need to run this.
"""

import os
import shutil
import struct
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import QBuffer, QByteArray, QIODevice  # noqa: E402
from PySide6.QtGui import QGuiApplication  # noqa: E402

from call_transcriber.gui.icons import render_app_icon  # noqa: E402

ICONS = ROOT / "packaging" / "icons"


def png_bytes(size: int) -> bytes:
    data = QByteArray()
    buffer = QBuffer(data)
    buffer.open(QIODevice.OpenModeFlag.WriteOnly)
    render_app_icon(size).save(buffer, "PNG")
    return bytes(data)


def write_ico(path: Path, sizes=(16, 24, 32, 48, 64, 128, 256)) -> None:
    """An .ico holding PNG images (supported since Windows Vista)."""
    images = [png_bytes(s) for s in sizes]
    header = struct.pack("<HHH", 0, 1, len(images))
    offset = 6 + 16 * len(images)
    entries = b""
    for size, data in zip(sizes, images):
        dim = 0 if size >= 256 else size
        entries += struct.pack("<BBBBHHII", dim, dim, 0, 0, 1, 32, len(data), offset)
        offset += len(data)
    path.write_bytes(header + entries + b"".join(images))


def write_icns(path: Path) -> None:
    with tempfile.TemporaryDirectory() as tmp:
        iconset = Path(tmp) / "app.iconset"
        iconset.mkdir()
        for base in (16, 32, 128, 256, 512):
            (iconset / f"icon_{base}x{base}.png").write_bytes(png_bytes(base))
            (iconset / f"icon_{base}x{base}@2x.png").write_bytes(png_bytes(base * 2))
        subprocess.run(["iconutil", "-c", "icns", str(iconset), "-o", str(path)], check=True)


def main() -> None:
    app = QGuiApplication([])  # noqa: F841
    ICONS.mkdir(parents=True, exist_ok=True)
    (ROOT / "src" / "call_transcriber" / "resources" / "icon.png").write_bytes(png_bytes(256))
    write_ico(ICONS / "app.ico")
    if shutil.which("iconutil"):
        write_icns(ICONS / "app.icns")
    print("\n".join(f"{p}: {p.stat().st_size} bytes" for p in sorted(ICONS.iterdir())))


if __name__ == "__main__":
    main()
