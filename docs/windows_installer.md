# Windows installer

The installer packages the [PyInstaller one-folder build](pyinstaller_build.md)
using Inno Setup. The installer is per-user, so it installs without an
administrator prompt under:

```text
%LOCALAPPDATA%\Programs\Project Akira
```

It creates a Start-menu shortcut, offers an optional desktop shortcut, registers
a normal Windows uninstaller, and can launch Project Akira when setup finishes.

## Install the compiler

Install Inno Setup 7 for the v0.8.0 build.

```powershell
winget install --id JRSoftware.InnoSetup.7 -e -s winget -i
```

Restart PowerShell after installation if `ISCC.exe` is not detected immediately.

## Build the installer

From the repository root and the normal Python 3.10 virtual environment, install the full v0.8 release dependencies first. Pip 24.0 is required while resolving the legacy Fairseq/OmegaConf metadata used by internal RVC:

```powershell
python -m pip install pip==24.0
python -m pip install -r requirements-build.txt
python build_installer.py --version 0.8.0
```

The script:

1. Runs the unit tests.
2. Creates a fresh `dist\ProjectAkira` PyInstaller build.
3. Locates Inno Setup's `ISCC.exe`.
4. Produces a single distributable installer:

```text
dist\installer\ProjectAkira-Setup-0.8.0.exe
```

The build remains unsigned until a Windows code-signing certificate is added.
Windows SmartScreen or antivirus reputation warnings are therefore possible.

## Useful options

Reuse a PyInstaller build that was already manually tested:

```powershell
python build_installer.py --version 0.8.0 --skip-app-build
```

Create a diagnostic installer containing the console build:

```powershell
python build_installer.py --version 0.8.0 --console
```

Point to a nonstandard compiler location:

```powershell
python build_installer.py --version 0.8.0 --iscc "C:\Program Files\Inno Setup 7\ISCC.exe"
```

`INNO_SETUP_COMPILER` may also contain the full path to `ISCC.exe`.

## Verify a download

Download both files from the [v0.8.0 release](https://github.com/ProblemsArising/Project-Akira/releases/tag/v0.8.0). In the download folder, compare the installer against the checksum file and the digest printed in the release notes.

```powershell
$file = "ProjectAkira-Setup-0.8.0.exe"
$actual = (Get-FileHash $file -Algorithm SHA256 -ErrorAction Stop).Hash
$expected = ((Get-Content "$file.sha256" -Raw -ErrorAction Stop).Trim() -split '\s+')[0]
if ($actual -ne $expected) { throw "Checksum mismatch. Do not install." }
$actual
```

## Prepare local release files

From the repository root, verify the version and commit in `BUILD_INFO.json` before uploading. The builder checks the app version and bundled Silero model, then writes a matching .exe.sha256 file. Rebuilding can change the hash. Verify both files before uploading.

```powershell
Get-Content .\dist\ProjectAkira\BUILD_INFO.json
git rev-parse --short HEAD
$file = Get-Item .\dist\installer\ProjectAkira-Setup-0.8.0.exe -ErrorAction Stop
$hash = (Get-FileHash $file.FullName -Algorithm SHA256 -ErrorAction Stop).Hash.ToLowerInvariant()
if ((Get-Content "$($file.FullName).sha256" -ErrorAction Stop) -ne "$hash  $($file.Name)") { throw "Checksum mismatch" }
```

## Manual release test

Back up the entire data folder while Akira is closed. Test upgrades on a copy. Check that legacy memories appear in Memory & Opinions, review a suggestion, and compare a draft with the last request in Prompt preview. See the [migration guide](memory.md#upgrade-and-backup).

Run the [voice checks](release_0.8.0.md#quick-check) on the installed app at step 4. Test the generated installer on Windows in this order.

1. Install without changing the default folder.
2. Confirm the Start-menu shortcut launches Project Akira.
3. Confirm the optional desktop shortcut works when selected.
4. Test chat, settings, history, microphone, Whisper, TTS, tray, and avatar.
5. Put a trusted `.pth` RVC model and optional `.index` file in the Audio page's displayed voice-model directory. Refresh, select, enable, and restart when prompted.
6. Confirm the first converted reply downloads or loads the HuBERT/RMVPE support checkpoints, plays through the selected output, responds to Tune and Output gain, and drives final-waveform lip sync.
7. Disable RVC and confirm ordinary pyttsx3 speech still works.
8. Enable **Launch on startup**, restart Akira, and confirm the registered
   command points to the installed executable.
9. Run the same installer again and confirm it upgrades the existing installation.
10. Uninstall from Windows **Installed apps**.
11. Confirm the application folder and startup registry entry are removed.
12. Confirm `%LOCALAPPDATA%\Project Akira\Data` remains intact so settings,
    history, personalities, and memory survive reinstalling.

User data is deliberately not removed by uninstall. It can be deleted manually
when a complete reset is desired.

## Silent installation

Inno Setup also supports unattended installation:

```powershell
.\ProjectAkira-Setup-0.8.0.exe /VERYSILENT /SUPPRESSMSGBOXES /NORESTART
```

The application is not automatically launched after a silent install.
