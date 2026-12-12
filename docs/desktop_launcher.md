# Desktop launcher

The native pywebview windows display the same local FastAPI pages as the browser interface.

## Run

Install dependencies and launch:

```powershell
pip install -r requirements.txt
python desktop.py
```

The launcher:

1. Finds an available localhost port.
2. Starts Uvicorn and the existing FastAPI app in a background thread.
3. Waits for `/api/health` to respond.
4. Opens the Chat page in a native pywebview window.
5. Stops FastAPI when the application exits. Closing to the tray keeps it running.

`python server.py` and all `assistant.py` CLI modes remain available.

## Development options

```powershell
python desktop.py --debug
python desktop.py --maximized
python desktop.py --width 1400 --height 900
python desktop.py --port 8123 --server-log-level info
```

The normal launcher selects a free port automatically, so it can run while a
separate development server is already using port 8000.

## Local browser storage

pywebview private mode is disabled so WebUI preferences such as the spoken-reply
toggle persist across launches. On Windows the browser profile is stored under:

```text
%LOCALAPPDATA%\Project Akira\WebView
```

The window loads the loopback UI, which can display private prompts and transcripts. See [data storage and privacy](../README.md#local-data-and-privacy) for network behavior.

## Desktop controls

By default, the [avatar window](avatar_window.md) opens alongside chat. [Window positions](window_persistence.md) are saved independently. If closing the window hides it, use **Quit Project Akira** from the [system tray](system_tray.md) before upgrading. See [Windows startup](windows_startup.md) and the [installer guide](windows_installer.md).
