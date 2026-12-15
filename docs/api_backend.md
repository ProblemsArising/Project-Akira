# FastAPI backend

The desktop launcher and browser UI share a FastAPI backend. Keep it on loopback. Its routes can expose conversations, model prompts and settings, and perform changes to local files.

## Install

```powershell
pip install -r requirements.txt
```

## Run

```powershell
python server.py
```

The server binds to `127.0.0.1:8000` by default, so it is accessible only from
the same computer.

Interactive API documentation is available at the following addresses. The v0.8.0 API reports `0.8.0`. Older installers may display a legacy API label. Check `BUILD_INFO.json` in the application directory for the packaged version.

- `http://127.0.0.1:8000/docs`
- `http://127.0.0.1:8000/redoc`

During backend development, automatic reload can be enabled:

```powershell
python server.py --reload
```

## Common endpoints

| Method | Endpoint | Purpose |
| --- | --- | --- |
| GET | `/api/health` | Lightweight server health check |
| GET | `/api/status` | Listening/service/conversation state |
| POST | `/api/chat` | Send a typed message through `ConversationService` |
| POST | `/api/conversations` | Start a new history conversation |
| GET | `/api/conversations` | List recent conversations |
| GET | `/api/conversations/{conversation_id}` | Read turns in one conversation |
| POST | `/api/listening/start` | Start microphone listening in the background |
| POST | `/api/listening/stop` | Stop microphone listening |
| GET | `/api/settings` | Read the current settings snapshot |
| WS | `/api/events` | Live chat, voice, listening, and status events |
| PATCH | `/api/settings` | Update settings. Send `{"changes":{"memory":{"live_verification":false}}}` to [stop local checks](live_verification.md) |
| POST | `/api/conversations/{conversation_id}/activate` | Continue a saved conversation |
| GET | `/api/memories?include_opinions=true` | Read records with status and source information, including optional `speaker`, `verification`, `evidence` and `conflict` |
| GET | `/api/memories/verification` | Read `enabled`, `state`, `detail` and the process-local `completed` counter |
| POST | `/api/memories/review` | Submit `token` and boolean `approve`, with optional edited `wording` on approval |
| POST | `/api/memories/manage` | Submit `token` and `action` (forget, restore or delete) |
| POST | `/api/memories/export` | Send `{}` and receive a local path |
| GET | `/api/opinions` | List active opinion text |
| POST | `/api/opinions` | Submit `text` and optionally `previous_text` to edit |
| GET | `/api/prompt-preview` | Last attempted chat request's prompt fields, or `null` |
| POST | `/api/prompt-preview` | Send a nonblank `message` for a draft without generating a reply |

Use the current record token for mutations. Refresh the list on HTTP 409 before retrying. See [memory and preview](memory.md), [Discord](discord.md), [Models](model_backend_selector.md) and [Personalities](personality_editor.md) for feature-specific behavior.

`GET /api/status` includes `voice_state` for restoring the current [voice activity](websocket_events.md) on reconnect.

When listening during replies is enabled, a spoken interruption during typed generation returns HTTP 409 with detail `Reply interrupted`.

The Chat switch saves `tts.speak_replies` via `PATCH /api/settings` without restarting the service. When disabled it overrides `speak: true`. A request with `speak: false` always stays silent.

Example chat request:

```powershell
Invoke-RestMethod `
  -Method Post `
  -Uri http://127.0.0.1:8000/api/chat `
  -ContentType application/json `
  -Body '{"message":"Hello, Akira","speak":false}'
```

## Architecture notes

- FastAPI is only an HTTP adapter; conversation logic remains in
  `app/conversation.py`.
- Heavy components are lazy. `/api/health` and `/api/status` do not initialize
  Whisper, CUDA, TTS, or the avatar.
- The first endpoint that needs `ConversationService` initializes the production
  pipeline.
- Calls to `ConversationService.process_text()` remain serialized by the
  service's existing lock.
- The server shuts down the listening loop through FastAPI's lifespan handler.
- WebSocket event details and browser examples are in [`websocket_events.md`](websocket_events.md).
