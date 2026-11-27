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
