# Application settings

Project Akira's central settings system lives in `config/settings.py`.

On first use it creates `data/settings.json` in a checkout or `%LOCALAPPDATA%\Project Akira\Data\settings.json` in an installed copy. Existing files are merged with
current defaults, so a future release can add options without requiring users
to delete their settings. Invalid JSON is backed up before defaults are
restored, and saves use an atomic temporary-file replacement.

The [schema 5 template](../data/settings.example.json) shows the defaults. Treat active settings output as private because it can contain an API key.

## View active settings

```powershell
python -m config.settings
```

## Read settings

```python
from config import get_settings

settings = get_settings()
print(settings.audio.end_silence_seconds)
print(settings.stt.device)
```

## Update settings

`update_settings` accepts a nested dictionary, like the partial changes sent by the Settings page.

```python
from config import update_settings

update_settings({
    "audio": {"end_silence_seconds": 1.4},
    "stt": {"device": "cpu", "compute_type": "int8"},
})
```

## Override the settings path

Tests, portable installs, and packaged builds can set the
`AKIRA_SETTINGS_FILE` environment variable to store the file elsewhere.


## Runtime integration

The LLM, personality, Whisper, microphone/VAD, TTS, avatar, and long-term memory now read their runtime values from this settings object. See [`runtime_settings.md`](runtime_settings.md) for examples.
