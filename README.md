# Call Transcriber

Call Transcriber writes a text transcript of every call recording in a folder. It runs on
your own computer: recordings and transcripts never leave it, nothing is sent to the internet,
and it costs nothing to run.

It works on **Windows 10 and 11** and on **Apple Silicon Macs** (M1 or later).

- [For staff: install and use it](#for-staff)
- [For the maintainer: build and release](#for-the-maintainer)

---

## For staff

### 1. Get the installer

Your IT contact will give you one of these files (for example on a shared drive):

| Computer | File |
|---|---|
| Windows | `CallTranscriber-Setup-1.2.0-Windows-x64.exe` |
| Mac | `CallTranscriber-1.2.0-macOS-AppleSilicon.dmg` |

Copy it to your Downloads folder.

### 2. Install it

The app is not "signed" by a paid certificate, so Windows and macOS warn you the first time.
This is expected. Follow these steps exactly.

#### Windows

1. Double-click `CallTranscriber-Setup-...exe`.
2. A blue box says **"Windows protected your PC"**. Click the small **More info** link.
3. A **Run anyway** button appears at the bottom. Click **Run anyway**.
4. In the installer, click **Next**, then **Install**, then **Finish**. You do not need an
   administrator password. Leave "Open Call Transcriber now" ticked to start it straight away.

If your web browser blocked the download itself, open the browser's downloads list, choose
**Keep** (in Edge: the **...** menu, then **Keep**, then **Show more**, then **Keep anyway**).

The app is then in the Start menu as **Call Transcriber** (and on the desktop).

#### Mac

1. Double-click `CallTranscriber-...dmg`. A window opens.
2. Drag **Call Transcriber** onto the **Applications** folder in that window.
3. Open your **Applications** folder and double-click **Call Transcriber**.
4. macOS says **"Call Transcriber" Not Opened** (Apple could not verify it). Click **Done**.
5. Open the **Apple menu** (top left), then **System Settings**, then **Privacy & Security**
   in the sidebar.
6. Scroll down to the **Security** section. Next to *"Call Transcriber" was blocked to protect
   your Mac*, click **Open Anyway**.
7. In the box that appears, click **Open Anyway** again and enter your Mac password
   (or use Touch ID).

You only do this once. If the **Open Anyway** button is missing, repeat step 3 and then go
straight back to Privacy & Security (the button shows for about an hour after step 3).

When you choose folders, macOS may ask **"Call Transcriber would like to access files in your
Documents folder"** or **"...on a network volume"**. Click **Allow**.

### 3. Choose the folders

1. Next to **Recordings**, click **Change...** and pick the folder where call recordings
   arrive. Recordings in its subfolders are included.
2. Next to **Transcripts**, click **Change...** and pick where transcripts should go.
   It must be a different folder, not inside the recordings folder (the app refuses that).

### 4. Press Start

Click **Start**. The status changes to **Running**. The app first transcribes every recording
that has no transcript yet (oldest first), then checks for new recordings about every 30
seconds.

The window shows:

| Item | Meaning |
|---|---|
| **Now** | The recording being transcribed. |
| **Waiting** | Recordings still to do and, while running, roughly how long they will take (for example *23,970 (about 26 hours left)*). The estimate appears after the first few recordings and improves as it goes. |
| **Done today** | Transcripts written today. |
| **Failed** | Recordings that could not be transcribed. Click **Show** to see each file and the reason. |

A recording is only picked up once it has stopped changing for 10 seconds, so files still
being copied or recorded are left alone until they are complete.

### Closing, the tray icon and quitting

Closing the window does **not** stop the app. It keeps working in the background, with an icon
in the **system tray** next to the clock (Windows; you may need to click the **^** arrow to see
it) or in the **menu bar** at the top of the screen (Mac). Click the icon for **Open**,
**Start/Stop** and **Quit**.

- **Stop** takes effect at once. A recording that was half done is started again from
  the beginning next time; no half-written transcript is ever left behind.
- **Quit** closes the app. If it was running, it carries on where it left off the next time
  you open it.

### Start automatically

Tick **Start automatically when the computer starts** to have the app open (hidden, in the
tray or menu bar) each time you log in. If it was running when the computer was shut down, it
starts running again by itself. On a Mac you may see a "Background Items Added" notice: that is
this setting, and it can also be managed in System Settings, General, Login Items.

While there are recordings waiting, the app stops the computer going to sleep through
inactivity. Closing a laptop lid or choosing Sleep still puts it to sleep.

### Accuracy

| Setting | Speed | Notes |
|---|---|---|
| **Fast** (default) | Quickest | Included in the installer. Choose Standard if transcripts miss too many words. |
| **Standard** | About 3 times slower than Fast | More accurate. Included in the installer. |
| **Best** | 2 to 3 times slower than Standard | Most accurate. Downloads 1.6 GB once. |

Choosing **Best** the first time asks to download it. That download is the only time the app
uses the internet; afterwards it works offline. Stop the app before changing accuracy or
folders. Changing accuracy never redoes recordings that already have a transcript: only new
ones use the new setting.

Measured on an Apple M5 MacBook, a 5-minute call takes about 13 seconds (Fast), 38 seconds
(Standard) or 99 seconds (Best). Older or Windows computers may be several times slower.

### Speed: several recordings at once

Under **Speed**, **CPU cores** is how many of the computer's cores the app uses in all. It
starts at all of them, the fastest setting; choose fewer if the computer needs to stay quick for
other work while the app runs. It can be changed at any time: while running, it applies as each
recording finishes, and nothing in progress is interrupted.

One recording does not get much faster with more cores, so the app shares the cores out over
**several recordings at once**: 1 core each with Fast, 2 each with Standard and Best (the
fastest splits measured). The line under the setting says how, for example *10 recordings at
once, 1 core each*, and **Now** shows the recordings in progress, for
example *call-0412.wav and 4 more*. Best uses much more memory, so on computers with less memory
it runs fewer recordings at once.

To find the fastest setting for your computer, click **Check speed...**, then **Start check**. It
times a 1-minute sample call at a few core counts, each split into recordings at once the same
way, which takes a few minutes. If the app is running, transcribing pauses during the check (the
window says so) and carries on by itself afterwards; recordings that were in progress are
started again. The fastest row is marked and selected: click **Use this**. If you change
Accuracy, check the speed again.

### What a transcript looks like

One `.txt` file per recording, with the same name, in the same subfolder layout under the
transcripts folder (`Team A/call-0412.wav` becomes `Team A/call-0412.txt`):

```
Recording: Team A/call-0412.wav
Length: 05:00
Transcribed: 2026-11-28 09:31:12
Model: base.en

[00:00] Good afternoon, you are through to Northfield Home Insurance.
[00:06] Can I start by taking your policy number please?
```

### All transcripts in one file

The top of the transcripts folder also has **All transcripts.txt** and **All transcripts.pdf**,
with every transcript in one place, oldest first.

- The text file gets each new transcript the moment it is written. Transcripts made before this
  feature existed are added the first time the app runs.
- The PDF is remade from the text file when the app has nothing left to do, and every 10
  minutes while it is busy, so it can be up to 10 minutes behind during a long catch-up.
- On Windows, a PDF that is open in a PDF reader cannot be replaced: it is updated after the
  reader is closed.
- If either file is deleted, the app makes it again from all the transcripts.

There are no speaker labels in this version. Supported recordings: `.wav`, `.mp3`, `.m4a`,
`.ogg`, `.flac`.

If two recordings in one folder share a name (`call.wav` and `call.mp3`), the first one gets
`call.txt` and the other gets `call.mp3.txt`, so neither is skipped.

### Failed recordings

A recording that is damaged, empty or unreadable is added to the **Failed** list with the
reason, and the app moves on. It is not retried unless the file changes (for example, a fresh
copy is saved over it). The list is kept when the app restarts.

### Important: one computer per folder

Only **one computer** should transcribe a given recordings folder. Two computers working on
the same folder could transcribe the same calls twice.

### If something goes wrong

The app keeps a log file. Send it to your IT contact:

- Windows: `%LOCALAPPDATA%\Call Transcriber\logs\call-transcriber.log`
  (paste that into the File Explorer address bar)
- Mac: `~/Library/Application Support/Call Transcriber/logs/call-transcriber.log`
  (in Finder: **Go** menu, **Go to Folder...**, paste the path)

If a network folder becomes unavailable, the app shows a yellow message and keeps trying; it
carries on by itself once the folder is back.

### Uninstall

- Windows: **Settings**, **Apps**, **Installed apps**, **Call Transcriber**, **Uninstall**.
- Mac: Quit it from the menu bar icon, then drag **Call Transcriber** from Applications to the
  Bin. Delete `~/Library/LaunchAgents/com.calltranscriber.app.plist` if "Start automatically"
  was ticked.

Your transcripts are never deleted.

---

## For the maintainer

### How it is built

- Python 3.12, [faster-whisper](https://github.com/SYSTRAN/faster-whisper) 1.2.1 on CPU
  (`compute_type="int8"`, `language="en"`, `beam_size=5`, `vad_filter=True`; each engine's
  `cpu_threads` comes from the split described below).
  The engine runs in a child process, loaded once per Start; Stop and Quit end that process, so
  they take effect at once even in the middle of a long call, and a crash inside the audio
  decoder only fails that one file.
- `src/call_transcriber/core/`: plain Python, no Qt (a test enforces this): scanning,
  readiness check, skip-if-done, transcript writing, the Failed list, model downloads,
  keep-awake, start at login, the self-test, and the worker thread (`service.py`).
- Several recordings at once: `core/parallel.py` splits the chosen cores (`cpu_threads`, the total;
  default all) into engines of `PER_RECORDING` threads each (1 for Fast, 2 for Standard and Best,
  measured; see the module), capped so the engines' models fit in half the computer's memory. `core/service.py` keeps one thread for all bookkeeping and gives
  work to the engine processes, which run side by side (`SubprocessTranscriber.begin` / `poll` /
  `cancel`). A change while running adds or retires engines and reloads them with the new thread
  count between recordings; Stop ends every engine at once.
- `src/call_transcriber/core/speedcheck.py`: "Check speed" times a bundled 60-second call
  (`resources/speedcheck/call-60s.flac`) at a few core counts, each split into engines the same
  way, all transcribing together, and recommends the fastest. The chosen value and every measured
  time are saved per user (`cpu_threads`, `speed_results`). A check while running stops the
  worker, measures, then starts it again.
- `src/call_transcriber/core/combined.py`: `All transcripts.txt` (appended after each save,
  backfilled from existing transcripts on each scan) and `All transcripts.pdf` (ReportLab,
  remade when idle or every 10 minutes, written to a temporary file then renamed). A recording
  whose transcript would take the combined file's name uses the alternate name instead.
- `src/call_transcriber/core/eta.py`: the time-left estimate. It divides the recent processing
  time by the recent bytes, per file type, and multiplies that by the bytes still waiting (file
  sizes come from the scan, so no file is opened to estimate).
- `src/call_transcriber/gui/`: a thin PySide6 layer (window, tray / menu bar, single instance).
- `packaging/`: PyInstaller spec, Inno Setup script, dmg script, model fetch, licence collection.
- `.github/workflows/build.yml`: builds both installers, self-tests them, uploads them.

Per-user data (settings, Failed list, Done-today count, downloaded models, log) lives in
`%LOCALAPPDATA%\Call Transcriber` or `~/Library/Application Support/Call Transcriber`.
Setting `CALL_TRANSCRIBER_HOME` points the app at another folder (useful for testing).

### Develop and test on a Mac

```sh
uv venv --python 3.12 .venv && source .venv/bin/activate
uv pip install -r requirements.lock && uv pip install --no-deps -e .
python packaging/fetch_model.py          # base.en and small.en into build/models, checksum verified
python -m pytest                         # unit, GUI and integration tests
python -m call_transcriber               # run the app from source
```

The integration tests speak test calls with macOS `say`, convert them to 8 kHz mono with
`afconvert`, transcribe them with the real model and check the words; they are skipped where
`say` is not available.

### Build the Mac app and dmg locally

```sh
python packaging/collect_licenses.py
pyinstaller packaging/call_transcriber.spec --noconfirm --distpath dist --workpath build/pyinstaller
sh packaging/macos/make_dmg.sh
"dist/Call Transcriber.app/Contents/MacOS/Call Transcriber" --self-test
```

### The self-test

`--self-test` transcribes short bundled samples (one in each audio format) with each bundled
model (Fast and Standard) while all network access is blocked, checks the words, checks that a corrupt file lands
in the Failed list, and exits 0 on success. The report is printed and saved to
`logs/self-test.txt` in the app data folder. CI runs it on the app inside the dmg and on the
Windows app after a silent install. On a staff PC it can be run as:

```
"%LOCALAPPDATA%\Programs\Call Transcriber\CallTranscriber.exe" --self-test
```

### Releasing

1. Change `__version__` in `src/call_transcriber/__init__.py`.
2. Commit, tag `vX.Y.Z` and push the tag. CI builds both installers and self-tests them.
3. Download the two artifacts from the workflow run (kept for 14 days; each arrives as a zip),
   unzip, and put the `.exe` and `.dmg` where staff collect them.

The Windows installer installs per user, so upgrades are just running the new installer
(it closes a running copy first).

### Updating dependencies

All versions are pinned in `requirements.lock`. To update, edit `pyproject.toml` if needed,
then:

```sh
uv pip compile pyproject.toml --extra dev --universal --python-version 3.12 -o requirements.lock
```

Then run the tests and the self-test. Note: **PyAV must stay below 19**: PyAV 19 removed an
argument that faster-whisper 1.2.1 passes, and every file would fail to decode.

Model files are pinned to exact Hugging Face revisions with SHA-256 checksums in
`src/call_transcriber/core/models.py`.

### Licences

Every component allows free internal commercial use. The full licence texts are shipped
inside the app in the `licenses` folder (`packaging/collect_licenses.py`).

| Component | Version | Licence |
|---|---|---|
| faster-whisper | 1.2.1 | MIT |
| ctranslate2 | 4.9.1 | MIT |
| Whisper models (small.en, base.en, large-v3-turbo) | pinned | MIT |
| PyAV (av) | 18.1.1 | BSD-3-Clause |
| FFmpeg libraries inside PyAV | bundled | LGPL v3 or later, linked with libx264 / libx265 (GPL v2 or later); see note |
| onnxruntime | 1.32.0 | MIT |
| PySide6-Essentials, shiboken6 (Qt) | 6.12.0 | LGPL v3 (used as unmodified, separately replaceable libraries) |
| numpy | 2.5.5 | BSD-3-Clause and permissive |
| tokenizers | 0.23.3 | Apache-2.0 |
| huggingface_hub, hf-xet | 2.5.0, 1.8.0 | Apache-2.0 |
| flatbuffers | 25.12.19 | Apache-2.0 |
| protobuf | 7.36.2 | BSD-3-Clause |
| httpx2, httpcore2, h11, anyio, idna, click, fsspec, filelock | various | BSD-3-Clause / MIT |
| PyYAML, truststore | 6.0.4, 0.10.5 | MIT |
| reportlab (makes the combined PDF) | 5.1.2 | BSD |
| pillow, charset-normalizer (used by reportlab) | 13.0.0, 3.5.3 | MIT-CMU (HPND), MIT |
| tqdm | 4.70.1 | MPL-2.0 and MIT |
| packaging, typing_extensions | 26.4, 4.16.0 | Apache-2.0 or BSD-2-Clause, PSF-2.0 |
| Python | 3.12 | PSF licence |
| PyInstaller (build tool; its bootloader ships in the app) | 6.22.3 | GPL v2 with an exception allowing any use of built apps |
| Inno Setup (build tool) | 6 | Inno Setup licence: free, including commercial use |

Note on FFmpeg: GPL and LGPL allow free commercial use, including inside a company. Their
conditions (offering the source code, keeping licence notices) only apply when the app is
given to another organisation. If that ever happens, include the `licenses` folder and point
to the sources listed in `licenses/MODELS-AND-FFMPEG.txt`.

### Known limits of this version

Out of scope: speaker labels, splitting stereo channels, keyword checks, redaction, several
computers on one folder, auto-update, code signing, GPU, languages other than English.
Accuracy was checked only on synthetic speech; real calls should be spot-checked before
relying on the output.
