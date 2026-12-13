# Memory, opinions and prompt preview

Open **Memory & Opinions** in the desktop app or visit `/memory` on the [local server](api_backend.md).

## Try it

1. In Chat, say “My favorite color is blue.” Then say “My favorite color is green.”
2. Open Memory & Opinions and choose **Refresh**. Filter by “color” and inspect **Source, dates, and scores**. A recognized correction marks the older preference as superseded. Ask separately about the current and previous colors.
3. Ask “What's your favorite animal and why?” If Akira gives a recognizable answer, look under **Akira’s opinions** for a pending suggestion. Approve it if it reflects her answer. If extraction missed it, enter a first-person statement such as “My favorite animal is the fox” under **New opinion** and choose **Save opinion**.

The v0.7.0 installer uses rules. On the v0.7.1 branch, [live model verification](live_verification.md) can suggest additional entries after a reply. Wording matters. A direct “Remember that…” command can save a user fact immediately. A question such as “Remember when we went skydiving?” does not establish an event. A model can still give an inaccurate answer.

## Review and control

| Action | Result |
| --- | --- |
| Approve or reject | Approved suggestions become active. Rejected suggestions remain inactive. The stored conversation may still contain the wording. |
| Edit | Use **Edit and approve** to correct a pending suggestion or edit an active opinion. For a user preference, state the correction in Chat and check the resulting records. |
| Forget | Exclude the active record from recall while keeping it available for restoration. |
| Restore | Reactivate a forgotten record. This may supersede a conflicting preference. |
| Delete | Remove the record and matching stored memory snippets. This action has no undo in the UI. |
| Export JSON | Write an `akira-memory-*.json` snapshot beside the configured memory file. The page displays the saved path. |

The **Memories** filter matches wording, category and status. Active and pending opinions appear in the separate opinions panel. Look for forgotten opinions under Memories. Refresh after a conflict before repeating an action.

The export includes stored turns and inactive records. Treat it as private. Changes to memory do not erase copies in [History](chat_history.md), open chat messages, earlier exports or backups. Start a new chat to clear the live conversation context. Persistent recall can still supply relevant records and recent turns.

## How retrieval works

Akira ranks active records using SQLite search. With **Local semantic search** enabled in Settings and a model ID configured, the query and active memory text can also go to an embedding server at `http://127.0.0.1:1234/v1/embeddings` (default port). Use the embedding model ID served by that endpoint. Keyword retrieval remains available if embeddings fail. This feature is off by default and is separate from live model verification.

The [memory limits](runtime_settings.md#memory) apply to the retrieved block. Ranked entries are considered first, followed by older matching snippets and recent turns. Entries that cannot fit are skipped. Short-term chat messages and the other system prompt layers are separate.

## Prompt preview

Open **Prompt preview** from Personalities or Memory & Opinions, or go to `/prompt-preview`.

- **Show last request** displays the most recent attempted chat prompt held by the loaded backend. It can include a request that failed. Resetting or loading conversation history clears the snapshot.
- **Preview draft** builds a prompt using the current personality, local time, history, proposed message and memory retrieval. It can contact the local embedding server. It does not generate a chat reply or append a turn.
- **Hide** clears the display and draft input. It does not delete the backend snapshot.

Compatible chat backends show messages with their roles. Native LM Studio shows the system prompt and input transcript. Counts are characters, not model tokens. The preview omits transport credentials but can expose personal information in the text. Redact it before sharing.

## Upgrade and backup

Quit Akira from the tray before copying data. Back up the whole data folder, plus any separately configured files. Source checkouts use `data` under the repository. Installed copies normally use `%LOCALAPPDATA%\Project Akira\Data`.

- `chat_history.db` holds the conversation browser's transcripts.
- `memories.db` holds long-term records and retained snippets. On first initialization, Akira imports a sibling `memories.json` if present and retains the original. A configured JSON filename maps to the corresponding sibling database.
- The JSON backup is not kept in sync. Deleting the database can cause old JSON to be imported again. Preserve the original backup if you may downgrade.

After upgrading, check a known preference and inspect Prompt preview. If records seem missing, check the active data folder and `memory.file` before changing anything. Running from source and launching a packaged executable normally use different stores.
