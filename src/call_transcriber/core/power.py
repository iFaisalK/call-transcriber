"""Keep the computer from sleeping through inactivity while recordings are queued.

Only idle sleep is prevented: the display may still turn off, and closing a laptop lid
or choosing Sleep still works.
"""

from __future__ import annotations

import ctypes
import logging
import sys
from typing import Callable

log = logging.getLogger(__name__)

REASON = "Call Transcriber is transcribing recordings"


def make_keep_awake(platform: str = sys.platform) -> Callable[[bool], None]:
    """Return keep_awake(busy). Call it from the worker thread only (Windows tracks it per thread)."""
    try:
        if platform == "win32":
            return _WindowsKeepAwake()
        if platform == "darwin":
            return _MacKeepAwake()
    except Exception:
        log.exception("Keep-awake is not available on this computer")
    return lambda busy: None


class _WindowsKeepAwake:
    ES_CONTINUOUS = 0x80000000
    ES_SYSTEM_REQUIRED = 0x00000001

    def __init__(self):
        self._set = ctypes.windll.kernel32.SetThreadExecutionState
        self._set.argtypes = [ctypes.c_uint32]
        self._set.restype = ctypes.c_uint32

    def __call__(self, busy: bool) -> None:
        flags = self.ES_CONTINUOUS | (self.ES_SYSTEM_REQUIRED if busy else 0)
        if self._set(flags) == 0:
            log.warning("SetThreadExecutionState failed")


class _MacKeepAwake:
    _LEVEL_ON = 255
    _UTF8 = 0x08000100

    def __init__(self):
        self._iokit = ctypes.cdll.LoadLibrary("/System/Library/Frameworks/IOKit.framework/IOKit")
        self._cf = ctypes.cdll.LoadLibrary(
            "/System/Library/Frameworks/CoreFoundation.framework/CoreFoundation")
        self._cf.CFStringCreateWithCString.argtypes = [ctypes.c_void_p, ctypes.c_char_p, ctypes.c_uint32]
        self._cf.CFStringCreateWithCString.restype = ctypes.c_void_p
        self._cf.CFRelease.argtypes = [ctypes.c_void_p]
        self._iokit.IOPMAssertionCreateWithName.argtypes = [
            ctypes.c_void_p, ctypes.c_uint32, ctypes.c_void_p, ctypes.POINTER(ctypes.c_uint32)]
        self._iokit.IOPMAssertionCreateWithName.restype = ctypes.c_int
        self._iokit.IOPMAssertionRelease.argtypes = [ctypes.c_uint32]
        self._iokit.IOPMAssertionRelease.restype = ctypes.c_int
        self._assertion: int | None = None

    def _cfstr(self, text: str):
        return self._cf.CFStringCreateWithCString(None, text.encode("utf-8"), self._UTF8)

    def __call__(self, busy: bool) -> None:
        if busy and self._assertion is None:
            kind, name = self._cfstr("PreventUserIdleSystemSleep"), self._cfstr(REASON)
            assertion = ctypes.c_uint32(0)
            try:
                result = self._iokit.IOPMAssertionCreateWithName(
                    kind, self._LEVEL_ON, name, ctypes.byref(assertion))
            finally:
                self._cf.CFRelease(kind)
                self._cf.CFRelease(name)
            if result == 0:
                self._assertion = assertion.value
            else:
                log.warning("Could not prevent idle sleep (IOKit error %d)", result)
        elif not busy and self._assertion is not None:
            self._iokit.IOPMAssertionRelease(self._assertion)
            self._assertion = None
