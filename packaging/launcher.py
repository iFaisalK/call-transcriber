"""PyInstaller entry point."""

import multiprocessing
import sys

if __name__ == "__main__":
    # A library (tqdm) starts Python's multiprocessing resource tracker, which re-runs this
    # executable with "-c ..." arguments. freeze_support() hands those runs to multiprocessing
    # instead of starting a second copy of the app.
    multiprocessing.freeze_support()

    from call_transcriber.__main__ import main

    sys.exit(main())
