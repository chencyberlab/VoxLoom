# AGENTS.md: how to work on VoxLoom

This is the single source of truth for every coding agent (Codex, Claude, others) and human contributor. Read it before changing anything. If you change how VoxLoom is built, tested, stored or released, update this file in the same change. `CLAUDE.md` only points here.

## What VoxLoom is

A private Linux desktop app (Ubuntu 24.04, x86_64) that records microphone and/or system audio, transcribes it after each recording, and offers keyword search over the transcripts and on-demand summaries. Everything runs on the user's own CPU; nothing is sent anywhere.

- **Desktop shell:** Tauri 2 hosting a React/TypeScript UI in the system WebKitGTK.
- **Rust host** (`src-tauri/src`): capture, SQLite library, job queue, worker supervision.
- **Python worker** (`worker/engine.py`): one fresh process per job. It drives:
  - `whisper-cli` (whisper.cpp v1.9.5) for Standard transcripts
  - `transcribe-cli` (transcribe.cpp v0.4.1) for Accurate transcripts, with Parakeet TDT 0.6B v2
  - `llama-completion` (llama.cpp v0.6.0, patched) for summaries

  So there are two kinds of model: transcription (one of the two) and an optional summary model. Search needs none: it reads the transcripts' own words through SQLite FTS5 (`search.rs`). 0.3.0 removed the EmbeddingGemma search model and its LiteRT runtime; meaning-based search added a 485 MB download, a Python venv and an indexing pass after every transcript for little gain on calls, where people look for names and words that were said.
- **Target hardware:** ordinary business laptops with 4–8 CPU cores and 16 GB RAM, no GPU. Measure CPU and latency on that class of machine before making anything heavier.
- **Windows 11 (x64)** is being added on the same codebase, not a fork; see `docs/WINDOWS.md` for status and plan. The Windows package bundles every runtime (its own embeddable Python, FFmpeg, the engines) so users install nothing else; only models download, through first-run setup. Linux behaviour must not change while this happens.

## Ground rules (do not break these)

1. **Losing transcript content is unacceptable.** See "Transcription invariants" below. A transcript that is late or has extra words is acceptable; a missing one is not.
2. **Local only.** The app makes no network requests at runtime, except when the user clicks for one:
   - Model downloads happen only after the user clicks Download in setup (`worker/provision.py`).
   - Settings → Updates → Check for updates asks GitHub's latest-release API for this repository once per click (`worker/updates.py`). The request carries only the app version. It never runs at startup or in the background, and it never downloads or installs anything: "Get VoxLoom X" opens the release page in the browser.
   - No telemetry, CDN, fonts, update plugins or automatic update checks.
   - `scripts/privacy-check.py` (part of `npm run check`) enforces this: only those two modules may use the network, and `updates.py` may name no other address.
3. **Private data stays out of command lines and logs.** Transcript text, audio and file names are never put on a command line, in a shell string or in routine logs. Pass them through files or stdin. This is why Whisper gets no `--prompt`.
4. **Models are never in Git or the package.** `models/manifest.json` pins repository, revision, size and SHA-256 for each model. Downloads verify hashes before use.
5. **Summaries run only when the user asks.** Recording and import never trigger one. A summary is added below the recording's notes and never replaces what the person wrote.
6. **Recording comes first.** Nothing heavy runs while a recording is open, paused included; each recording is transcribed after Stop. Only one heavy job runs at a time, and transcription outranks summaries. Each worker exits when its job ends; no model stays loaded.
7. **Several agents share this checkout.**
   - Run `git status` before you start.
   - Never delete build caches (`.runtimes/`, `src-tauri/target/`, `.toolchain/`, `.local-data/`) or `release/` contents without saying so to the user.
   - Do not commit unless the user asks.
8. **Never commit or package private recordings or transcripts.** If you analyse the user's real recordings, copy them to a temporary folder and delete the copies when done.

## Repository map

| Path | What it is |
|---|---|
| `src/` | React UI. `App.tsx` holds most of it; `api.ts` sends every call through one Tauri command, `dispatch(action, payload)`, except `mediaBytes`, which gets a track's playback file as raw bytes (`playback_bytes` in `main.rs`). `NotesEditor.tsx` edits and saves a recording's notes; `MeetingNotes.tsx` renders and copies them. |
| `src-tauri/src/service.rs` | All `dispatch` actions, the job queue (`tick`), worker launch (`run_worker`), result ingestion and the scheduler that holds every job while a recording is open. |
| `src-tauri/src/audio.rs` | Capture sessions, 30-second FLAC segment bookkeeping (`sNNNN-mic-NNNNNN.flac`, `sNNNN-system-NNNNNN.flac`), durations and export. The platform backends find devices, start capture and end it: `audio/pulse.rs` (Linux: FFmpeg reads Pulse/PipeWire) and `audio/wasapi.rs` (Windows: WASAPI microphones and output loopback, fed to FFmpeg on stdin through `audio/pcm.rs`, which keeps the sources on one clock and writes silence where a source heard nothing). |
| `src-tauri/src/process.rs`, `src-tauri/src/platform.rs` | Everything else that differs by OS. `process`: build commands (`command` supervised, `hidden` for quick probes, `python` adds UTF-8 mode on Windows), `spawn` children `kill_tree` may have to end, `finished` once one has been waited for, and `contain_children` (Windows: the app's own kill-on-close Job Object, so a crash still ends every worker and engine). `platform`: data folders, private permissions, free disk space, CPU features, executable names, bundled tools on PATH, PATH lookup, and `prefer_x11` (Linux Wayland sessions run through XWayland, for the floating recorder). |
| `src-tauri/src/db.rs`, `src-tauri/migrations/` | SQLite (WAL, FTS5). Migrations are idempotent SQL files applied in order on every open. |
| `src-tauri/src/search.rs` | Keyword search: every word must appear, `*` any letters, `?` one letter, "quotes" for a phrase; case and accents ignored, exactly as far as the index (`unicode61`) folds them: `fold` must never fold a letter the index keeps (ø ł đ have no accent to remove), or words with it are never found (issue #18; `every_folded_letter_is_found_both_ways`). FTS5 narrows the rows, `find` decides and returns each match's place (UTF-16 offsets) for the page to highlight. Newest recording first, at most 100 moments (`more` says if others matched). |
| `src-tauri/tests/` | Integration tests. The real-engine and real-capture tests are `#[ignore]`d and opt-in. |
| `worker/engine.py` | Transcription, summaries, Q&A. Uses only the Python standard library. |
| `worker/provision.py` | Model download/import with hash checks. |
| `worker/updates.py` | Check for updates: one request to GitHub's latest published release, compared with the running version. The host opens only `release_page(version)` in the browser (`platform::open_in_browser`). |
| `models/manifest.json` | Pinned model sources. Changes must keep the SHA-256 and revision pinning. |
| `VERSION` | The app version, the only place to change it. `scripts/version.py set X.Y.Z` writes the copies npm and Cargo need; the UI reads `VERSION`, `tauri.conf.json` reads `package.json`. |
| `scripts/` | Build, run and test tools (listed below). |
| `tests/` | Python unit tests (`test_worker.py`, `test_notes.py`) and Playwright UI tests (`tests/ui`). |
| `docs/` | `ARCHITECTURE.md` (how it works), `TESTING.md` (what was verified, with numbers), `IMPLEMENTATION.md` (per-version log), `PERFORMANCE.md`, `MODEL_SOURCES.md`, `WINDOWS.md` (Windows port status and plan), `reports/` (JSON measurement reports). |
| `.github/workflows/ci.yml` | Every push that changes more than documentation (`*.md`, `docs/`): Windows and Linux run the fast checks; Windows also checks the bundled runtime, the Job Objects, a debug build and its launch; a Windows real-engine job runs the whole import-to-delete workflow with cached pinned models, and transcribes a recording's 30-second files the way Stop does, stopped after one chunk and resumed (`scripts/transcribe-recording.py`). Pull requests run it only from forks (this repository's branches are checked by their pushes). |
| `.github/workflows/windows-runtime.yml` | Shared by CI and Apps: cross-builds the Windows runtime on Linux, caches it until its recipe changes, and makes the speech fixtures when asked. |
| `src-tauri/tauri.windows.conf.json`, `src-tauri/windows/` | Windows packaging: the NSIS installer (per-user `%LOCALAPPDATA%\Programs\VoxLoom` or per-machine `C:\Program Files\VoxLoom`, chosen at install) and what it bundles. `hooks.nsh` makes the uninstaller remove everything VoxLoom put on the computer except the user's recordings and library, which go only when asked, and makes an upgrade remove nothing (a newer installer runs the old uninstaller in place, `_?=`, which every real uninstall never does); `English.nsh` is Tauri's English text with VoxLoom's wording for that choice. |
| `.github/workflows/apps.yml`, `scripts/package-windows-preview.py`, `scripts/installer-smoke-windows.py` | Apps: builds the Linux `.deb`, the Windows installer and the Windows preview zip (runs without installing) from main, launches each, installs and uninstalls the Windows installer in both modes checking nothing is left behind, and attaches them to a draft GitHub release for the version. Runs only when a push to main changes `VERSION` or this recipe, or from Actions → Apps → Run workflow. |
| `scripts/build-windows-runtime.sh` | Cross-builds on Linux everything the Windows package bundles, from pinned sources with SHA-256: the engines (same pins as `setup-runtimes.sh`), a minimal LGPL FFmpeg, and the embeddable CPython package as it ships (nothing is installed into it). `scripts/windows-runtime-smoke.py` checks the result on Windows. |

## Where things are stored

| Location | Contents | In Git? |
|---|---|---|
| `~/.local/share/voxloom/` (`VOXLOOM_DATA_DIR`) | Installed app's library: `library.db`, `recordings/<id>/`, `models/`. Private (0700). Before 0.3.0 it also held `runtimes/inference`, the search model's venv, which nothing uses now. | Never |
| `~/.cache/voxloom/` (`VOXLOOM_CACHE_DIR`) | Temporary job folders, the last inference metrics and `verified-models.json` (size, mtime and pinned hash of each model that passed its SHA-256 check, so workers do not re-hash unchanged files). | Never |
| `%LOCALAPPDATA%\org.voxloom.desktop\` and `…\cache\` | The same library and cache on Windows. Local, not Roaming (Roaming can sync to a server on company networks), and not the per-user program folder `%LOCALAPPDATA%\Programs\VoxLoom`. The WebView2 profile (`EBWebView`) lives here too. The uninstaller always deletes `models`, `cache` and `EBWebView`; the library and recordings only if the user ticks "Also delete my recordings, transcripts and settings" (or runs `uninstall.exe /S /DELETEDATA`). Updates delete nothing. | Never |
| `.local-data/windows-runtime/` | `build-windows-runtime.sh` output: `engines/`, `python/`, `licenses/` (bundled software's licences and sources), `VERSIONS.txt`, and `build/` (sources and objects, reusable). | Ignored |
| `src-tauri/engines/`, `src-tauri/python/`, `src-tauri/licenses/`, `src-tauri/VERSIONS.txt` on Windows | The Windows runtime staged for debug builds (found through `resources/src-tauri/…`) and packaging. | Ignored |
| `.local-data/` | This checkout's own library, models and compiled engines (`.local-data/runtimes/{whisper,llama,transcribe}{,-generic}/bin`). Used by `run-local.sh` and `build-app.sh`, so development never touches the installed app's data. | Ignored |
| `.toolchain/` | Private Rust (`rustup`, `cargo`) and, if needed, Node (`node/`). Created by `build-app.sh`. | Ignored |
| `.runtimes/` | Older layout for engine builds (`whisper-build/bin`, `llama-build/bin`, `generic/`). Still accepted by `desktop.sh`. | Ignored |
| `src-tauri/engines/` | Engines staged by `desktop.sh` just before packaging. | Ignored |
| `src-tauri/target/` | Cargo build output; the package lands in `target/release/bundle/deb/`. | Ignored |
| `dist/` | Built UI (`npm run build`). | Ignored |
| `release/` | Hand-off artifacts: `voxloom_<version>_amd64.deb` plus `VoxLoom-<version>/` (the extracted package with `voxloom` symlink and `START HERE.txt`). Keep the previous version until the user says otherwise. | Ignored |
| `/tmp/voxloom-*.wav` | Synthetic speech fixtures from `scripts/make-fixtures.sh`. | No |

Audio, video, Word/SRT exports, models and databases match `.gitignore` patterns (`*.flac`, `*.wav`, `*.m4a`, `*.mp4`, `*.docx`, `*.srt`, `*.bin`, `*.gguf`, `*.litertlm`, `*.db*`, and the other formats import accepts). Never force-add them.

## Set up a development machine

Easiest: `bash scripts/build-app.sh --install-deps`. It installs missing Ubuntu packages (with sudo), private Node/Rust, the npm dependencies and the compiled engines, then builds the package.

Node is only a build tool; nothing in the app runs on it. CI and the private copy use Node 24 LTS (`build-app.sh` pins version and SHA-256); a system Node 22 still works until its support ends in April 2027. npm 11 (Node 24) runs a dependency's install script only if `allowScripts` in `package.json` allows it. None is allowed: esbuild works from its platform package without its own. Allow a new one only with a reason.

Manual equivalent:

```bash
sudo apt-get install -y --no-install-recommends build-essential cmake pkg-config curl \
  libwebkit2gtk-4.1-dev libgtk-3-dev librsvg2-dev libayatana-appindicator3-dev patchelf \
  ffmpeg pulseaudio-utils python3
# Optional, for tests: espeak-ng xvfb, and Google Chrome or `npx playwright install chromium`
npm ci
VOXLOOM_DATA_DIR="$PWD/.local-data" bash scripts/setup-runtimes.sh   # compiled engines
```

For direct `cargo` commands with the private toolchain:

```bash
export RUSTUP_HOME="$PWD/.toolchain/rustup" CARGO_HOME="$PWD/.toolchain/cargo" PATH="$PWD/.toolchain/cargo/bin:$PATH"
```

`scripts/desktop.sh` does this by itself.

## Run the app from source

```bash
bash scripts/desktop.sh build --debug --no-bundle   # compile a debug app
bash scripts/run-local.sh                           # run it with .local-data/ (not your installed library)
```

Use the app's first-run "Download & set up", or `bash scripts/provision-models.sh --download --directory .local-data/models`, to get models for this checkout.

## Tests

Run the fast set before every hand-off:

```bash
npm run check                 # TypeScript + privacy rules
npm test                      # Python unit tests (unittest discover -s tests, via scripts/python.mjs)
npm run test:ui               # Playwright UI tests (PLAYWRIGHT_CHROME=/path/to/chrome to choose a browser)
cargo test --manifest-path src-tauri/Cargo.toml --no-default-features --offline
cargo clippy --manifest-path src-tauri/Cargo.toml --offline -- -D warnings
```

`cargo clippy --all-targets` currently reports `items_after_test_module` in `service.rs`, an older layout issue. The documented check is without `--all-targets`. Clippy and the desktop build need `src-tauri/engines/` to exist (empty is fine); `desktop.sh` creates it. Windows builds also need the rest of the staged runtime the installer bundles: `src-tauri/python/`, `src-tauri/licenses/` and `src-tauri/VERSIONS.txt` (empty placeholders are fine for clippy).

Windows-specific code must also compile. From Linux, with `mingw-w64` installed and `rustup target add x86_64-pc-windows-gnu`:

```bash
cargo clippy --manifest-path src-tauri/Cargo.toml --target x86_64-pc-windows-gnu -- -D warnings
```

Every push that changes more than documentation also runs `.github/workflows/ci.yml` on GitHub's Windows and Linux machines: the fast set above, plus on Windows `scripts/windows-runtime-smoke.py` (every bundled program starts, FFmpeg writes capture-style segments in a non-ASCII folder, the bundled Python runs the worker and has the standard library it needs), the Job Object tests, the capture graph through the bundled FFmpeg, device listing without audio hardware, a debug build, `scripts/native-smoke-windows.py` (launch with throwaway data, close the window, nothing left running), and the real-engine workflow test through a model folder with non-ASCII letters. GitHub's Windows machines are Windows Server with no audio devices, so recording and speed still need a real Windows 11 laptop.

For visual work, `TOUR_OUT=/tmp/voxloom-tour npx playwright test tour` captures every page in light and dark with sample data (skipped otherwise).

Real-engine checks are opt-in. They need models and fixtures, and they never download anything. Point `--models` at an existing models folder; `~/.local/share/voxloom/models` is fine read-only.

| Check | Command |
|---|---|
| Speech fixtures | `bash scripts/make-fixtures.sh` |
| Transcription, sentences across 30 s file boundaries (add `--transcribe-cli <transcribe-cli>` to check Accurate too) | `python3 scripts/test-transcript-continuity.py --models <models> --whisper-cli <whisper-cli>` |
| **Transcribe a real recording exactly as the app does after Stop** (every session and source; `--stop-after N` stops it after N chunks and resumes from the checkpoint; Accurate: `--engine parakeet --model <models>/parakeet-tdt-0.6b-v2-Q6_K.gguf --transcribe-cli <transcribe-cli>`); prints coverage, speed and rows | `python3 scripts/transcribe-recording.py --recording ~/.local/share/voxloom/recordings/<id> --model <models>/ggml-base.en.bin --whisper-cli <whisper-cli> --out /tmp/rows.json` |
| Real capture through a temporary PipeWire test sink (removed afterwards; defaults unchanged) | `VOXLOOM_TEST_MODELS=<models> VOXLOOM_TEST_WHISPER_CLI=<whisper-cli> python3 scripts/test-capture.py` |
| Full import → transcribe → search → summary → export → delete | see `docs/TESTING.md`, "Real local engines and full workflow" |
| Packaged app launches, floats/expands and quits cleanly (hidden Xvfb display, throwaway data) | `xvfb-run -a python3 scripts/native-smoke.py <path>/usr/bin/voxloom` |
| The window's close button: idle quits at once, busy asks first, a close the page cannot answer yet still quits, and a hung Python check does not stop the question (throwaway data, a fake worker that sleeps) | `xvfb-run -a python3 scripts/native-close-check.py <path>/usr/bin/voxloom` |
| Engines, summaries, clipboard | `scripts/probe-engines.py`, `scripts/test-meeting-notes.py`, `scripts/test-native-notes.py` |

`<whisper-cli>` can be `.local-data/runtimes/whisper/bin/whisper-cli` or the installed `/usr/lib/voxloom/engines/whisper-cli`; `<transcribe-cli>` likewise (`.local-data/runtimes/transcribe/bin/transcribe-cli`). The real-engine workflow test runs its Accurate pass when `VOXLOOM_TEST_TRANSCRIBE_CLI` and the Parakeet model are there.

To judge transcription quality on real audio, compare against a stronger reference transcript (e.g. large-v3-turbo over the whole file). Report word error rate and runs of missing words, not impressions. Record the numbers in `docs/TESTING.md`.

## Build and release

```bash
bash scripts/build-app.sh            # add --check to run the fast tests first
```

The Windows runtime is built on Linux (mingw-w64, cmake, make, nasm, python3) and needs github.com, ffmpeg.org and python.org: `bash scripts/build-windows-runtime.sh [--parts engines,ffmpeg,python] [output]`. The first full build takes about 20 minutes; CI caches it. With it staged in `src-tauri/`, `npx tauri build` on Windows makes the installer (`src-tauri/target/release/bundle/nsis/VoxLoom_<version>_x64-setup.exe`); `scripts/package-windows-preview.py` then makes the zip from the same build. Installing and uninstalling is described in `docs/WINDOWS.md`.

GitHub builds the apps too. The Apps workflow (`.github/workflows/apps.yml`) runs when a push to main changes `VERSION`, or from Actions → Apps → Run workflow. Branches never build apps. It makes `voxloom_<version>_amd64.deb` with `build-app.sh`, `VoxLoom-<version>-windows-x64-setup.exe` with `npx tauri build`, and `VoxLoom-<version>-windows-x64-preview.zip` with `scripts/package-windows-preview.py`, and runs each one's launch check. `scripts/installer-smoke-windows.py` installs the setup per user and per machine, launches the installed app, uninstalls it (keeping recordings, then with `/DELETEDATA`) and fails if anything is left behind; it also writes `VoxLoom-<version>-windows-x64-programs-SHA256.txt`, every program file the installer puts down with its SHA-256, for IT allow-listing. On main it attaches all of them, with their SHA-256, to a draft release `v<version>`. A draft is visible only to people with access to the repository; publishing it is a person's decision, and the workflow never changes a published release. So releasing is: bump the version, push to main, check the draft, publish.

The script checks system packages, installs private Node/Rust when needed, runs `npm ci`, and compiles the engines once into `.local-data/runtimes`. It then runs `desktop.sh build --bundles deb` and copies the `.deb` plus the run-in-place folder into `release/`. Use `--release-dir DIR` to build somewhere else, for example while the user is installing the current release. The first build spends most of its time compiling the engines; it took about 9 minutes in total on a 4-core laptop. `VOXLOOM_BUILD_JOBS` limits the number of parallel compile jobs, which defaults to all cores. Later builds reuse the engines and take 1–2 minutes.

When releasing a new version:

1. Bump the version: `python3 scripts/version.py set X.Y.Z`. It writes `VERSION` and the copies in `package.json`, `package-lock.json` (root entries), `src-tauri/Cargo.toml` and the `voxloom` entry of `src-tauri/Cargo.lock`. `npm run check` and `build-app.sh` fail if any copy differs from `VERSION`. Never edit those copies by hand.
2. Run the fast tests and the real checks relevant to the change.
3. Build, then run the native smoke test on `release/VoxLoom-<version>/usr/bin/voxloom`. Or merge to main and let the Apps workflow build both apps and run their launch checks; the draft release then holds the files and SHA-256.
4. Add a version section to `docs/IMPLEMENTATION.md` (implemented / verified / limitations / release result / next) and to `docs/TESTING.md` (with measured numbers). Update `README.md` paths and user-visible behaviour.
5. Tell the user the install command (`sudo apt install ./release/voxloom_<version>_amd64.deb`) and the SHA-256. Upgrades keep the user's recordings, models and settings.

## Transcription invariants

A recording is transcribed once, after Stop. Standard (Whisper, `whisper_pieces`) and Accurate (Parakeet, `parakeet_pieces`, which groups its word times into Whisper-style pieces) go through the same chunks and safety nets, so every rule below holds for both; `speech_pieces` picks the engine the request names. 0.1.22 removed live transcription: running Whisper beside the recording made laptops loud (the fan reached the microphone) and slowed calls, and cuts made at the edge of a file still being written misheard more than a pass over the finished recording. The path: Stop (`finish_capture`) → one `transcribe` job → `request("transcribe")` → `engine.py::transcribe` over every track of the recording. Imports and the Transcribe button use the same job. Rules:

- **Nothing runs while a recording is open, paused included.** `tick` only registers closed segments, then returns; `run_worker` refuses; starting a recording stops a running worker and its job waits. Pause queues nothing. Never schedule work during capture again without the user's agreement.

- **Every millisecond belongs to exactly one chunk.** Chunks never overlap and never leave gaps. Each chunk is at most 28 s, one Whisper window.
- **Cuts happen only inside pauses** found by `plan_chunk`. Pauses are speech-band (250–3800 Hz) levels relative to an adaptive noise floor (`noise_floor`). Never use a fixed dB threshold: real microphones sit around −32 dBFS and system audio around −55 dBFS. Only nonstop speech longer than a window is cut, at its quietest moment.
- **Never skip audio on a doubtful estimate.** Skip only digital silence, or audio with clear voice/pause contrast (`has_contrast`) and no voiced frames. Without contrast (music bed, nonstop talk), transcribe everything.
- **Never drop Whisper text because of timestamps.** Timestamps only place rows on the timeline.
- **Whisper can silently skip trailing speech** ("single timestamp ending"). `transcribe_chunk` re-decodes voiced stretches that returned no words. Keep that safety net.
- **Whisper stretches a segment over a music bed** and skips the speech after the music (`stretched`). When a cut has no pause near it and the chunk's last segment runs to its end at under 8 characters a second, `transcribe` keeps that segment, ends the chunk where its words must have ended (18 characters a second), and decodes the rest again with the following audio. Words heard twice at that join are dropped with `drop_repeated_start`. Committed chunks still never overlap.
- **Rows are sentences.** An unfinished sentence is carried in the checkpoint and finished by the next chunk, or flushed after silence, at 300 characters / 30 s, or at the end of the stream.
- **Checkpoints are atomic.** Coverage (`covered_ms`), rows and carry state commit in one transaction. The state is stored as JSON in `asr_progress.overlap_text`; the column name is historical.
- **A pass stopped half-way resumes exactly there.** A new recording, Quit or a crash ends a pass between checkpoints; the job runs again from `asr_progress`, and so does Retry. Only Transcribe (`enqueue` with `restart`) starts over, and only when its job starts: `restart_jobs` marks the job, and `Db::start_over` clears unedited rows and the checkpoint under the lock that marks it running, before `request()` reads the checkpoint. A Transcribe cancelled before it starts leaves the transcript as it was. The user's edited rows always stay.
- **Capture writes each FLAC frame as it is encoded** (`-segment_format_options flush_packets=1` in the audio backends), so a crash loses at most the frame being written. Start-up registers the files of an interrupted recording and queues its transcription if any file is unread or a sentence unfinished (`recover_tracks`); the recording's length is restored from the files as the pass measures them (`ingest`, `track_duration`), and it becomes `ready` when a transcription completes with no file left unread (`tick`). One that is already whole at start-up (every file read, no unfinished sentence, at least one file), as 0.1.23 left it, becomes `ready` there without a new pass. It also queues one for a finished recording whose pass began (a checkpoint exists) but never completed and that has no pending, running, failed or cancelled transcription: the 0.1.22 upgrade removed failed live passes, the user's only way back to those words.
- **A capture segment FFmpeg cannot open holds no audio.** A crash inside the first fraction of a second of a new segment leaves a file with no complete frame; a file with one complete frame decodes however it was cut. `stored_length` counts such a segment as empty so the pass over the earlier segments still runs, and never caches that 0. Because that 0 is never cached, every job that measures a recording's files must use the cached length or `stored_length`, never `duration` directly (search indexing did before 0.3.0, and failed on every retry). Imported files that cannot be read still fail loudly.
- **A transcription is never turned away** by the eight-job queue cap, and a recording has at most one queued.
- **Before claiming a transcription improvement,** run the unit tests (`Transcription` in `tests/test_worker.py`), the continuity script and `scripts/transcribe-recording.py` on a real recording.

Summary style: Settings → Summary style (`summary_style`: `counselling` (default), `service`, `meeting`, `custom` with `summary_prompt`, at most 2,000 characters). The prompts live in `engine.py::STYLES`; the Meeting prompt is the pre-0.1.7 text, except that since 0.3.10 its word limit, like every style's, follows the transcript's length (`note_words`: 300 words for a 20-minute call, up to 700 at about an hour), and every style is asked to cover the end as well as the start and keep names, numbers, dates and places (`COVERAGE`). Custom instructions are wrapped in the same safety rules and reach the worker in the request file, never on a command line. Under the box, "How to write instructions, with examples" gives three tips and three examples (`promptExamples` in `App.tsx`) that fill the box with one click; they ask only for what to include and how to organise it, since `note_style` already keeps notes to what was said, without timestamps, under 400 words (more for a recording longer than about half an hour). Saved notes mark section titles with `## `; `notes.py::heading_text` also reads older plain titles. The final summarising pass also returns a title, which replaces only the default name "Untitled recording".

Notes: one document per recording (`meetings.notes`). The person types it in the studio while recording and on the recording's Notes tab; `NotesEditor` saves a moment after typing stops, on leaving the field, and before Summarise (`flush`). A summary is appended by `ingest` under the title `# Summary` (`SUMMARY_TITLE`), never in place of anything, and nothing is trimmed, so each save sends `notes_base` (the notes it started from) and `update` keeps whatever was added after that text below the edit. The summary prompt gets the person's own notes as a NOTES block (`notes.py::own_notes`: the notes without `# Summary` sections, at most 1,500 characters) that steers the topics; nothing that is only in the notes may be stated as said, and the transcript wins where they disagree. The renderer cleans recording times only inside `# Summary` sections; typed lines are shown as typed. The `summary` column is unused since 0.1.23: migration 004 moved finished summaries into the notes and left unfinished drafts where they were.

Transcription model choice: first-run setup (and Settings → Model setup) and Settings → Transcription (`transcription_profile`: `standard` = Whisper `ggml-base.en.bin`, `accurate` = optional Parakeet `parakeet-tdt-0.6b-v2-Q6_K.gguf`, run by `transcribe-cli`, since 0.1.25; it was Whisper `ggml-small.en-q8_0.bin` before, now listed under `retired` so Settings can remove it). Setup installs only the chosen model, since 0.1.30: Standard (`whisper`, the low-memory choice) or Accurate (`parakeet`), never both, and the choice is saved only once its model is installed. Either one alone is a complete setup (the start-up check and the studio ask for either, `canTranscribe` in `App.tsx`), so UI text never assumes Standard is installed: removing a model says which one keeps transcribing (`removeEffects`), and an empty transcript names the model that will run (`transcriberName`). A setup request without `transcription_profile` keeps the saved choice. `Service::transcription_model` is the only place that picks the file, and the request's `asr_engine` follows from it; while the chosen model is not downloaded it uses the other one if that is there, so a recording is transcribed whenever either exists. Never hard-code a model filename elsewhere. Why Parakeet, and its memory (0.51 GiB private, about 1.05 GiB including the memory-mapped model, which the system can drop under pressure; never pass `--no-mmap`): docs/TESTING.md, "Parakeet TDT 0.6B v2 as a transcription model".

Tried and rejected (0.1.7): Gemma 4 E2B/E4B as the transcription model (Google AI Edge Foresight's approach, LiteRT-LM `.litertlm`, Google's ASR prompt as a system message, at most 30 s of audio per request). On the counselling recording it missed fewer words than Whisper (E2B 4, E4B 5, Whisper 6) and kept stammers, but misheard more (E2B 8.7%, E4B 7.6% WER against Accurate 5.1%), used 1.6 / 3.3 GB and 0.36 / 0.77 of real time on two threads, and gives no timestamps. With the instructions after the audio it once appended the prompt to the transcript. Through llama.cpp (`llama-mtmd-cli` + `mmproj`) it could not turn off thinking: 75-87 s per 28 s clip. See docs/TESTING.md, "Gemma 4 as a transcription model".

Tried and rejected (after 0.1.10): Moonshine Streaming Small and Medium (`moonshine-voice` 0.1.5, int8, 142 / 269 MB) as extra transcription choices, fed VoxLoom's own chunks with Moonshine's VAD off. Six recordings were scored against the videos' transcripts or large-v3-turbo. Medium was less accurate than Accurate on four of the six (noisy microphone 19.1% vs 11.5%) at the same CPU cost (0.38-0.54 of real time on two cores) and 1.0 GB. Small was slower than Standard and worse on five of the six. Both lost speech silently on difficult audio and invented words: Small wrote 20 s of speech as "♪♪♪", and the longest missing runs were 20 / 11 words against Whisper's 5. Its published speed advantage assumes Whisper re-decodes a window for every streaming update, which VoxLoom does not. See docs/TESTING.md, "Moonshine Streaming as a transcription model".

Tried and rejected (0.1.7): dropping the stretched segment and re-reading it from its start. Accurate improved, but Standard stretched it again over the whole re-read and lost the speech entirely (8 → 16 missing words).

Tried and rejected (0.1.5): DTW word timestamps (`-dtw`, needs `-nfa`) to judge skipped speech. They triggered re-reads over music beds, producing "[MUSIC PLAYING]" rows, repeated phrases and Whisper's "transcription by ESO" hallucination, which raised the word error rate from 4.7% to 8.3%. Segment-span coverage stays.

Performance reference (i7-11370H, 4 cores), one 28 s chunk:

| Model | 2 threads | 4 threads | Notes |
|---|---|---|---|
| base.en (default) | 3.6 s | 2.5 s | |
| small.en (full size) | 10.7 s | 8.8 s | About 4 points lower word error rate on a noisy mic |
| small.en q8_0 (Accurate until 0.1.24) | about 40% of real time at 2 threads | | Fastest small variant on CPU; q5_1 is slower here |
| Parakeet TDT 0.6B v2 Q6_K (Accurate since 0.1.25) | 3.2 s | | Fewer misheard words than small.en; peak 1.03-1.07 GiB, 0.51 GiB private |
| large-v3-turbo q5_0 | 35 s | 23 s | Too slow for live use |

## Database changes

Add `src-tauri/migrations/00N.sql`. Make it idempotent (`IF NOT EXISTS`) and end it with `PRAGMA user_version = N`. Include it in `Db::open` in `db.rs`, and raise the "created by a newer VoxLoom version" guard there. Never rewrite an existing migration. User libraries must upgrade in place. The one exception: 0.3.0 took the embedding tables out of `001.sql` (and `005.sql` drops them from older libraries) while VoxLoom had no users but its developer.

## Code conventions

- The UI asks for Inter but uses whatever sans font is installed (Noto Sans or DejaVu Sans on Linux, Segoe UI on Windows), so text must fit wider fonts than the browser tests' own. The sidebar is checked in DejaVu Sans or Verdana at 900, 1000 and 1280 px (issue #19); a nav label too long for its font ends in "…" rather than pushing out its count or the recording dot.
- Colours come only from the tokens at the top of `src/theme.css`, defined for light and dark. Keep text at 4.5:1 contrast or more, form-control borders (`--control-line`) and icons at 3:1, and no text smaller than 11 px. Check both themes with the visual tour.
- Match the surrounding code. `App.tsx` and parts of `service.rs` are deliberately dense; don't reformat files you aren't changing.
- Comments explain why (constraints, failure modes found in testing), not what.
- The worker stays standard-library Python. FFmpeg does audio work; pure Python handles small per-frame maths.
- Never hold the library (`self.db`) while an external program runs: read what it needs, drop the lock, then run it (Word and audio export; `runtime_status`'s Python check until 0.3.0). Python can take seconds to start on a laptop with antivirus, or hang, and every other call waits for the library meanwhile, the quit question included (issue #17).
- OS differences live in `process.rs`, `platform.rs` and the `audio/` backends, behind `cfg`. Start child processes with `process::command` / `hidden` / `python`, never a bare `Command::new`, so Windows gets no console windows and Linux keeps its process groups. A child that `kill_tree` may have to end starts with `process::spawn`; call `process::finished(pid)` after waiting for one that exited on its own. In the worker, start engines with `child_options()`, and give every text read or write `encoding="utf-8"` (Windows Python defaults to the ANSI code page). A worker script that imports another worker module must first put its own folder on `sys.path`: the embeddable Python bundled on Windows leaves it off.
- New dependencies, runtimes or model downloads need a clear reason and the user's agreement. Anything downloaded must be pinned (version + SHA-256).
- User-facing text is plain and short; technical detail belongs under Advanced settings.
- The app icon's source is `src-tauri/icons/icon.svg` (a rounded tile). To change it, render it at 1024 px (`rsvg-convert -w 1024`), run `npx tauri icon <png> -o <temp>`, and copy only `icon.png` and `icon.ico` into `src-tauri/icons/`.

## Cursor Cloud specific instructions

The Cloud Agent environment installs the Ubuntu packages from "Set up a development machine", plus Xvfb, X11 utilities and ImageMagick for the native launch check. It updates Rust to stable (`rust-version` is 1.85; the base image's 1.83 is too old) and runs `npm ci`. Rust lives in `/usr/local/rustup` and `/usr/local/cargo`. Login shells export `RUSTUP_HOME` and `CARGO_HOME` from `/etc/profile.d/voxloom-rust.sh`. Node 22 is also linked at `/usr/local/bin`.

Playwright uses `/opt/google/chrome/chrome`. The fast checks (`npm run check`, `npm test`, `npm run test:ui`, `cargo test --manifest-path src-tauri/Cargo.toml --no-default-features`, and `cargo clippy --manifest-path src-tauri/Cargo.toml -- -D warnings` after `mkdir -p src-tauri/engines`) do not need models.

Whisper, llama.cpp, transcribe.cpp and the model files are not installed. `scripts/desktop.sh build` stops until `scripts/setup-runtimes.sh` has compiled the engines. A debug desktop binary does not need them: `npx tauri build --debug --no-bundle`, then `xvfb-run -a python3 scripts/native-smoke.py src-tauri/target/debug/voxloom`. Do not download models unless the task is a real-engine check.

## Known gotchas

- `transcribe-cli` has no machine-readable word output: `parakeet_pieces` reads the `text:` line and the `words:` block it prints on stdout, and keeps the text as one piece if the two disagree. Before moving to a newer transcribe.cpp, run the `ParakeetPieces` unit tests against its real output and `scripts/transcribe-recording.py --engine parakeet` on a real recording.
- Playback never uses a capture segment as it is. Its FLAC frames carry their position in the whole recording and its header has no length, so WebKitGTK cannot seek in it and both webviews start its clock at that position instead of zero. The `playback` action decodes it to a WAV in `<cache>/playback/<recording>/` (only the open recording's copies are kept, and deleting the recording deletes them). WebKitGTK also refuses all media from `asset:` (GStreamer opens only the schemes WebKit knows; `WEBKIT_GST_ALLOWED_URI_PROTOCOLS` passes the first check but no GStreamer element can read `asset:`), so when `<audio>` reports `MEDIA_ERR_SRC_NOT_SUPPORTED` the UI asks the host for the bytes and plays a Blob URL (`media-src blob:`). WebView2 streams from `asset:` directly. Until the selected part can play, the button follows what it shows: Play asks the part to start when it loads (`pending`), Pause cancels, and a jump from a transcript row or search result shows Pause at once. A failed copy is reported, never replaced by the capture file. A part whose copy, bytes or element failed is remembered (`failedTrack`) and its media dropped, so Play or a jump on that part asks the host again from the copy, and Pause still cancels while it waits. Only an element that has the part loaded is seeked (`onLoadedMetadata` seeks the new part): a seek on an empty element became a start position WebKitGTK applied after play began, and playback from the Blob stalled. Playback decodes are serialised (`Service::playback` lock): choosing a part also prepares the next one, so the same part can be asked for twice at once. The browser UI tests run in Chrome and cannot show this: check playback changes in WebKitGTK.
- The floating recorder (0.2.0) is a 64×64 bubble that opens a 200×64 bar of controls on click (`BUBBLE`, `BAR` in `main.rs`; the bar's buttons fit 192 px while recording). The bubble keeps one size idle or recording, because resizing a see-through, always-on-top window shows the old picture for a frame. The app moves the window itself, never a system drag (`data-tauri-drag-region`), so a click can be told from a drag (5 px, measured on the screen since the window moves too). While a press lasts the host reads the cursor every 8 ms and keeps the window under it (`float_follow` in `main.rs`, 0.3.7): under GNOME the page stopped hearing a quick pointer once it left the bubble, and the bubble stopped part-way along the pointer's path. Presses are numbered, so an end that arrives before its start still ends it, and the end carries where the page saw the release, the window's last place, even when the host never saw the cursor move: a quick flick can be over before its first read (issue #20, 0.3.8). Where the host cannot read the cursor (Wayland reports 0, 0) the page moves the window (`float_move` with the pointer's screen position minus where it pressed); until the host answers, the page only notes the position, so one of them moves the window at a time. The pointer is captured at the press, on the element pressed (capturing on the whole bubble would take the bar's buttons' clicks): a first move can already leave the 64 px window, and its release must still end the gesture. A move with no button down never drags (0.2.1, issue #15). One move is in flight at a time, then the newest position (`sendMove`): the host runs calls side by side, so moves sent each frame could land in either order, and a flick in the Linux Apps check of 0.2.4 stopped half-way (0.2.5). The bar opens leftwards, mirrored, when it would pass the screen's right edge, closes 4 s after the pointer leaves, and Expand restores the studio centred on its screen. On Linux the bubble's place is read with `inner_position` (`float_position`): `set_position` moves the window itself, but GNOME reports its outer position with the 37 px title bar it had as the studio, and reading that back moved the bubble up each time the bar opened leftwards. GNOME also re-places the window at the studio's corner when its title bar is removed, after the app's move, so a floating recorder checks its place for 2 s and puts it back unless it was dragged or its bar opened (`TOUCHED`). Expand remembers where the bubble was and its size there (`BUBBLE_AT`, for this run of the app), and the next Floating recorder puts it back there (`platform::bubble_place`): the screen is the one that held its centre at that size, never a centre recomputed at each screen's scale, which put a bubble against the edge of a 100% screen onto its 200% neighbour (issue #19); it is kept inside that screen's work area, and if no screen holds it any more it opens at the studio's corner as before (0.3.5). `float_size`/`float_move` do nothing unless floating. Wayland lets no app keep a window on top or move it, so `platform::prefer_x11` sets `GDK_BACKEND=x11` on Wayland sessions before GTK starts (a user's own `GDK_BACKEND` wins), and `open_in_browser` removes it for the browser. `scripts/native-smoke.py` drags the bubble, flicks it with no pause between press, move and release, and clicks it and the bar by screen position: change it with the sizes. It runs with no window manager, where the app's moves always land; GNOME's behaviour above was found and checked by running GNOME Shell (`gnome-shell --x11 --replace` inside `dbus-run-session`) as the window manager of an Xvfb display (0.3.7). Give such a run its own `HOME` or `XDG_CONFIG_HOME`: otherwise it uses, and can write, the user's GNOME settings.
- Quit asks first when it would interrupt something (0.2.2): the sidebar's Quit, the floating bar's Quit and the window's close button. `requestQuit` in `App.tsx` reads `jobs` and `status` fresh, and lists in plain words what would stop and what happens to it: a recording (paused included) ends and keeps what was recorded; a running transcript carries on from its checkpoint, a summary starts again (a job interrupted by Quit goes back to pending in `tick`, and `Db::open` re-queues any left running); a question to the summary model (`answer`, a direct call, tracked by `asking`) is lost; setup is named by what it is doing (`setupStep`, from the button that started it): a model download resumes, and an import must be chosen again. "Keep VoxLoom open" has the focus, so Enter and Escape keep it. With nothing running it quits at once. A check that fails (`jobs` or `status`) still shows the question, saying it could not check. The close button goes through `Service::busy` in `main.rs`: idle, it quits at once; busy, the host emits `quit-requested` with a number and keeps the window open only if the page answers `quit_heard` with it, which the page sends once the question shows. Tauri's `emit` succeeds even when nothing listens (a page still starting, or stuck on a slow host call), so a close not answered within 3 s (`QUIT_ANSWER`) quits as before (issue #16). `scripts/native-close-check.py` checks all three in the real app. The floating bar is too small for the question, so its Quit brings back the main window first. Logging out or shutting down cannot be held, and loses no recorded audio either.
- Gemma 4 E2B mostly ignores the `<voxloom_result>` wrapper (4 of 15 summary passes used it on a 37-minute podcast) and sometimes misplaces it. The native `[end of text]` that `llama-completion` prints is the completion signal for notes; a reply cut off by its token budget (1536 for notes, 768 for answers) has none, and fails with "ran out of room". E2B ignores the word limit: the final merge of a 25-minute call wrote 727 words (925 tokens), more than the old 768 cap on every seed. The seed is fixed, so a rejected reply repeats on Retry: `generate` tries once more with a random seed. Check a summary change on a recording long enough for many passes, not only a short one. Since 0.3.10 a notes pass has a 16,384-token context and holds up to `EVIDENCE_CHARS` of transcript (about an hour of a call); longer transcripts are split into even parts and never cut (`even_parts`). Parts are sized by characters at 3.2 a token (speech measured 3.6-3.7): a part that runs over leaves the reply no room. Gemma 4's sliding-window attention keeps the larger context to about the same memory as 4,096. E2B can also end a reply before writing anything for one particular wording, at every seed and temperature (0.3.10's two coverage sentences did, on a short clip with a typed note): check a prompt change on short inputs with and without a typed note too, and keep the Windows real-engine CI job, where a console colour once hid such an empty reply.
- FFmpeg's segment muxer can leave the full recording length in a later file's FLAC header. Count decoded samples (`duration()`), and decode segmented files before seeking.
- Whisper output varies with exact chunk boundaries: the same audio cut a few milliseconds differently can gain or lose words. Compare runs, not single results.
- whisper.cpp always encodes a full 30 s window, so short chunks cost almost as much as long ones.
- Playwright uses `/opt/google/chrome/chrome` if present. Set `PLAYWRIGHT_CHROME`, or install Playwright's Chromium, on other machines.
- Never store a path inside the app's resources in Settings or the library: the Windows preview runs from wherever it was unzipped. Read the Python, Whisper and llama paths through `Service::tool`, which ignores a saved path that is gone or is in another copy's `engines` or `python` folder, and keeps the running copy's own files and custom paths. Settings sends back every value it shows, so `save_settings` changes a tool path only when it differs from what Settings showed.
- `desktop.sh build` needs the engines in `.runtimes/…` or `$VOXLOOM_DATA_DIR/runtimes/…`. A cleanup that removes them breaks packaging until `build-app.sh` (or `setup-runtimes.sh --engines-only`) rebuilds them.
