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

By default, Akira discards incoming frames during transcription, generation
and playback. Stop and restart listening to recalibrate after a change in
background noise or input device.

## Listen during replies

1. Wear headphones. Open **Settings → Microphone**, enable **Listen during replies**
   and save. Restart Akira if the service was already loaded.
2. Start listening in Chat. Ask for a long story, then say “Actually, tell me a joke”
   while Akira is thinking. Check that the new request gets a reply.
3. With **Speak replies** enabled, interrupt a long spoken response. Playback
   should stop and the new utterance should become the next turn. Muting
   **Speak replies** still allows microphone input and text responses.
4. Say “My favorite color is” and pause until **Waiting for more…** appears.
   Say “blue” promptly. Look for a single combined request.

This mode is off by default because microphone input includes sound from
nearby speakers. There is no echo cancellation. **Speech needed to interrupt**
defaults to 0.24 seconds. Reaching that threshold starts a speech check.
During a reply, start with “stop”, “wait”, “pause”, “hold on” or “Akira”
to interrupt directly. Otherwise Akira requires three distinct words after
ignoring common fillers, or two after 1.2 seconds of voice activity. Silence
does not count. A cough transcribed as “so” or “so, so” cannot interrupt
or queue a message. These restrictions apply only while Akira is replying.

A quick local Whisper check can run after about 0.65 seconds of sustained
input, even with visible previews disabled. The final transcript gets the
same check. Short commands may need the final pass after **Stop after silence**.
Try 0.5 seconds for a faster response. Background voices and recognition
errors that match the rules can still interrupt. An early interruption cannot
be undone if the final transcript is rejected.

### Stopping a reply without sending a message

During generation or playback, say “stop”, “wait” or “hold on” alone.
Akira cancels the current reply and keeps listening. The command does
not create a new chat turn. “Pause” also cancels the reply and does not
save a playback position. “Wait, explain that again” sends the full request.

Under **Settings → Microphone**, edit **Silence commands** and **Interruption
phrases** one phrase per line. A silence command alone stops the reply.
An interruption phrase such as “Hey Akira” requests a response. Both lists
also match the opening words of longer requests. Matching ignores case and
punctuation. Remove every line to disable a list. Ordinary speech can still
interrupt using the word count and **Sustained speech** setting. Save and
restart after changing these controls. Idle speech and typed chat are unaffected.

See [desktop voice diagnostics](voice_diagnostics.md) to measure interruption delays.

### Pauses and rapid phrases

After transcription, Akira checks the English wording and punctuation.
For unfinished phrases, **Waiting for more…** appears above the message box.
**Unfinished sentence pause** gives you four seconds by default to start a
continuation. A short word can finish after that deadline. An incomplete
“My favorite color is” is skipped if you stay silent.

For complete phrases, **Rapid speech pause** adds 0.35 seconds by default
after transcription. Set it to zero for the fastest replies. Start speaking
during this pause to add to your request. Up to three recordings form one
message, in order, with one recording queued at a time. Speech during a
reply can interrupt it. The usual recording limit applies to each clip.

The microphone retains up to three seconds in memory during transcription
for unfinished sentences. Rapid merging can use only the most recent
0.35 seconds or the configured rapid pause, whichever is shorter. Earlier
words can be lost during slow transcription. Ordinary playback starts with
fresh microphone frames. Rolling older frames out of the buffer is normal.
Live dropped-frame warnings are limited to one every ten seconds per session.

### Short voice responses

Try “Are you listening?” for a quick acknowledgment, “Guess what?” for a
follow-up, or “Pick a topic” to invite Akira to start a conversation. These
whole-phrase shortcuts use local replies and respect **Speak replies**.
Disable **Short acknowledgments** to send checks and thanks to the model.
Longer requests, typed messages and Discord messages use the usual responder.
Akira does not start conversations on a timer.

Chat and Avatar show the current listening, thinking or speaking state.
Chat briefly shows **Reply interrupted** even as the next recording starts.

The terminal prints `Speech detected during reply. Interruption requested.`
when the microphone triggers cancellation. A brief click during playback
does not reserve the follow-up slot.


OpenAI-compatible streaming requests check cancellation between chunks.
A native non-streaming request, speech synthesis or RVC conversion already
under way can take time to return. Canceled generation discards unfinished
text. If the complete reply is already visible, interrupting playback keeps
that text in history. Stopping listening also cancels active duplex work.
Audio output uses short blocks on the configured device in this mode.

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
transcription, reply generation and playback. The worker reuses the recording file after the turn finishes by default.
With overlapping listening enabled it can reuse it after transcription. This prevents overwrites and
keeps transcripts and replies in order.

Stop Listening releases the microphone even if transcription is still running.
An in-progress transcription can finish, but its result is discarded if you
stopped listening. Wait for processing to finish before restarting. In the default mode a reply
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


## Repetitive numeric transcripts

If automatic language detection keeps switching languages during an English
conversation, set **Settings → Speech recognition → Language** to `en`, save
and restart. Leave it blank for automatic recognition. Whisper previews and
final transcripts skip long repeated decimal loops and repeated measurement
lists with low language confidence. A skipped final transcript does not
generate a chat turn. Repeat the phrase if needed.

## Sharp breaths and background noise

A sharp inhale can still trigger the microphone's recording indicator.
Faster-Whisper now checks both previews and final recordings with its bundled
local Silero speech detector. If no speech remains, Akira ignores the clip,
including during interruptions and rapid follow-ups. Spoken “okay” remains
valid. Very quiet or short speech may be missed, and speech-like sounds
can still pass the detector. This filter does not remove background voices.
