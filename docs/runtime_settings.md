# Runtime configuration

Use the [Settings page](settings_page.md) to save changes. For manual edits, quit Akira from the tray first. See [file locations and overrides](settings.md) and the [complete default template](../data/settings.example.json). The examples below show individual sections.

## LLM

Choose a backend and model in [Models](model_backend_selector.md). This example uses LM Studio. Replace the model ID with one available on your server.

```json
{
  "llm": {
    "base_url": "http://localhost:1234/v1",
    "api_key": "None",
    "model": "gemma4-12b-qat-uncensored-hauhaucs-balanced",
    "temperature": 0.75,
    "top_p": 0.9,
    "max_tokens": 1024,
    "max_short_term_messages": 20
  }
}
```

If a reasoning model consumes its output budget without producing visible
assistant text, Project Akira retries once with a larger token budget. These
settings control that behavior:

```json
{
  "llm": {
    "retry_empty_response": true,
    "empty_response_retries": 1,
    "retry_token_multiplier": 2.0,
    "max_retry_tokens": 2048
  }
}
```

If every attempt is empty, Project Akira raises a clear
`EmptyModelResponseError` instead of silently returning nothing or sending an
empty string to TTS.

With [LM Studio](lm_studio_backend.md), `reasoning_mode` set to `auto` uses the compatible chat endpoint. An explicit mode such as `off` uses native chat. Generic OpenAI-compatible servers use `auto`. [Managed llama.cpp](llama_cpp_backend.md) applies its own server options.

## Personality and context

With an empty `personality.prompt`, Akira uses `personality.preset` (initially `gamer`). A non-empty prompt replaces the personality layer. Activating a preset in [Personalities](personality_editor.md) clears that override and preserves the current conversation. Switching model backends can reset short-term context. History and saved memories remain on disk.

## Whisper

**Live transcript preview** (`stt.partial_transcription`) defaults to on. Disable it in Speech recognition to avoid extra Whisper work on slower machines. See [listening controls](listening_controls.md#live-transcript-preview).

```json
{
  "stt": {
    "model": "base",
    "device": "cuda",
    "compute_type": "float16",
    "language": null,
    "beam_size": 5,
    "partial_transcription": true
  }
}
```

Example CPU configuration:

```json
{
  "stt": {
    "device": "cpu",
    "compute_type": "int8"
  }
}
```

The Faster-Whisper model loads lazily the first time voice transcription is
used. Typed messages do not require Whisper. Local inference and voice conversion may still use the GPU.

## Microphone and VAD

`audio.duplex` defaults to `false`. Enable [Listen during replies](listening_controls.md#listen-during-replies) with headphones for voice interruption and extra time to finish incomplete phrases.

Save microphone settings and restart Akira before testing.

| Setting | Default | Accepted values |
| --- | --- | --- |
| `audio.continuation_seconds` | 4 | 0.5–12 seconds to start finishing a thought |
| `audio.interruption_seconds` | 0.24 | 0.08–2 seconds of activity before checking for recognized speech |
| `audio.sustained_seconds` | 1.2 | 0.5–5 seconds of voiced audio for the two-word threshold |
| `audio.silence_commands` | Includes stop and wait | Up to 40 phrases of 1–80 characters each, one per line |
| `audio.interruption_prefixes` | Akira, hey Akira, excuse me | Up to 40 phrases of 1–80 characters each, one per line |
| `audio.merge_seconds` | 0.35 | 0–2 seconds to add another phrase, zero disables rapid merging |
| `audio.backchannels` | true | Enable or disable brief local acknowledgments |

The `audio` section now controls the recording filename, requested sample rate,
channels, VAD frame size, pre-roll, silence timeout, recording limits,
calibration time, and start/stop thresholds. The selected microphone can still
fall back to its native sample rate when a Windows WASAPI endpoint rejects the
requested rate.

## TTS

**Speak replies** in Chat controls both typed and microphone replies. Akira stores it as `tts.speak_replies` (default `true`) across desktop restarts. Switching it off while Akira is thinking prevents playback. Audio already playing can finish.

The `tts` section controls pyttsx3 voice index, speaking rate, and volume. The
selected output device is applied at service creation.

### Optional RVC

Set up a [trusted voice model](voice_models.md) in Audio. Conversion is off by default. [RVC setup](rvc_inference.md) covers dependencies, CPU selection, tuning and diagnostic checks.

## Avatar

The default output is `embedded`. Select `vmc`, `both` or `disabled` as needed. The global `avatar.enabled` switch controls animation. Window visibility is separate under `general.open_avatar_window`. Restart after changing VMC settings. See [avatar outputs](avatar_output_backends.md).

## Memory

The default SQLite file is `data/memories.db`. The following defaults apply to the memory store, independently of chat history.

| Setting under `memory` | Default | Purpose |
| --- | --- | --- |
| `live_verification` | `true` | [Check selected replies locally](live_verification.md) after idle time. Toggle in Memory & Opinions. |
| `max_turns` | 300 | Stored conversation snippets |
| `max_facts` | 200 | Retention limit for non-opinion records |
| `max_context_chars` | 2500 | Character budget for the retrieved block, including headings |
| `recent_turns` | 6 | Recent turns considered for that block |
| `relevant_limit` | 6 | Limit applied separately to ranked records and older matching turns |
| `embeddings_enabled` | false | Combine keyword and local semantic retrieval |
| `embedding_model` | Empty | Embedding model identifier |
| `embedding_port` | 1234 | Port on 127.0.0.1 |

See [memory and prompt preview](memory.md) for migration, filtering, review and export.

## Proactive behavior

See [Phase 2 controls](proactive_policy.md#phase-2-controls) for permissions, local quiet hours, snooze commands and frequency presets. See [follow-ups and Windows activity](proactive_policy.md#phase-4-triggers) for trigger setup. Automatic delivery is still in development.
