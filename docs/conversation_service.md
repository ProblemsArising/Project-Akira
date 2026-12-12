# ConversationService

`app.conversation.ConversationService` owns Project Akira's conversation
pipeline. It replaces the module-level infinite loop that previously lived in
`assistant.py`.

## Production use

```python
from app.conversation import ConversationService

service = ConversationService.from_default_components()
service.run_voice_loop()
```

`assistant.py` is now only a command-line launcher around that service.

## Typed messages

The same service can already process text without recording or Whisper:

```python
result = service.process_text("Hello, Akira", speak=True)
```

The Chat page submits typed messages to `POST /api/chat`, which routes them through this service.

## One voice turn

```python
result = service.process_voice_once()
```

This records, transcribes, generates a reply, and speaks exactly once. It is
useful for callers that need a single recording.

## Dependency injection

Tests and alternate frontends can supply lightweight replacements:

```python
service = ConversationService(
    recorder=lambda: "input.wav",
    transcriber=lambda path: "hello",
    responder=lambda text: "Hey!",
    speaker=lambda reply: None,
)
```

This avoids importing CUDA, audio devices, TTS, or VMC when testing the
conversation orchestration itself.

## Stopping listening

The built-in recorder checks a stop event during calibration and recording. Use `stop_listening(wait=True)` to wait for the background loop to finish. A custom blocking recorder needs its own cancellation support. See [listening controls](listening_controls.md).
