# Project Akira v0.7.0 — Companion Core

Download the [Windows installer and checksum](https://github.com/ProblemsArising/Project-Akira/releases/tag/v0.7.0) and [verify the download](windows_installer.md#verify-a-download). The release tag points to `f536f08`.

Akira can now keep your preferences separate from her own opinions. You can review what she remembers and inspect what the model received before it answered.

## What's new

- **Memory & Opinions** lets you review suggestions, edit opinions or forget records, export memories, and check their source and dates. Corrections preserve previous preferences for questions about the past.
- **Ranked recall** combines SQLite full-text search with optional local embeddings. The most relevant complete entries get space before older conversation snippets.
- **Conversation prompts** combine Akira’s identity, your selected personality, behavior guidance, local time and relevant memories. Recall questions such as “Remember when we went skydiving?” no longer count as commands to save a fact.
- **Prompt preview** opens from Personalities or Memory & Opinions. Inspect the last chat request or try a draft without generating a reply. Drafts may run local embedding searches. Previews can contain private conversation text, so check them before sharing screenshots.

## Upgrade from v0.6

1. Close Akira and back up your entire data folder. Installed copies use `%LOCALAPPDATA%\Project Akira\Data` by default. Source checkouts normally use `data`.
2. Upgrade using the same installation method. First use imports legacy JSON memory into SQLite. Keep the backup if you may need to return to v0.6.
3. Open Memory & Opinions and check a familiar preference. Review pending suggestions before approving them. Check Prompt preview after asking about that preference.

Memory extraction can still miss unusual wording or suggest an incorrect detail. Live model verification is planned for v0.7.1.
