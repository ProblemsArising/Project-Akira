# Project Akira v0.6.0 — Built-in Voice Conversion

Project Akira v0.6.0 replaces the external VB-CABLE and voice-changer workflow with a complete in-process TTS-to-RVC pipeline.

## Highlights

### Built-in RVC pipeline

- TTS can produce reusable in-memory audio buffers and WAV files.
- Local RVC inference converts synthesized speech inside Project Akira.
- Converted audio plays directly through the selected output device.
- The final converted waveform drives embedded VRM and VMC lip sync.
- VB-CABLE, VoiceMeeter, and a separate realtime voice-changer client are no longer required.

### Voice-model selector

- Discover local `.pth` voice models from the Audio page.
- Automatically pair an optional `.index` file.
- Persist the selected model and RVC enable state.
- Tune pitch from -48 to +48 semitones.
- Adjust post-conversion output gain from 0.00x to 4.00x.
- Use the same converted voice for typed and microphone conversations.

### Runtime compatibility

- Pinned NumPy 1.26.4 for FAISS 1.7.3 compatibility.
- Pinned PyTorch and TorchAudio CUDA 12.8 wheels for modern NVIDIA GPUs.
- Scoped PyTorch 2.6+ legacy checkpoint compatibility for Fairseq HuBERT and RVC checkpoints.
- Packaged Windows builds now collect the dynamically imported RVC, Fairseq, PyTorch, FAISS, and pitch-extraction runtime.

## Installation

Download and run:

```text
ProjectAkira-Setup-0.6.0.exe
```

Project Akira installs for the current Windows user without requiring administrator privileges. The installer remains unsigned, so Windows SmartScreen may display an unknown-publisher warning.

## Voice conversion setup

1. Open **Audio**.
2. Copy a trusted `.pth` RVC model and optional `.index` file into the displayed voice-model directory.
3. Select **Refresh models**, choose the model, enable RVC, and set Tune/Output gain.
4. Save and restart when prompted.
5. Send a spoken reply. The first conversion may take longer while support models download and initialize.

Only load voice and support checkpoints from sources you trust. The legacy RVC/Fairseq stack uses pickle-compatible PyTorch loading, and a malicious checkpoint can execute code.

## Upgrading

Run `ProjectAkira-Setup-0.6.0.exe` over an existing installation. User data under `%LOCALAPPDATA%\Project Akira\Data` remains available, including settings, personalities, memory, history, downloaded language models, avatar models, Discord configuration, and voice-model selection.

## Included downloads

- `ProjectAkira-Setup-0.6.0.exe` — Windows installer
- `ProjectAkira-Setup-0.6.0.exe.sha256` — SHA-256 checksum

## Verification

```powershell
Get-FileHash .\ProjectAkira-Setup-0.6.0.exe -Algorithm SHA256
```

Compare the result with the checksum file attached to the release.
