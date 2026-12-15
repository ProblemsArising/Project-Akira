# Desktop voice diagnostics

Close any other copy of Akira first. The optional report measures a real
desktop session with your selected microphone, model and speech settings.
It adds no model requests and runs only when you supply a new output path.

```powershell
$report = Join-Path $env:TEMP ("akira-voice-" + (Get-Date -Format yyyyMMdd-HHmmss) + ".json")
python desktop.py --voice-report "$report"
Get-Content -Raw $report
```

Exit Akira completely from the tray to finish the report. Closing to the
tray keeps the session active. An existing file is never overwritten.
The report contains counters and measurements only. Normal chat history,
audio files and terminal logging follow your existing configuration.

## Before release

1. Wear headphones. Enable **Speak replies** and **Listen during replies**.
   Save and restart. Keep the same microphone, model and RVC settings throughout.
2. Start listening and allow a first reply to load the models. Speak for 15–30
   minutes, including a few quiet periods. Ask for long answers, cough, say
   “stop”, then ask another question. Check that the mic stays available.
3. Try “Wait, explain that again” while Akira speaks. Check for one new request.
   Repeat during generation. Try an unfinished phrase and two rapid utterances.
   Check for missing words, unwanted turns, audio glitches or repeated warnings.
4. Exit fully. For a comparison, repeat with **Listen during replies** disabled
   using a new file. Use the same ordinary questions and similar pauses for
   both runs. Compare normal voice turns separately from interruption drills.

## Reading the JSON

- `duplex` records whether listening during replies was enabled. A null value
  means no conversation service was loaded.
- `counts` includes voice turns, merged clips, candidates, rejected final
  transcripts, interruptions and silent commands. Absent counters are zero.
  A preview may interrupt before the final transcript is rejected.
- `timings` gives sample counts, median, p95 and maximum milliseconds for
  up to the latest 4,096 samples per measurement. Missing timings mean that
  stage did not run. Cold starts are included. Compare p95 with at least
  20 samples and check the maximum for isolated stalls.
- `final_transcription` measures each final speech recognition call.
  `request_to_reply` runs from submission to complete reply text, including
  local answers. It excludes the recording, transcription and merge wait.
  `reply_to_playback_dispatch` includes synthesis and conversion up to the
  lipsync event, before sound reaches the device. `activity_threshold_to_interrupt`
  measures the delay from the configured speech threshold to cancellation,
  excluding the threshold itself and any device buffering.
- `resources` samples the desktop process every ten seconds and at exit,
  keeping the latest 720 samples. CPU is relative to one logical core and
  can exceed 100%. Working set is resident RAM in MiB when available.
  Compare RAM and Python thread counts across quiet periods after warmup.
  A growing working set alone does not establish a leak. GPU use and separate
  processes such as llama-server are outside these measurements.
