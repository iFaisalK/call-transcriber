"""Entry point: the app, or --self-test."""

from __future__ import annotations

import argparse
import logging
import os
import sys

# Never reach for the network or send usage data: the model files are local.
os.environ.setdefault("HF_HUB_OFFLINE", "1")
os.environ.setdefault("HF_HUB_DISABLE_TELEMETRY", "1")
os.environ.setdefault("DO_NOT_TRACK", "1")

from . import APP_NAME, __version__  # noqa: E402
from .core.app_logging import setup_logging  # noqa: E402
from .core.settings import app_data_dir  # noqa: E402


def _report_factory(path):
    handle = open(path, "w", encoding="utf-8")

    def report(line: str) -> None:
        handle.write(line + "\n")
        handle.flush()
        if sys.stdout is not None:
            print(line, flush=True)

    return report


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="call-transcriber", description=APP_NAME)
    parser.add_argument("--self-test", action="store_true",
                        help="transcribe the bundled samples offline and exit 0 if all is well")
    parser.add_argument("--autostart", action="store_true", help=argparse.SUPPRESS)
    parser.add_argument("--version", action="version", version=f"{APP_NAME} {__version__}")
    args, _unknown = parser.parse_known_args(argv)  # macOS may add -psn_... arguments

    data = app_data_dir()
    setup_logging(data)
    log = logging.getLogger("call_transcriber")
    log.info("%s %s starting (%s)", APP_NAME, __version__, " ".join(sys.argv[1:]) or "no arguments")

    if args.self_test:
        from .core.bundle import bundled_models_dir
        from .core.selftest import run_self_test

        report = _report_factory(data / "logs" / "self-test.txt")
        code = run_self_test(bundled_models_dir(), report=report)
        log.info("Self-test finished with exit code %d", code)
        return code

    from .gui.app import run_gui

    return run_gui(autostart_launch=args.autostart)


if __name__ == "__main__":
    sys.exit(main())
