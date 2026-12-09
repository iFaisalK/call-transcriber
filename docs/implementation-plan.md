# Call Transcriber: implementation plan

The design is agreed (see the brief). This plan covers only how it is built.

## Layout

```
src/call_transcriber/
  core/            plain Python, no Qt imports (a test enforces this)
    paths.py       audio extensions, path mirroring, name clashes, nested-folder refusal
    readiness.py   "finished file" check: size and mtime stable for 10 s, and it opens
    scanner.py     walk the recordings tree, decide done / failed / pending
    transcript.py  header and [mm:ss] formatting, temp-file write and rename, leftover cleanup
    failures.py    persistent Failed list, keyed by path, cleared when the file changes
    stats.py       persistent "Done today" counter
    settings.py    per-user settings (JSON in the app data folder)
    engine.py      faster-whisper wrapper (int8, 4 threads, en, beam 5, VAD), stop between segments
    models.py      Fast / Standard / Best catalogue, pinned revisions, checksummed download
    service.py     the worker thread: catch-up, 30 s polling, one file at a time, status events
    power.py       keep-awake while work is queued (Windows SetThreadExecutionState, macOS IOKit)
    autostart.py   login item (Windows HKCU Run key, macOS LaunchAgent)
    selftest.py    --self-test: transcribe bundled samples offline, exit 0 or 1
  gui/             PySide6: main window, Failed dialog, tray / menu bar icon, single instance
tests/unit/        pytest, fast, no model needed
tests/integration/ real model: `say` + afconvert speech, plus one corrupt file
packaging/         PyInstaller spec, Inno Setup script, dmg script, licence collection
.github/workflows/ build.yml: Windows installer and macOS dmg, self-test on both, upload artifacts
```

## Order of work

1. Core modules test-first, one behaviour at a time (red, green, refactor).
2. Service loop tests with a fake transcriber (ordering, skip-if-done, failures, stop, output-folder outages).
3. Integration test with the real small.en model.
4. GUI layer on top of the service events.
5. PyInstaller build and dmg on this Mac; self-test the packaged app; manual walk-through.
6. GitHub Actions for both platforms (after approval to create the private repo and push).
7. README for staff and maintainers, licence table, speed report.

## Decisions taken while building

- Settings, Failed list and counters are JSON files in the per-user app data folder
  (`%LOCALAPPDATA%\Call Transcriber` on Windows, `~/Library/Application Support/Call Transcriber` on macOS).
- Folder and accuracy controls are disabled while running ("Stop to change"), so a running job never
  switches folder or model underneath itself.
- The app resumes running on relaunch if it was running when it quit; with autostart on it starts
  hidden in the tray / menu bar.
- Two recordings with the same base name in one folder (call.wav, call.mp3): the first transcribed
  gets call.txt, the other gets call.mp3.txt, so no recording is ever skipped.
- A transcripts folder that cannot be written (network share down) is not the recording's fault:
  the file stays queued and is retried, it is not added to Failed.
- Windows installer installs per user (no admin rights needed).
- The engine runs in a child process (loaded once per Start). Measured: faster-whisper cannot be
  interrupted while it prepares a long file (Stop took 21 s on a 60-minute call in-process);
  ending the child makes Stop take under a second, and a decoder crash only fails that file.
- A recording that stays unchanged but cannot be opened for 10 minutes is listed as failed
  ("unreadable"); brief locks are retried.
- Fast (base.en) is the default and ships in the installer together with Standard (small.en), so
  both work offline from the first launch; only Best is downloaded. A saved choice is kept.
- Whether a recording is done depends only on its transcript file existing, never on the model
  that wrote it, so changing accuracy does not redo finished recordings.
- CPU cores can be changed at any time: the engine process is reloaded with the new count
  before the next file, never during one. Check speed also works while running: it stops the
  worker (the current file is redone), measures with nothing else on the CPU, then starts again.
- Time left is estimated from file sizes (known from the scan) and the recent time per byte for
  each file type, so no recording has to be opened just to estimate.
- Several recordings at once (replaces "one file at a time" from the brief, at the client's
  request): one Whisper recording barely speeds up past a few threads, so the chosen cores are
  split into several engine processes (1 thread each for Fast, 2 for Standard and Best: the
  fastest splits measured on real calls), capped by memory. The worker thread
  still does all the bookkeeping itself; only the engines run in parallel, so saving, the Failed
  list and the counts are never shared between threads. CPU cores now means the total, default
  all of them, and Check speed recommends the fastest.
- All transcripts in one place: `All transcripts.txt` (appended as each transcript is saved) and
  `All transcripts.pdf` (ReportLab, remade when idle and at most every 10 minutes while busy).
- Whisper settings for 8 kHz phone calls (1.2.1): the voice detector's threshold is 0.1 instead
  of the default 0.5, and each sentence is not carried into the next
  (`condition_on_previous_text=False`). A reviewer's corrections of one real call showed the
  default detector removing the customer's side (names, an address, short answers) as silence,
  and invented text after the call ended. With the change, Best caught 8 of 14 missed phrases
  instead of 1 and Fast 7 instead of 0; over 20 other calls the speech removed halved, invented
  text over silence fell from 18 lines to 5, and it was no slower.
- Redo transcripts made with older settings (opt-in tick box): transcripts record the app
  version; older ones are redone only when no new recording is ready, replaced in one step, and
  a recording that cannot be redone keeps its earlier transcript (it is not listed as failed).
  Headers are read a couple of thousand per scan so a network share is not flooded, and redone
  entries in `All transcripts.txt` are swapped in batches on the PDF's timetable and at Stop.
