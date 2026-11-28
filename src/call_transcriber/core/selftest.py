"""--self-test: transcribe the bundled samples with each bundled model, offline, and check them.

Exit code 0 means the packaged app works on this computer: native libraries load, every
audio format decodes, the VAD model is present, transcripts are written, and a corrupt file
lands in the Failed list. CI runs this on the built Windows and macOS apps.
"""

from __future__ import annotations

import contextlib
import json
import platform
import shutil
import socket
import sys
import tempfile
import time
from pathlib import Path
from typing import Callable

from .. import __version__
from .combined import COMBINED_PDF, COMBINED_TXT
from .engine import SubprocessTranscriber
from .failures import FailureStore
from .models import MODELS, find_model
from .service import Service
from .speedcheck import SPEED_SAMPLE
from .stats import DailyCounter

SAMPLES = Path(__file__).resolve().parents[1] / "resources" / "selftest"


@contextlib.contextmanager
def offline_guard():
    """Refuse every network connection and name lookup inside the block."""
    def blocked(*args, **kwargs):
        raise OSError("network access blocked during self-test")

    saved = (socket.socket.connect, socket.socket.connect_ex, socket.getaddrinfo)
    socket.socket.connect = blocked
    socket.socket.connect_ex = blocked
    socket.getaddrinfo = blocked
    try:
        yield
    finally:
        socket.socket.connect, socket.socket.connect_ex, socket.getaddrinfo = saved


def _words(text: str) -> str:
    return " ".join(text.lower().replace(",", " ").replace(".", " ").split())


def run_self_test(bundled_models_dir: Path, report: Callable[[str], None] = print, timeout: float = 600) -> int:
    report(f"Call Transcriber {__version__} self-test on {platform.platform()} ({platform.machine()}),"
           f" Python {sys.version.split()[0]}")
    bundled = [spec for spec in MODELS.values() if spec.bundled]
    model_dirs = {}
    for spec in bundled:
        folder = find_model(spec, downloads_dir=Path(bundled_models_dir) / "_none_", bundled_dir=bundled_models_dir)
        if folder is None:
            report(f"FAIL: bundled model {spec.model_name} not found in {bundled_models_dir}")
            return 2
        model_dirs[spec.key] = folder
    expected: dict[str, list[str]] = json.loads((SAMPLES / "expected.json").read_text(encoding="utf-8"))

    ok = True
    for spec in bundled:
        report(f"--- {spec.label} ({spec.model_name})")
        ok = _check_model(spec, model_dirs[spec.key], expected, report, timeout) and ok
    if SPEED_SAMPLE.is_file() and SPEED_SAMPLE.stat().st_size > 100_000:
        report(f"ok   speed-check sample present ({SPEED_SAMPLE.stat().st_size // 1000} KB)")
    else:
        report(f"FAIL speed-check sample missing: {SPEED_SAMPLE}")
        ok = False
    report("PASS" if ok else "FAIL")
    return 0 if ok else 1


def _check_model(spec, model_dir: Path, expected: dict[str, list[str]], report: Callable[[str], None],
                 timeout: float) -> bool:
    """Transcribe every sample and a corrupt file with one model, the way the app does."""
    with offline_guard(), tempfile.TemporaryDirectory(prefix="ct-selftest-") as tmp:
        root = Path(tmp)
        rec, out = root / "recordings", root / "transcripts"
        targets = {}
        for name in sorted(expected):
            # sample.wav at the top; the rest in formats/<ext>/ to check subfolder mirroring.
            sub = Path() if name.endswith(".wav") else Path("formats") / Path(name).suffix[1:]
            (rec / sub).mkdir(parents=True, exist_ok=True)
            shutil.copy2(SAMPLES / name, rec / sub / name)
            targets[name] = out / sub / (Path(name).stem + ".txt")
        (rec / "corrupt.wav").write_bytes(b"RIFF\x00\x00\x00\x00WAVEfmt " + bytes(range(256)) * 40)

        started = time.monotonic()
        try:  # the same child-process engine the app uses, with the network blocked there too
            engine = SubprocessTranscriber(model_dir, spec.model_name, offline=True)
        except Exception as exc:
            report(f"FAIL: could not load the model {spec.model_name}: {exc}")
            return False
        report(f"Engine process started and model {spec.model_name} loaded in {time.monotonic() - started:.1f} s")

        service = Service(rec, out, lambda: engine,
                          FailureStore(root / "failures.json"), DailyCounter(root / "stats.json"),
                          scan_interval=0.2, settle_seconds=0, idle_wait=0.1)
        started = time.monotonic()
        service.start()
        try:
            deadline = started + timeout
            while time.monotonic() < deadline:
                if (all(t.exists() for t in targets.values()) and service.status.failed >= 1
                        and (out / COMBINED_PDF).exists()):
                    break
                if service.status.state == "stopped":
                    break
                time.sleep(0.2)
        finally:
            service.stop(timeout=60)
        elapsed = time.monotonic() - started

        ok = True
        for name, target in sorted(targets.items()):
            if not target.exists():
                report(f"FAIL {name}: no transcript ({service.status.message or 'timed out'})")
                ok = False
                continue
            text = target.read_text(encoding="utf-8")
            missing = [w for w in expected[name] if w not in _words(text)]
            body = " | ".join(text.splitlines()[5:])
            if missing or f"Model: {spec.model_name}" not in text:
                report(f"FAIL {name}: expected {missing} in: {body}")
                ok = False
            else:
                report(f"ok   {name}: {body}")
        failures = {f.name: f.reason for f in service.failures()}
        if "corrupt.wav" in failures and "not a valid audio file" in failures["corrupt.wav"].lower():
            report(f"ok   corrupt.wav listed as failed: {failures['corrupt.wav']}")
        else:
            report(f"FAIL corrupt.wav not listed as failed (failed list: {failures})")
            ok = False
        combined = (out / COMBINED_TXT).read_text(encoding="utf-8") if (out / COMBINED_TXT).exists() else ""
        owners = [line for line in combined.splitlines() if line.startswith("Recording: ")]
        if all(any(line.endswith(name) for line in owners) for name in targets):
            report(f"ok   {COMBINED_TXT} holds all {len(targets)} transcripts")
        else:
            report(f"FAIL {COMBINED_TXT} is missing transcripts")
            ok = False
        pdf = out / COMBINED_PDF
        if pdf.exists() and pdf.read_bytes().startswith(b"%PDF-"):
            report(f"ok   {COMBINED_PDF} written ({pdf.stat().st_size // 1000} KB)")
        else:
            report(f"FAIL {COMBINED_PDF} was not written")
            ok = False
        if list(out.rglob("*.partial")):
            report("FAIL unfinished temp files were left behind")
            ok = False
        report(f"Transcribed {len(targets)} samples with {spec.model_name} in {elapsed:.1f} s")
        return ok
