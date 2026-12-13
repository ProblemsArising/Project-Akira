# Project Akira v0.7.1 — Live Model Verification

Akira can now use the local chat model you already have loaded to find preferences, opinions and shared activities that simple rules miss. No second model or extra download is required.

## What changes after upgrading

- **Live model verification** is on by default. Turn it off in **Memory & Opinions** at any time. Your choice persists across restarts. Manual saves and rule-based extraction still work.
- Checks wait for idle time after a reply. New input takes priority. If you interrupt an active request, Akira pauses new checks for 90 seconds.
- Model suggestions stay pending until you approve them. Expand **Source, dates, and scores** to inspect the speaker and supporting quote. You can edit the wording before approving, reject the suggestion or review a conflict.
- Direct preferences such as “I adore strawberry lemonade” can appear for review even when a check fails. Asking “Remember when we went skydiving together?” does not establish a shared event.

## Installation

Back up your data directory and close Akira before upgrading. Download `ProjectAkira-Setup-0.7.1.exe` and its matching `.sha256` file from GitHub Releases. [Verify the checksum](windows_installer.md#verify-a-download) before running the installer. The Windows installer is unsigned.

## Compatibility and performance

Verification requires a supported local OpenAI-compatible endpoint with structured output. Only the selected exchange goes to the configured local model. If a check fails, the status explains why and rule-based memory remains available. A supporting quote shows what was said. It cannot confirm that an event took place.

In a Windows desktop test with Gemma 4 12B Q4_K_M, verification found 5 of 5 expected items compared with 2 of 5 using rules alone. Neither run produced false saves or duplicates. Across 20 rounds per setting, p95 time to first token and first system voice word both stayed within the 5% overhead target. Results vary by model, backend and hardware.

See the [verification guide and measurements](live_verification.md) for setup, limitations and benchmark commands.
