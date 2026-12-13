# Live model verification

The v0.7.1 source branch enables **Memory & Opinions → Live model verification** for new and upgraded configurations. Turning it off cancels queued checks and discards late results. The choice persists across restarts. Rule-based memory, manual saves and existing entries remain available.

After a successful local chat, Akira can ask the same model to identify a preference, opinion, personal fact or shared activity. A quote can establish what someone said. It cannot establish that an event happened.

## Review a suggestion

1. Use a loaded local model. Send “I adore blood orange tea.” Direct “I adore …” statements also produce a pending user preference if the model check fails or gets interrupted. Pick something new if you have already saved this example.
2. Let speech finish. Leave chat idle for up to 20 seconds, then select **Refresh** in **Memory & Opinions**. Look in **Pending review** and **Akira’s opinions**. Open **Source, dates, and scores** to inspect the speaker, evidence and local check when available.
3. Approve accurate wording, use **Edit and approve** for corrections, or reject the suggestion. Check conflict warnings against your saved preferences. Model-only suggestions stay out of persistent recall until approved. The original conversation may still be in chat history and short-term context.
4. Try “What's your favorite animal and why?” A clear fox answer should produce at most one opinion. A rule may find it first. Ask “Remember when we went skydiving together?” Verify that no new skydiving fact or shared event appears, even if the reply invents details.
5. Send another eligible statement and immediately start a new chat or turn verification off. Wait and refresh. A canceled check should add nothing. Restart to check persistence, then use “Remember that my codeword is pineapple” to check explicit saves. Remove test data using the [memory controls](memory.md).

**Unavailable** can mean no successful local reply yet, an unsupported endpoint, a timeout or an invalid response. **Ready** means the next eligible exchange can be checked. **Busy** includes the idle wait. **Disabled** leaves rule-based extraction running. Suggestions depend on phrasing and model output. A skipped check can leave a rule-based suggestion pending.

## Limits and privacy

- The verifier uses HTTP on localhost, 127.0.0.1 or ::1 with the OpenAI-compatible chat route at `/v1/chat/completions`. It makes no downloads and has no cloud fallback. Use a trusted local server. A local proxy can still forward or log requests.
- Only the selected exchange goes with the classification instructions. Exchanges over 600 user characters or 900 assistant characters are skipped. The verifier selects a numbered sentence and category using a JSON schema. Akira copies the original evidence locally. The response budget is 24 tokens and 16 KiB. A four-second socket timeout and a five-second cancellation timer bound ordinary requests.
- The scheduler holds one job, waits six idle seconds after foreground work, spaces starts at least 15 seconds apart and expires queued work after 30 seconds. New foreground work that interrupts an active request pauses scheduling for 90 seconds. Servers can continue generating after a disconnect. Disable verification if interactive responses slow down.
- Short greetings, explicit saves, repeated exchanges and many uncertain statements are skipped. English cues and exact evidence checks can miss valid wording. Reasoning-heavy models may exhaust the response budget. Memory changes can invalidate a pending check.

## Compare performance

Run from the repository root with the project environment active.

```powershell
python -m unittest discover -s tests -p "*verification*.py" -v
python -m benchmarks.verification
```

The Linux x86-64 fixture run used temporary SQLite databases and scripted verdicts. Across eight exchanges repeated twice, rules found 2 of 5 expected items with zero calls. With 5 scripted checks the pipeline found all 5. Both runs had zero false entries, attribution errors and duplicates. Pending suggestions count as found. This measures the pipeline only.

For a quick live check, load the configured local model and run `python -m benchmarks.verification --live --quality-only`. Check `failure_reasons` before measuring latency. HTTP errors can indicate unsupported structured requests. A normal chat reply does not clear the previous verifier failure. A successful check, including a valid skip, clears it.

For live measurements, leave the configured local model loaded and idle. The benchmark sends synthetic messages, creates temporary databases and plays short speech samples with the system voice. Install the optional sampler in the same environment.

```powershell
python -m pip install psutil
python -m benchmarks.verification --live --voice --rounds 20 | Tee-Object -FilePath "$env:TEMP\akira-verification.json"
```

For a different running server, append `--port 1234 --model "loaded-model-id"` before the pipe. This override uses IPv4 loopback without an API key. Omit `--voice` for text only.

Compare the warmed disabled and enabled runs on the same model and settings. The test alternates quick follow-ups, interruptions and idle gaps. Quality checks force dispatch separately. Check for zero disabled calls, nonzero enabled calls, failures, missed opinions and incorrect categories. Inspect individual suggestions manually for meaning. The first-token metric uses visible streamed text. First speech uses the pyttsx3 first-word callback after a short streamed reply. Also try rapid microphone turns with your usual voice and RVC because this test excludes microphone capture and voice conversion.

Record the CPU, GPU, model, context size and backend alongside the JSON. CPU and RAM are system-wide. VRAM is summed across visible NVIDIA GPUs when nvidia-smi is available. Repeat under your normal memory load. Target at most 5% p95 overhead for both metrics under `percent_change`, with one model loaded. Check worst_token_ms and worst_word_ms as well. A single slow interruption can fall outside p95. Repeat noisy runs. Measurements on the i5-7500 and single 8 GB RTX 5060 Ti remain pending.

## Windows desktop results

At commit `5932a2c`, a Windows desktop with an i9-14900K, RTX 5070 and RTX 3070 Ti ran `Gemma4-12B-QAT-Uncensored-HauhauCS-Balanced-Q4_K_M` on port 8080. The live benchmark used 20 rounds per setting with system speech.

| Metric | Off | On |
| --- | ---: | ---: |
| First visible token, p95 | 374.38 ms | 371.32 ms |
| First spoken word, p95 | 412.58 ms | 409.33 ms |
| Slowest token / word | 375.56 / 432.81 ms | 371.73 / 434.28 ms |
| Verification calls during latency test | 0 | 4 |
| System CPU average | 2.3% | 2.7% |
| System peak RAM | 25,408 MiB | 25,489 MiB |
| Combined peak VRAM | 11,089 MiB | 11,075 MiB |

Both p95 changes met the 5% target in this run. The small differences do not establish a speedup. In the separate quality test, rules found 2 of 5 expected items. With verification, five checks yielded all 5 expected items with zero failures, false saves, incorrect categories, attribution errors or duplicates. These measurements cover this model and desktop configuration only.
