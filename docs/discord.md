# Discord direct messages

Discord is optional. It connects a bot you control to the running Akira application. Messages and replies travel through Discord. A remote model backend also receives chat prompts.

## Connect

1. Open **Discord** in Akira or `/discord` on the local server. Follow **Create your Discord bot** for the bot application, permissions and invitation.
2. In Discord, enable Developer Mode and use **Copy User ID** on your account. Add the numeric ID to the allowed users. An empty list denies access.
3. Enter the bot token in Akira. Enable **Start Discord with Akira** for automatic startup and save. Check for **Healthy** and **Ready** before sending a direct message.
4. Send a short DM from an allowed account. If it fails, check the gateway, allowed IDs and [model health](backend_health.md). Keep Akira running. Quitting from the tray ends the connection.

## Sessions and privacy

Each allowed user has an independent short-term conversation. Akira can resume that user's saved conversation after restarting. The default backends share the application’s long-term memory and history storage. A private detail from one conversation could be retrieved in another. Only allow accounts you trust with that information.

- `/new [title]` starts a saved conversation with fresh short-term context. It leaves long-term memory in place.
- `/status` reports connection and session health.
- `/stop` stops Discord messaging.

## Token storage

Keep the token out of screenshots, repository files and bug reports. The Windows application uses the credential store. Leaving the token field blank preserves an existing token. **Remove saved token** stops remote messaging and removes the local credential. Rotate a disclosed token in Discord.

## Local API

Use `GET /api/discord/settings` to read status and `PUT /api/discord/settings` to update configuration. The start and stop controls use `POST /api/discord/start` and `POST /api/discord/stop`. Removing the credential uses `DELETE /api/discord/token`. Notifications use `POST /api/discord/notifications` with a message and optional authorized user IDs. See the [local API](api_backend.md) for request schemas.
