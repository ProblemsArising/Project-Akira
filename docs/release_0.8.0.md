# Project Akira v0.8.0 — Natural Conversation

You can now interrupt Akira mid-reply, finish a thought after a pause, or add a second phrase before she answers.

## What's new

- **Listen during replies** keeps the microphone available during generation and playback. Say “stop” to silence the current reply without starting another chat turn. Say “Wait, explain that again” to replace it with a new request.
- **Waiting for more…** gives you extra time to finish incomplete sentences. Rapid speech merging combines up to three recordings into one request.
- Chat and Avatar show voice activity. Optional live transcription previews show what Whisper hears before the final transcript.
- Short acknowledgments can answer checks like “Are you listening?” locally. **Speak replies** controls playback for typed and spoken turns.
- Silero checks recordings for speech to reduce false messages from sharp breaths and other noises. You can customize interruption phrases, silence commands and timing.
- Optional [desktop diagnostics](voice_diagnostics.md) report timing and resource use without including conversation text or audio.

## Upgrade

Exit Akira completely, including the tray, and back up your data directory. Download
`ProjectAkira-Setup-0.8.0.exe` and `ProjectAkira-Setup-0.8.0.exe.sha256` from GitHub Releases.
[Verify the checksum](windows_installer.md#verify-a-download) before running the unsigned Windows installer.
Keep your existing model and voice settings. The installer includes the speech detector.
The selected Whisper model may still need downloading on first use.

## Quick check

1. Use headphones. In **Settings → Microphone**, enable **Listen during replies**, save and restart. The feature defaults to off. Enable **Speak replies** and start listening.
2. Ask for a story. Say “stop” during playback. Check that Akira falls silent and keeps listening. Ask another question.
3. Say “My favorite color is”, wait for **Waiting for more…**, then say “purple”. Check that one combined message appears.
4. Take a sharp breath, then say “okay” separately. Check that only the spoken word becomes a message.
5. Mute **Speak replies** and verify that typed and spoken requests still receive text replies.

There is no acoustic echo cancellation. Nearby voices can interrupt playback, and very quiet speech may be missed. English wording drives the default commands and sentence checks. Some model and voice operations must finish before cancellation takes effect. See [listening controls](listening_controls.md) for tuning.
