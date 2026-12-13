# Start and stop listening controls

`ConversationService` now exposes microphone controls that can be called by the
Chat page without starting a second assistant process.

## Service API

```python
from app.conversation import ConversationService

service = ConversationService.from_default_components()

service.start_listening()               # Starts a background microphone loop
service.is_listening                    # True while listening is active
service.stop_listening(wait=True)       # Interrupts VAD and waits for shutdown
service.start_listening()               # The same service can be started again
```

`start_listening()` returns `False` when listening is already active.
`stop_listening()` returns `False` when it was already stopped.

The older synchronous API remains available:

```python
service.run_voice_loop()
service.request_stop()
```

## Continuous microphone capture

Start Listening opens the selected device once and calibrates the room noise floor.
The microphone stays open until Stop Listening or the listening loop exits.
A callback copies frames into a bounded queue while the recorder waits for speech.
If the reader falls behind, the oldest frames are dropped. The queue holds
roughly one second of audio at the default settings.

During transcription, generation and playback, incoming frames are discarded.
Wait until Akira finishes speaking before starting the next turn. Speech during
a reply cannot interrupt playback yet. Stop and restart listening to recalibrate
after a change in background noise or input device. Standalone recordings still
release the device after one turn.

## Interruptible microphone recording

`audio.microphone.MicrophoneRecorder` owns a stop event. The recorder checks the
event during calibration and between 30 ms audio frames. Stopping listening
therefore cancels an active VAD wait quickly and discards any partial sentence.

## Terminal controls

Run the interactive controller from a terminal.

```powershell
python assistant.py --controls
```

Commands:

- `start` — start microphone listening
- `stop` — stop microphone listening
- `status` — show the current state
- `help` — show commands
- `quit` — stop listening and exit

The Chat page uses `POST /api/listening/start` and `POST /api/listening/stop`. The terminal controller operates its own service. Avoid opening the microphone in both processes at once.

## How voice turns are processed

A dedicated capture worker owns the microphone session and detects each
utterance. It hands the completed recording to the conversation loop for
transcription, reply generation and playback. The worker waits for that turn
to finish before reusing the recording file. This prevents overwrites and
keeps transcripts and replies in order.

Stop Listening releases the microphone even if transcription is still running.
An in-progress transcription can finish, but its result is discarded if you
stopped listening. Wait for processing to finish before restarting. A reply
already generating or playing can still finish. Calling `process_voice_once()`
directly still runs a single synchronous turn.

## Live transcript preview

With **Settings → Speech recognition → Live transcript preview** enabled,
speak continuously for several seconds. Chat shows a temporary “Hearing…”
line above the composer. It can change as you speak and clears when recording
ends. Only the final transcript goes to the conversation, history and memory.
Connected local WebSocket clients can receive preview text during recording.

The first preview starts after about 1.5 seconds of speech. Whisper uses the
latest eight seconds of audio and starts at most one preview every two seconds.
Short turns or a cold model may finish without a preview. The final pass uses
the whole recording and your normal beam size. A running preview can delay
that pass on slower hardware. Turn previews off to skip this extra work.
Restart Akira after changing the setting if the service is already loaded.
