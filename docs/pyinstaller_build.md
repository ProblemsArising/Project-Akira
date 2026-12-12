# PyInstaller Windows build

The Windows build uses **one-folder** mode. Project Akira includes CUDA, CTranslate2, scientific Python,
pywebview, audio, and WebUI assets. It starts faster and is easier to diagnose
than unpacking those dependencies from a one-file executable on every launch.
The [Windows installer](windows_installer.md) packages this entire directory.

## Install build dependencies

Use the same Python 3.10 virtual environment used to run Project Akira:

```powershell
python -m pip install pip==24.0
python -m pip install -r requirements-build.txt
```

## Build

```powershell
python build_windows.py --version 0.7.0
```

The script runs the full unit-test suite first and then creates:

```text
dist/ProjectAkira/
├── ProjectAkira.exe
├── BUILD_INFO.json
└── _internal/
```

Do not move only the EXE. The complete `ProjectAkira` folder is the application.

For a diagnostic build with a visible console:

```powershell
python build_windows.py --version 0.7.0 --console
```

## Test the frozen build

Close the source version, then run:

```powershell
.\dist\ProjectAkira\ProjectAkira.exe
```

Verify chat, Whisper CUDA and CPU modes, TTS, system tray, startup registration,
all WebUI pages, avatar/VMC output, and clean shutdown.

## User data

Source checkouts continue using the repository's `data` folder. Frozen builds
store writable data under:

```text
%LOCALAPPDATA%\Project Akira\Data
```

This includes settings, personalities, memory, chat history, microphone audio,
and calibration samples. Read-only HTML/CSS/JavaScript continues loading from
the PyInstaller bundle. Set `AKIRA_DATA_DIR` to override the packaged data
location for portable testing.

## Models

The build does not include an LLM or Whisper model. LM Studio remains external,
and Faster-Whisper downloads the selected model to the user's normal cache.
The Models page can install a managed runtime and download GGUF weights. The package includes RVC libraries. Supply your own trusted voice model.

## Antivirus note

Unsigned PyInstaller applications can receive reputation or heuristic warnings.
Check the downloaded installer against the release checksum before installation.
