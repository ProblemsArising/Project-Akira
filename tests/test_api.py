from __future__ import annotations

import os
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from fastapi.testclient import TestClient

from app.api import BackendRuntime, create_app
from app.conversation import ConversationResult
from app.history import ChatHistoryStore
from config.settings import get_settings


class FakeConversationService:
    def __init__(self) -> None:
        self.current_conversation_id: int | None = None
        self.is_running = False
        self.is_listening = False
        self.messages: list[tuple[str, bool]] = []
        self.stop_requested = False
        self.new_conversation_titles: list[str | None] = []
        self.event_listeners = []

    def add_event_listener(self, callback) -> None:
        self.event_listeners.append(callback)

    def _emit(self, event_type: str, data: dict) -> None:
        for callback in tuple(self.event_listeners):
            callback(event_type, data)

    def process_text(
        self,
        text: str,
        *,
        speak: bool = True,
        source: str = "text",
        audio_file: str | None = None,
    ) -> ConversationResult | None:
        self.messages.append((text, speak))
        self._emit(
            "chat.started",
            {"user_text": text, "source": source, "speak": speak},
        )
        if text == "empty":
            self._emit(
                "chat.failed",
                {"user_text": text, "source": source, "reason": "empty_reply"},
            )
            return None
        self.current_conversation_id = self.current_conversation_id or 12
        result = ConversationResult(
            user_text=text,
            reply=f"reply:{text}",
            source="text",
            audio_file=audio_file,
            spoken=speak,
        )
        self._emit(
            "chat.reply_ready",
            {"user_text": text, "reply": result.reply, "source": source},
        )
        self._emit(
            "chat.completed",
            {
                "user_text": text,
                "reply": result.reply,
                "source": source,
                "spoken": speak,
                "conversation_id": self.current_conversation_id,
            },
        )
        return result

    def start_new_conversation(self, title: str | None = None) -> int:
        self.new_conversation_titles.append(title)
        self.current_conversation_id = 99
        self._emit(
            "conversation.changed",
            {"conversation_id": 99, "title": title},
        )
        return 99

    def start_listening(self) -> bool:
        if self.is_running:
            return False
        self.is_running = True
        self.is_listening = True
        self._emit(
            "listening.changed",
            {"is_listening": True, "is_running": True},
        )
        return True

    def stop_listening(
        self,
        *,
        wait: bool = False,
        timeout: float | None = None,
    ) -> bool:
        changed = self.is_listening
        self.is_listening = False
        self.is_running = False
        if changed:
            self._emit(
                "listening.changed",
                {"is_listening": False, "is_running": False},
            )
        return changed

    def request_stop(self) -> None:
        self.stop_requested = True
        self.is_listening = False
        self.is_running = False


class ApiBackendTests(unittest.TestCase):
    def setUp(self) -> None:
        self.temp_directory = tempfile.TemporaryDirectory()
        temp_root = Path(self.temp_directory.name)
        self.settings_file = temp_root / "settings.json"
        self.history_file = temp_root / "history.db"
        self.environment = mock.patch.dict(
            os.environ,
            {
                "AKIRA_SETTINGS_FILE": str(self.settings_file),
                "AKIRA_HISTORY_FILE": str(self.history_file),
            },
        )
        self.environment.start()
        get_settings(reload=True)

        self.fake_service = FakeConversationService()
        self.service_factory_calls = 0

        def service_factory() -> FakeConversationService:
            self.service_factory_calls += 1
            return self.fake_service

        self.history = ChatHistoryStore(self.history_file)
        self.runtime = BackendRuntime(
            service_factory=service_factory,
            history_factory=lambda: self.history,
        )
        self.app = create_app(self.runtime)
        self.client_context = TestClient(self.app)
        self.client = self.client_context.__enter__()

    def tearDown(self) -> None:
        self.client_context.__exit__(None, None, None)
        self.environment.stop()
        self.temp_directory.cleanup()

    def test_live_verification_toggle_applies_immediately(self):
        from ai.verification import verifier
        path = "/api/memories/verification"
        self.assertTrue(self.client.get(path).json()["enabled"])
        before = verifier.generation
        response = self.client.patch("/api/settings", json={
            "changes": {"memory": {"live_verification": False}}
        })
        self.assertEqual(response.status_code, 200, response.text)
        self.assertFalse(response.json()["restart_required"])
        self.assertGreater(verifier.generation, before)
        self.assertEqual(self.client.get(path).json()["state"], "disabled")
        self.assertFalse(get_settings(reload=True).memory.live_verification)

    def test_prompt_preview_is_private_and_does_not_send_chat(self):
        from ai import llm
        from config.settings import AppSettings

        path = "/api/prompt-preview"
        self.assertEqual(self.client.get("/prompt-preview").status_code, 200)
        settings = AppSettings()
        settings.personality.prompt = "Custom style"
        settings.llm.api_key = "secret-key-test"
        client = mock.Mock()
        backend = llm.LocalLLM(settings, client=client)
        with mock.patch.object(llm, "_DEFAULT_LLM", backend), mock.patch.object(
            llm, "build_memory_context", return_value="remembered text"
        ):
            self.assertIsNone(self.client.get(path).json())
            self.assertEqual(self.client.post(path, json={"message": " "}).status_code, 422)
            response = self.client.post(path, json={"message": "Try me"})
            self.assertEqual(response.headers["cache-control"], "no-store")
            self.assertNotIn("secret-key-test", response.text)
            messages = response.json()["messages"]
            self.assertIn("remembered text", messages[0]["content"])
            self.assertEqual(messages[-1], {"role": "user", "content": "Try me"})
            self.assertEqual(len(backend.messages), 1)
            client.chat.completions.create.assert_not_called()
            backend._create_completion(messages, max_tokens=20)
            self.assertEqual(self.client.get(path).json(), response.json())
            backend.reset_short_term_memory()
            self.assertIsNone(self.client.get(path).json())

    def test_native_preview_matches_sent_transcript(self):
        from ai import llm
        from config.settings import AppSettings

        settings = AppSettings()
        settings.llm.backend = "lm_studio"
        settings.llm.reasoning_mode = "off"
        native = mock.Mock()
        backend = llm.LocalLLM(settings, native_client=native)
        with mock.patch.object(llm, "_DEFAULT_LLM", backend), mock.patch.object(
            llm, "build_memory_context", return_value=""
        ), mock.patch("ai.prompt_builder.datetime") as clock:
            clock.now.return_value.astimezone.return_value.isoformat.return_value = "2026-12-11T12:00-05:00"
            backend.load_short_term_history([("Hello", "Hi")])
            draft = llm.prompt_preview("Again")
            native.post.assert_not_called()
            native.post.side_effect = RuntimeError("offline")
            with self.assertRaises(RuntimeError):
                backend.ask("Again")
            sent = native.post.call_args.kwargs["json"]
            self.assertEqual(draft, {key: sent[key] for key in ("model", "system_prompt", "input")})
            self.assertEqual(llm.prompt_preview(), draft)
            backend.load_short_term_history([])
            self.assertIsNone(llm.prompt_preview())

    def test_health_and_status_do_not_load_heavy_service(self) -> None:
        health = self.client.get("/api/health")
        self.assertEqual(health.status_code, 200)
        self.assertEqual(health.json()["status"], "ok")

        runtime_status = self.client.get("/api/status")
        self.assertEqual(runtime_status.status_code, 200)
        self.assertFalse(runtime_status.json()["service_loaded"])
        self.assertEqual(self.service_factory_calls, 0)

    def test_chat_uses_conversation_service(self) -> None:
        response = self.client.post(
            "/api/chat",
            json={"message": "Hello", "speak": False},
        )
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()["reply"], "reply:Hello")
        self.assertFalse(response.json()["spoken"])
        self.assertEqual(response.json()["conversation_id"], 12)
        self.assertEqual(self.fake_service.messages, [("Hello", False)])
        self.assertEqual(self.service_factory_calls, 1)

    def test_chat_rejects_blank_and_empty_model_response(self) -> None:
        blank = self.client.post("/api/chat", json={"message": ""})
        self.assertEqual(blank.status_code, 422)

        empty = self.client.post("/api/chat", json={"message": "empty"})
        self.assertEqual(empty.status_code, 422)
        self.assertIn("usable reply", empty.json()["detail"])

    def test_new_conversation_and_listening_controls(self) -> None:
        conversation = self.client.post(
            "/api/conversations",
            json={"title": "API test"},
        )
        self.assertEqual(conversation.status_code, 201)
        self.assertEqual(conversation.json()["conversation_id"], 99)

        started = self.client.post("/api/listening/start")
        self.assertEqual(started.status_code, 200)
        self.assertTrue(started.json()["changed"])
        self.assertTrue(started.json()["is_listening"])

        duplicate = self.client.post("/api/listening/start")
        self.assertFalse(duplicate.json()["changed"])

        stopped = self.client.post("/api/listening/stop")
        self.assertTrue(stopped.json()["changed"])
        self.assertFalse(stopped.json()["is_listening"])

    def test_history_endpoints_use_sqlite_store(self) -> None:
        conversation_id, _ = self.history.record_turn(
            conversation_id=None,
            user_text="History question",
            assistant_text="History answer",
            source="text",
            spoken=False,
        )

        conversations = self.client.get("/api/conversations")
        self.assertEqual(conversations.status_code, 200)
        self.assertEqual(conversations.json()[0]["id"], conversation_id)
        self.assertEqual(conversations.json()[0]["turn_count"], 1)

        turns = self.client.get(f"/api/conversations/{conversation_id}")
        self.assertEqual(turns.status_code, 200)
        self.assertEqual(turns.json()[0]["user_text"], "History question")
        self.assertEqual(turns.json()[0]["assistant_text"], "History answer")

    def test_duplex_opt_in_and_interrupted_chat(self):
        from app.turns import InterruptedTurn

        self.assertFalse(get_settings().audio.duplex)
        response = self.client.patch("/api/settings", json={"changes": {"audio": {"duplex": True}}})
        self.assertEqual(response.status_code, 200, response.text)
        self.assertTrue(get_settings(reload=True).audio.duplex)
        with mock.patch.object(self.fake_service, "process_text", side_effect=InterruptedTurn):
            response = self.client.post("/api/chat", json={"message": "story"})
        self.assertEqual(response.status_code, 409)
        self.assertEqual(response.json()["detail"], "Reply interrupted")

    def test_saved_mute_overrides_typed_request_and_survives_reload(self):
        def change(enabled):
            result = self.client.patch("/api/settings", json={"changes": {
                "tts": {"speak_replies": enabled}
            }})
            self.assertEqual(result.status_code, 200, result.text)
            self.assertFalse(result.json()["restart_required"])
            self.assertEqual(get_settings(reload=True).tts.speak_replies, enabled)

        def chat(**options):
            result = self.client.post("/api/chat", json={"message": "Hello", **options})
            self.assertEqual(result.status_code, 200, result.text)
            return result.json()["spoken"]

        self.assertTrue(chat())
        change(False)
        self.assertFalse(chat())
        self.assertFalse(chat(speak=True))
        change(True)
        self.assertFalse(chat(speak=False))
        self.assertTrue(chat(speak=True))
        self.assertEqual(self.service_factory_calls, 1)

    def test_settings_endpoint_returns_current_snapshot(self) -> None:
        response = self.client.get("/api/settings")
        self.assertEqual(response.status_code, 200)
        payload = response.json()["settings"]
        self.assertIn("llm", payload)
        self.assertIn("audio", payload)
        self.assertIn("avatar", payload)

    def test_unknown_request_fields_are_rejected(self) -> None:
        response = self.client.post(
            "/api/chat",
            json={"message": "Hello", "unknown": True},
        )
        self.assertEqual(response.status_code, 422)

    def test_websocket_ready_ping_and_status_do_not_load_service(self) -> None:
        with self.client.websocket_connect("/api/events") as websocket:
            ready = websocket.receive_json()
            self.assertEqual(ready["type"], "connection.ready")
            self.assertFalse(ready["data"]["status"]["service_loaded"])
            self.assertEqual(ready["data"]["status"]["event_clients"], 1)
            self.assertEqual(self.service_factory_calls, 0)

            websocket.send_json({"type": "ping", "data": {"id": 7}})
            pong = websocket.receive_json()
            self.assertEqual(pong["type"], "connection.pong")
            self.assertEqual(pong["data"]["echo"], {"id": 7})

            websocket.send_json({"type": "status"})
            snapshot = websocket.receive_json()
            self.assertEqual(snapshot["type"], "status.snapshot")
            self.assertEqual(snapshot["data"]["event_clients"], 1)

    def test_websocket_receives_chat_and_listening_events(self) -> None:
        with self.client.websocket_connect("/api/events") as websocket:
            self.assertEqual(websocket.receive_json()["type"], "connection.ready")

            response = self.client.post(
                "/api/chat",
                json={"message": "Hello websocket", "speak": False},
            )
            self.assertEqual(response.status_code, 200)

            chat_events = [websocket.receive_json() for _ in range(3)]
            self.assertEqual(
                [event["type"] for event in chat_events],
                ["chat.started", "chat.reply_ready", "chat.completed"],
            )
            self.assertEqual(
                chat_events[-1]["data"]["reply"],
                "reply:Hello websocket",
            )

            started = self.client.post("/api/listening/start")
            self.assertTrue(started.json()["changed"])
            listening = websocket.receive_json()
            self.assertEqual(listening["type"], "listening.changed")
            self.assertTrue(listening["data"]["is_listening"])

            conversation = self.client.post(
                "/api/conversations",
                json={"title": "WebSocket test"},
            )
            self.assertEqual(conversation.status_code, 201)
            changed = websocket.receive_json()
            self.assertEqual(changed["type"], "conversation.changed")
            self.assertEqual(changed["data"]["conversation_id"], 99)

        self.assertEqual(self.runtime.events.subscriber_count, 0)

    def test_lifespan_stops_service(self) -> None:
        self.client.get("/api/status")
        _ = self.runtime.service
        self.assertFalse(self.fake_service.stop_requested)

        with mock.patch(
            "ai.llm.invalidate_default_llm",
            return_value=True,
        ) as invalidate, mock.patch(
            "ai.llama_cpp_backend.stop_all_managed_llama_cpp_processes",
            return_value=1,
        ) as stop_managed:
            self.client_context.__exit__(None, None, None)

        self.assertTrue(self.fake_service.stop_requested)
        invalidate.assert_called_once_with()
        stop_managed.assert_called_once_with(timeout=5.0)

        # Avoid closing the same context twice in tearDown.
        self.client_context = _NoopContext()


class _NoopContext:
    def __exit__(self, *args: object) -> None:
        return None


if __name__ == "__main__":
    unittest.main()
