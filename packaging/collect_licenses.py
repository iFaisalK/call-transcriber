"""Gather the licence texts of every runtime dependency into build/licenses (shipped in the app).

Run from the repository root:  python packaging/collect_licenses.py
Prints a table of package, version and licence (used for the README).
"""

import re
import shutil
import sys
from importlib import metadata
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
OUT = ROOT / "build" / "licenses"
ROOTS = ["faster-whisper", "av", "PySide6-Essentials", "truststore", "reportlab"]
LICENSE_FILE = re.compile(r"(LICEN[CS]E|COPYING|NOTICE|AUTHORS)", re.I)

MODEL_NOTICE = """Whisper models
==============
base.en and small.en (bundled) and large-v3-turbo (downloaded on request) are OpenAI Whisper
weights released under the MIT licence, converted to CTranslate2 format by SYSTRAN
(Systran/faster-whisper-*) and by Mobius Labs (now dropbox-dash/faster-whisper-large-v3-turbo),
also under the MIT licence.

FFmpeg (inside PyAV)
====================
PyAV's binary wheels include FFmpeg libraries (LGPL v3 or later) linked with libx264 and
libx265, which are GPL v2 or later. Source code is available from https://ffmpeg.org,
https://code.videolan.org/videolan/x264 and https://bitbucket.org/multicoreware/x265_git.
"""


def requirement_names(dist) -> list[str]:
    names = []
    for req in dist.requires or []:
        if "extra ==" in req:
            continue
        marker_ok = True
        if ";" in req:
            req, marker = req.split(";", 1)
            try:
                from packaging.markers import Marker

                marker_ok = Marker(marker).evaluate()
            except Exception:
                marker_ok = True
        if marker_ok:
            names.append(re.split(r"[ <>=!~\[(]", req.strip(), maxsplit=1)[0])
    return names


def closure() -> list:
    seen, todo, dists = set(), list(ROOTS), []
    while todo:
        name = todo.pop()
        key = name.lower().replace("_", "-")
        if key in seen:
            continue
        seen.add(key)
        try:
            dist = metadata.distribution(name)
        except metadata.PackageNotFoundError:
            continue
        dists.append(dist)
        todo.extend(requirement_names(dist))
    return sorted(dists, key=lambda d: d.metadata["Name"].lower())


def licence_of(dist) -> str:
    meta = dist.metadata
    text = meta.get("License-Expression") or ""
    if not text:
        classifiers = [c.split("::")[-1].strip() for c in meta.get_all("Classifier") or []
                       if c.startswith("License ::")]
        text = ", ".join(classifiers) or (meta.get("License") or "").splitlines()[0:1] and meta.get("License").splitlines()[0]
    return text or "see licence file"


def main() -> int:
    shutil.rmtree(OUT, ignore_errors=True)
    OUT.mkdir(parents=True)
    rows = []
    for dist in closure():
        name, version = dist.metadata["Name"], dist.version
        folder = OUT / f"{name}-{version}"
        folder.mkdir()
        copied = 0
        for f in dist.files or []:
            if LICENSE_FILE.search(f.name) and ".dist-info" in str(f):
                src = Path(dist.locate_file(f))
                if src.is_file():
                    shutil.copy2(src, folder / f.name)
                    copied += 1
        if not copied and dist.metadata.get("License"):
            (folder / "LICENSE.txt").write_text(dist.metadata["License"], encoding="utf-8")
        rows.append((name, version, licence_of(dist)))
    (OUT / "MODELS-AND-FFMPEG.txt").write_text(MODEL_NOTICE, encoding="utf-8")
    with open(OUT / "THIRD-PARTY-NOTICES.txt", "w", encoding="utf-8") as handle:
        handle.write("Third-party software in Call Transcriber\n\n")
        for row in rows:
            handle.write(f"{row[0]} {row[1]}: {row[2]}\n")
    for row in rows:
        print(f"| {row[0]} | {row[1]} | {row[2]} |")
    return 0


if __name__ == "__main__":
    sys.exit(main())
