# Project Akira documentation

Start with the [installation and setup guide](../README.md#download-and-install). These guides cover the source branch. Live model verification requires v0.7.1 or later. Historical release notes describe their respective versions.

For browser testing, run `python server.py` and open `http://127.0.0.1:8000`. The desktop app starts its own server on a free port. Paths beginning with `data/` refer to a source checkout unless otherwise indicated. Installed builds normally use `%LOCALAPPDATA%\Project Akira\Data`.

## Chat and memory

- [Chat page](chat_page.md)
- [Memory, opinions and prompt preview](memory.md)
- [Live model verification and performance checks](live_verification.md)
- [Personality editor](personality_editor.md)
- [Conversation history page](conversation_history_page.md)
- [SQLite chat history](chat_history.md)
- [Discord direct messages](discord.md)

## Setup and desktop

- [Settings page](settings_page.md)
- [Application settings](settings.md)
- [Desktop voice diagnostics](voice_diagnostics.md)
- [Proactive conversation policy (development)](proactive_policy.md)
- [Runtime configuration](runtime_settings.md)
- [Desktop launcher](desktop_launcher.md)
- [System tray](system_tray.md)
- [Remember window sizes and positions](window_persistence.md)
- [Launch Project Akira when Windows starts](windows_startup.md)

## Models and performance

- [Model and backend selector](model_backend_selector.md)
- [Backend health checks](backend_health.md)
- [LM Studio backend](lm_studio_backend.md)
- [Managed llama.cpp runtime](llama_cpp_runtime.md)
- [Managed llama.cpp backend](llama_cpp_backend.md)
- [Managed llama.cpp hardware presets](hardware_presets.md)

## Voice and avatar

- [Audio device selection](audio_devices.md)
- [Audio calibration page](audio_calibration_page.md)
- [Start and stop listening controls](listening_controls.md)
- [Voice-model selector](voice_models.md)
- [Internal RVC inference](rvc_inference.md)
- [Separate avatar window](avatar_window.md)
- [Avatar output backends](avatar_output_backends.md)

## Development

- [FastAPI backend](api_backend.md)
- [WebSocket event system](websocket_events.md)
- [ConversationService](conversation_service.md)
- [Text-message input](text_input.md)
- [LLM backend interface](llm_backend_interface.md)

## Windows packaging

- [PyInstaller Windows build](pyinstaller_build.md)
- [Windows installer](windows_installer.md)

## Release notes

- [Project Akira v0.8.0 — Natural Conversation](release_0.8.0.md)
- [Project Akira v0.7.1 — Live Model Verification](release_0.7.1.md)
- [Project Akira v0.7.0 — Companion Core](release_0.7.0.md)
- [Project Akira v0.6.0 — Built-in Voice Conversion](release_0.6.0.md)
