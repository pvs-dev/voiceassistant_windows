# CLAUDE.md

This file provides guidance to Claude Code (claude.ai/code) when working with code in this repository.

## Running the app

```bash
python main.py   # Run directly
```

Logs go to stdout (DEBUG level). On Windows, logs are also visible in the terminal if started from one.

## Building the installer (Windows)

```powershell
.\build_installer.ps1              # PyInstaller + Inno Setup → dist_installer\
.\build_installer.ps1 -BumpPatch   # increment APP_VERSION first
.\build_installer.ps1 -SkipBuild   # reuse dist\VoiceAssistant, recompile the installer only
```

Requires Inno Setup 6 (`winget install --id JRSoftware.InnoSetup`). The script
reads `config.APP_VERSION` and passes it in as `/DAppVersion`, so the installer
version can't drift from the app's.

**The build uses `venv\Scripts\python.exe` when it exists**, falling back to
`python` on PATH with a warning. PyInstaller bundles whatever site-packages the
interpreter it runs under can see, so building from an unrelated environment
silently inflates the payload (one build shipped `boto3` and ~400 MB of slack).
Create the venv from `requirements.txt` before building.

`installer\VoiceAssistant.iss` details that matter:
- **`AppId` is the upgrade identity — never change it.** Running a newer
  installer finds the previous install by AppId and replaces it in place.
- **No `AppMutex`, on purpose.** The app autostarts, so it is normally running
  during an upgrade, and `AppMutex` turns that into a dead end — setup stops and
  demands the user quit it from the tray (silent installs just fail, exit code 1).
  `PrepareToInstall` closes it instead.
- **How the app is closed, and why not `taskkill`.** `taskkill` without `/F` only
  messages *visible* top-level windows; every window this tray app owns is hidden,
  so it prints "SUCCESS: Sent termination signal" and does nothing (verified).
  Instead the hidden tkinter root is titled `SHUTDOWN_WINDOW_TITLE`
  (`main.py`) / `ShutdownWindow` (`.iss`) — **these two must stay in sync** — and
  setup does `FindWindowByWindowName` + `PostMessage(WM_CLOSE)`, which
  `root.protocol("WM_DELETE_WINDOW", self._shutdown)` turns into a clean exit.
  Matching on the window *class* would be wrong: Tk's class is the generic
  `TkTopLevel`, shared with every other Tk app. After 8 s it falls back to
  `taskkill /F`. The app's own single-instance mutex is unrelated to all this.
- `PrivilegesRequired=lowest` → per-user install under `%LOCALAPPDATA%\Programs`,
  no UAC. Nothing is written to the install dir at runtime (config, history,
  Piper voices all live in `%APPDATA%\voice-assistant`), so this is safe.
- User data is never touched by an upgrade; uninstall asks before removing it.
- `NextButtonClick` blocks installing into a OneDrive/Dropbox-synced folder — the
  runtime warning in `_warn_if_synced_folder` fires too late to help.
- **The .iss must stay UTF-8 *with BOM*** or Inno reads the Cyrillic
  `[CustomMessages]` as ANSI. Same for `build_installer.ps1`: Windows PowerShell
  5.1 parses BOM-less .ps1 as ANSI and chokes on the em-dashes.

Raw onedir build without the installer:

```bash
pyinstaller VoiceAssistant.spec --noconfirm   # → dist/VoiceAssistant/ (onedir)
```

`VoiceAssistant.spec` `collect_all`s the native packages (ctranslate2,
onnxruntime, piper + espeak-ng-data, onnx_asr, ruaccent, transformers, …).

**Torch is bundled deliberately.** The spec used to exclude it to save space,
which quietly disabled RUPunct — leaving "Restore punctuation" in Settings as a
switch that saved its state and did nothing. A control that lies is worse than a
missing feature, so torch stays in and `excludes` is down to `torchaudio` /
`torchvision`, which nothing imports. Because `punctuation.py` only imports torch
inside functions, `torch` is also named in `hiddenimports` rather than left to
static analysis.

Models are *not* baked in — STT weights, Piper voices and the RUAccent stress
model all download at runtime into `%APPDATA%`/the HF cache. The exe is unsigned,
so SmartScreen warns on first run.

## Tests

```bash
python -m pytest tests -q
```

`tests/` covers the two places with real logic — the gesture state machine and
the vocabulary/self-learning diff — plus a shallow UI smoke test that builds
every window in both languages. The UI test exists to catch dependency drift: a
clean rebuild once jumped customtkinter 5.2 → 6.0 and transformers 4 → 5 in one
go. The Tk root is **session-scoped on purpose** — Tk does not survive being
created and destroyed a dozen times in one process, and the fixture would start
skipping itself.

## Installing dependencies

The project uses `pip` for dependency management.

```bash
pip install -r requirements.txt
```

Key dependencies:
- `customtkinter`: Modern UI for settings.
- `pystray`: System tray integration.
- `sounddevice` & `numpy`: Audio recording.
- `edge-tts` & `miniaudio`: High-quality TTS.
- `pyperclip`: Clipboard management.
- `requests`: API communication.

## Architecture

The app is a Windows-optimized system tray application. `VoiceAssistantApp` in `main.py` is the central coordinator; it owns a state machine (`IDLE → RECORDING → TRANSCRIBING → SPEAKING → IDLE`) and wires together the modules.

### Threading model

- **Main thread**: `tkinter` event loop. All UI and state-machine updates must be dispatched here via `self._dispatch(...)` which uses a thread-safe queue and `root.after`.
- **HotkeyListener** (`hotkey.py`): Background thread polling `GetAsyncKeyState` (no low-level hook, so keys are never swallowed).
- **TrayIcon** (`tray.py`): Runs in its own background thread (managed by `pystray`).
- **Transcription worker** (`main.py`): Spawned as a daemon thread for each recording to avoid blocking the UI.
- **TTS Engine** (`tts.py`): Uses `asyncio` internally (via `edge-tts`) but wrapped in a threaded executor for the synchronous app.

### Module responsibilities

| File | Responsibility |
|------|---------------|
| `main.py` | State machine, orchestration, Win32 `SendInput` for reliable `Ctrl+V` pasting. |
| `config.py` | JSON config at `%APPDATA%/voice-assistant/config.json` + `APP_VERSION`. |
| `i18n.py` | RU/EN string table and `t()`. Widgets are rebuilt on language change, not re-labelled. |
| `hotkey.py` | Gesture engine (hold / double-tap / tap / Esc) + capture mode for the settings recorder. |
| `layout.py` | Reads the active window's keyboard layout (`GetKeyboardLayout`) and maps the LANGID to an ISO code, for `language="layout"`. |
| `hud.py` | Floating always-on-top indicator, centre-bottom of the active monitor (timer, live mic level). `WS_EX_NOACTIVATE` so it never steals focus; sizes itself from the monitor's DPI. |
| `recorder.py` | Uses `sounddevice` to capture audio into WAV files; exposes `level()`/`elapsed()` for the HUD and `discard()` for Esc. |
| `transcriber.py` | Sends WAV to Gemini or Groq Whisper via `requests`, or runs local `faster-whisper`. Applies vocabulary biasing + corrections. |
| `vocabulary.py` | User glossary + correction map with self-learning (`%APPDATA%/voice-assistant/vocabulary.json`). Fixes RU/EN code-switching (e.g. "джемини"→"Gemini") across all providers. |
| `history.py` | Last 50 dictations at `%APPDATA%/voice-assistant/history.json`. |
| `ui_history.py` | History window + the fix-and-learn dialog. |
| `tts.py` | Generates speech via `edge-tts` and plays it using `miniaudio`. |
| `tray.py` | `pystray` icon with dynamic icon states (Idle, Recording, Processing, Speaking, Paused) and the gesture cheat sheet. |
| `settings_dialog.py` | `customtkinter` settings window with sidebar navigation. |
| `onboarding.py` | Three-step first-run wizard. |
| `autostart.py` | HKCU `...\Run` registration for start-with-Windows. |

### Text insertion flow

1. Capture the active window handle (`GetForegroundWindow`) when recording
   starts — and resolve the speech language at the same moment, since the
   keyboard layout is a per-window property (see `layout.py`).
2. After transcription, remember the current clipboard and put the text on it.
3. Restore focus to the target window — and **verify it worked**. Windows
   refuses `SetForegroundWindow` from a process that doesn't already own the
   foreground; `_focus_window` retries behind `AttachThreadInput` and then polls
   `GetForegroundWindow` to confirm. If the switch never lands we do *not* send
   Ctrl+V: pasting blind is how a dictated sentence ends up in whatever chat
   happened to be focused. The text stays on the clipboard and the user is told.
4. Simulate `Ctrl+V` using Win32 `SendInput` for maximum compatibility.
5. Hand the clipboard back after `_CLIPBOARD_RESTORE_S`, but only if it still
   holds what we put there — otherwise the user has copied something since and
   restoring would undo their action. Read-aloud does the same around its
   simulated Ctrl+C.

### DPI

`main._enable_dpi_awareness()` declares PER_MONITOR_AWARE_V2 **before any window
exists**, and must stay the first thing `main()` does. Left alone, customtkinter
flips the process to PER_MONITOR the first time one of *its* windows is created
— i.e. whenever the user happens to open Settings. Awareness is process-wide and
changes what coordinates and sizes mean, so the HUD rendered differently
depending on whether Settings had been opened earlier in the session: blurry
(Windows stretching an unaware window) before, crisp and differently sized after.

Consequence: nothing is auto-scaled for us any more. `hud.py` is plain tkinter,
so it scales itself — `_active_monitor_scale()` reads `GetDpiForMonitor` and
`Hud._px()` converts the logical-pixel layout constants. Fonts use **negative**
sizes (pixels); points would be converted via Tk's scaling, which follows the
*system* DPI and is wrong on a mixed-DPI setup. Moving between monitors with
different scales rebuilds the pill, since sizes are baked in at build time.
customtkinter windows handle their own scaling and need nothing here.

### Gestures

One trigger key drives everything (`hotkey_dictate`, default `Right Ctrl`). A bare
Right Ctrl means nothing to any application, so gestures on it can't collide —
unlike the old `Right Shift + Page Down`, which extended the text selection in
the target app right before we copied it.

| Gesture | Event | Behaviour |
|---------|-------|-----------|
| hold ≥ `HOLD_MS` (180 ms) | `on_dictate_start` | start recording |
| release after a hold | `on_dictate_stop` | hold mode: transcribe. toggle mode: ignored |
| short tap | `on_tap` | fired immediately — stops playback, or ends a toggle-mode recording |
| two taps ≤ 400 ms | `on_read` | read the selection aloud |
| Esc (only while `arm_cancel(True)`) | `on_cancel` | discard the recording |

The hold threshold is what makes taps distinguishable from holds; people start
speaking ~300 ms after pressing, so the delay is imperceptible. While the trigger
is down the listener also watches `_POLLUTION_VKS` — if another key is pressed
(Right Ctrl+C), the press is not treated as a gesture at all.

`read_trigger="custom"` opts out of the double-tap in favour of `hotkey_read`.

### Config keys

Gestures/UI: `first_run_done`, `ui_language`, `theme`, `hotkey_dictate`, `dictation_mode`
(`hold`|`toggle`), `read_trigger` (`double_tap`|`custom`), `hotkey_read`, `show_hud`,
`play_sounds`, `keep_history`, `autopaste`.
Recognition: `provider` (`"gemini"`|`"groq"`|`"local"`), `gemini_api_key`, `groq_api_key`,
`local_model`, `local_device`, `local_compute_type`, `punctuate`, `language`.
Audio/misc: `audio_device`, `audio_sample_rate`, `paste_delay_ms`, `show_notifications`.
TTS: `tts_engine`, `tts_voice`, `tts_rate`, `tts_volume`, `tts_pitch`, `tts_piper_voice`,
`tts_piper_voice_en`, `tts_piper_route_en`, `tts_piper_accent`.

Settings writes them all in one `Config.update()` call rather than one disk write per widget.

### Settings IA

Sidebar navigation, not tabs: Диктовка → Словарь (nested) → Чтение вслух → Общее →
О программе. The old API/Local tab split leaked the architecture — both were the same
task with the choice between them living on one of them. Now a single Online/Offline
segmented control swaps the panel underneath, and engineering vocabulary (exact model,
device, compute type) sits behind an "Дополнительно" segment; the top level offers
Быстро / Сбалансированно / Максимум, mapped by `QUALITY_MODELS`.

### TTS (read-aloud)

Triggered by double-tapping the trigger key (or `hotkey_read` when `read_trigger="custom"`):
copies the current selection (simulated Ctrl+C), then speaks the clipboard. `TTSEngine`
(`tts.py`) is a sync producer/consumer pipeline — a background thread synthesizes chunks
into a queue while the consumer plays them via `sounddevice`, so synthesis latency is
hidden (no gaps). Text is packed into ≤700-char chunks (`_split_text`), not one-per-sentence.

Two engines, selected by `tts_engine` in Settings → Чтение вслух (Online = edge,
Offline = piper), with a live preview button using `speak_with_spec`:
- **edge** (cloud): `edge-tts` → MP3 → `miniaudio` decode. Voice/rate/volume/pitch configurable. `…MultilingualNeural` voices speak RU+EN in one voice (fixes English terms).
- **piper** (local, MIT): `piper-tts` ONNX voices cached in `%APPDATA%/voice-assistant/piper_voices` (download button + status in the tab). Language routing (`split_by_script` + `tts_piper_route_en`) reads Latin-script runs with the English voice (`tts_piper_voice_en`) and the rest with the Russian voice (`tts_piper_voice`), so English terms sound native offline.

### Whisper priming (`_PRIMERS`, `Transcriber._initial_prompt`)

`initial_prompt` is preceding *context*, not an instruction, which makes it
sharper than it looks. Two rules, both from bugs:

- **Match the target language.** A single Russian primer used to serve every
  non-English language. On `large-v3-turbo` that made Ukrainian speech come back
  **translated into Russian** ("Сьогодні гарна погода…" → "Сегодня хорошая
  погода…"). `small` resisted it, so the bug survived casual testing — reproduce
  language issues on `large-v3-turbo`, not on `small`. Languages with no primer
  get the bare glossary terms; never a sentence in another language. This also
  covers `language=None` (auto-detect), which a primer would otherwise decide.
- **Never write something a user might dictate.** Whisper treats the primer as
  already-transcribed, so matching speech is silently dropped from the output.
  The first attempted fix used "Сьогодні гарна погода, і все працює" and ate an
  entire sentence of the test audio.

The «ё» in the Russian primer is load-bearing: without one, turbo returns «е»
throughout. The old primer held that line by accident via the word "всё".

### Local provider (faster-whisper)

`provider="local"` runs offline via `faster-whisper` (CTranslate2). Model is lazily loaded and cached on the `Transcriber` instance, keyed by `(local_model, local_device, local_compute_type)`. `device="auto"` uses CUDA if available, falling back to CPU/int8 on load failure. No API key required; no cloud fallback. A punctuated `initial_prompt` (priming sentence + glossary terms) nudges Whisper toward punctuation.

**Punctuation restore** (`punctuation.py`, `punctuate` config, default on): local output is post-processed by RUPunct (`RUPunct/RUPunct_big`, a HF token-classification model via `transformers`+`torch`, lazy singleton) to restore commas/periods/case that `large-v3-turbo` drops. Russian-only; falls back to the raw text on any failure. (Silero TE was the first choice but its weights host `models.silero.ai` is often unreachable; RUPunct is on HF, which the app already uses.)

### Vocabulary / code-switching

Three layers, applied to every provider: (1) biasing — `terms_string()` fed as `hotwords` (local), `prompt` (Groq), or prompt text (Gemini); (2) post-processing — exact + fuzzy `{heard→correct}` map; (3) self-learning — the fix dialog (`ui_history.FixDialog`) diffs the user's edit (`Vocabulary.learn`) to auto-add correction rules and Latin-script terms. Reachable from the tray for the latest phrase, and from the history window for any of the last 50 — previously only the single most recent phrase could ever be corrected.
