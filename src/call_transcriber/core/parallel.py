"""How the chosen number of CPU cores is shared out: recordings at once x cores each.

Whisper barely speeds up past a few cores on one recording (on an Apple M5, 8 cores were no
faster than 4), so the cores are spread over several recordings at once, each in its own engine
process. Each engine holds its own copy of the model, so the number at once is also kept within
half of the computer's memory.

Measured on an Apple M5 (10 cores, 16 GB) with real call recordings, calls a minute:
  Fast:      1 at once x 8 cores 48,  2 x 4 60,  5 x 2 60,  10 x 1 65
  Standard:  1 at once x 8 cores  8,  2 x 4 16,  5 x 2 22,  10 x 1 20
Engine memory: Fast up to 0.6 GB, Standard up to 0.8 GB, Best 1.3 GB.
"""

from __future__ import annotations

import ctypes
import os
import subprocess
import sys

PER_RECORDING = {"fast": 1, "standard": 2, "best": 2}  # cores per recording: the fastest split measured
MEMORY_SHARE = 0.5  # the most of the computer's memory the engines may use together
ENGINE_MEMORY = {  # bytes one engine uses with each model, as measured plus headroom
    "fast": 768 * 1024 ** 2,
    "standard": 1024 * 1024 ** 2,
    "best": 2 * 1024 ** 3,
}


def split_cores(cores: int, model_key: str, memory: int | None) -> tuple[int, int]:
    """(recordings at once, cores for each) for a total of `cores`."""
    cores = max(1, cores)
    per = min(PER_RECORDING.get(model_key, 2), cores)
    workers = max(1, cores // per)
    if memory:
        fits = int(memory * MEMORY_SHARE // ENGINE_MEMORY.get(model_key, ENGINE_MEMORY["best"]))
        workers = max(1, min(workers, fits))
    return workers, max(per, cores // workers)


def physical_memory() -> int | None:
    """Bytes of memory in this computer, or None if it cannot be found out."""
    try:
        if sys.platform == "win32":
            class MemoryStatus(ctypes.Structure):
                _fields_ = [("length", ctypes.c_ulong), ("load", ctypes.c_ulong),
                            ("total_physical", ctypes.c_ulonglong), ("available_physical", ctypes.c_ulonglong),
                            ("total_page_file", ctypes.c_ulonglong), ("available_page_file", ctypes.c_ulonglong),
                            ("total_virtual", ctypes.c_ulonglong), ("available_virtual", ctypes.c_ulonglong),
                            ("available_extended_virtual", ctypes.c_ulonglong)]

            status = MemoryStatus()
            status.length = ctypes.sizeof(MemoryStatus)
            if ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(status)):
                return int(status.total_physical)
            return None
        if sys.platform == "darwin":
            out = subprocess.run(["sysctl", "-n", "hw.memsize"], capture_output=True, text=True, timeout=5)
            return int(out.stdout.strip())
        return os.sysconf("SC_PAGE_SIZE") * os.sysconf("SC_PHYS_PAGES")
    except Exception:
        return None
