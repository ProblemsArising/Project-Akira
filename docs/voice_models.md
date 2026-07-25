# Voice-model selector

Project Akira discovers local RVC voice models from its writable voice-model directory:

```text
data/voice_models/
```

Packaged builds resolve that directory beneath Project Akira's Local AppData data root. Source checkouts use the repository's `data/voice_models` directory.

Copy an RVC `.pth` model into that directory and optionally place its `.index` file beside it. The Audio page lists every model recursively, pairs a same-named or clearly related index file when possible, and saves the selected model in `settings.json`.

Changing or enabling a voice model requires restarting an already-loaded conversation service. RVC dependencies remain optional and are imported only when voice conversion is enabled.

## Tune and output gain

The Audio page exposes two controls for the selected RVC model:

- **Tune** is the integer pitch shift passed to RVC in semitones. `+12` raises the converted voice by one octave and `-12` lowers it by one octave.
- **Output gain** multiplies the final converted waveform before lip sync and direct playback. `1.00×` leaves the level unchanged, `0.50×` halves it, and values above `1.00×` make it louder. Loud source audio can clip when boosted.

Both controls are persisted with the RVC settings. Restart Akira after saving when the conversation service is already loaded.
