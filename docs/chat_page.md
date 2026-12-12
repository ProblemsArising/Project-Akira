# Chat page

The Chat page uses the same conversation service for desktop and browser sessions.

Start the local backend:

```powershell
python server.py
```

Open:

```text
http://127.0.0.1:8000/
```

`/chat` opens the same page. FastAPI's developer documentation remains at
`/docs`.

## Current features

- Typed chat through `POST /api/chat`
- Optional TTS for typed replies
- Start and stop microphone listening
- Live WebSocket connection and activity state
- Voice transcription/reply events displayed in the same chat
- New-conversation button
- Current session restoration after a page refresh
- Responsive layout for smaller browser windows
- No external JavaScript, CSS, font, or image dependencies

## After a reply

Open [History](conversation_history_page.md) to resume a conversation. Open [Memory & Opinions](memory.md) to check a suggested preference or inspect the last prompt. Starting a new chat clears the active conversation context. Saved memories and recent persistent snippets may still appear.

## Files

```text
web/chat/index.html
web/chat/styles.css
web/chat/app.js
```

FastAPI serves these files locally. The page communicates only with the
Project Akira process running on the same address.
