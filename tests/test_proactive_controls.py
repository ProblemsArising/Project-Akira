import os
import tempfile
import unittest
from dataclasses import replace
from datetime import datetime
from pathlib import Path
from unittest.mock import Mock, patch

from fastapi.testclient import TestClient

from app.api import create_app, BackendRuntime
from app.conversation import ConversationService
from app.proactive import Action, Activity, Opportunity, Snapshot
from app.proactive_controls import BusySignals, Controls, command, quiet
from config.settings import get_settings, update_settings


class ControlTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        env = patch.dict(os.environ, AKIRA_SETTINGS_FILE=str(Path(tmp.name)/"settings.json"),
                         AKIRA_HISTORY_FILE=str(Path(tmp.name)/"chat.db"))
        env.start()
        self.addCleanup(env.stop)
        get_settings(reload=True)
        self.control = Controls()
        self.free = BusySignals(False, False, False)
        self.local = datetime(2026, 12, 15, 14)
        self.item = Opportunity("one", "idle", 1, 20000)
        self.state = Snapshot(100, Activity(100, True, False, "listening"),
                              neutral_allowed=True, model_ready=True)

    def enable(self, **values):
        update_settings({"proactive": {"enabled": True, **values}})

    def check(self, trigger="idle", signals=None):
        return self.control.evaluate([replace(self.item, trigger=trigger)], self.state,
                                     signals or self.free, self.local)[0]

    def deliver(self, decision, callback, signals=None):
        return self.control.deliver(decision, self.state, signals or self.free, self.local, "Hi", callback)

    def test_permissions_and_defaults(self):
        self.assertEqual(self.check().reason, "disabled")
        self.enable(idle=False, memory=False)
        for trigger in ("idle", "game", "application", "unknown"):
            self.assertEqual(self.check(trigger).reason, "permission")
        self.assertEqual(self.check("return").action, Action.SEND)
        self.item = replace(self.item, topic="private")
        self.state = replace(self.state, valid_topics={"private"})
        self.assertEqual(self.check("followup").reason, "missing_evidence")

    def test_cooldown_counts_only_success(self):
        self.enable()
        approved = self.check()
        self.assertFalse(self.deliver(approved, lambda *_: False))
        self.assertTrue(self.deliver(approved, lambda *_: True))
        self.assertEqual(self.check("return").reason, "unanswered")
        self.control.engage()
        self.assertEqual(self.check("return").retry_at, 1000)
        self.assertEqual(self.check().retry_at, 1900)
        self.enable(frequency="custom", custom_minutes=2)
        self.assertEqual(self.check().retry_at, 340)

    def test_busy_or_unknown_at_delivery(self):
        self.enable()
        publish = Mock()
        approved = self.check()
        for flag in ("call", "recording", "focus"):
            busy = replace(self.free, **{flag: True})
            self.assertEqual(self.check(signals=busy).reason, "busy")
            self.assertFalse(self.deliver(approved, publish, busy))
        self.assertFalse(self.deliver(approved, publish, BusySignals()))
        self.enable(manual_busy=True)
        self.assertFalse(self.deliver(approved, publish))
        publish.assert_not_called()

    def test_late_input_and_audio_permissions(self):
        self.enable()
        first = self.check()
        token = self.control.cancel
        self.control.engage()
        self.assertTrue(token.is_set())
        publish = Mock(return_value=True)
        self.assertFalse(self.deliver(first, publish))
        update_settings({"tts": {"speak_replies": False}})
        self.assertTrue(self.deliver(self.check(), publish))
        publish.assert_called_once_with("Hi", False)

    def test_overnight_and_repeated_clock_hour(self):
        cfg = get_settings().proactive
        for hour, expected in [(22, True), (1, True), (8, False), (21, False)]:
            for fold in (0, 1):
                self.assertEqual(quiet(cfg, self.local.replace(hour=hour, fold=fold)), expected)

    def test_snooze_and_resume_from_chat_and_voice(self):
        self.assertIsNone(command("give me 20 minutes"))
        self.enable()
        service = ConversationService(recorder=Mock(), transcriber=Mock(), responder=Mock(),
                                      speaker=Mock(), on_reply=None)
        service._desktop_controls = True
        with patch("app.proactive_controls.time.time", return_value=self.local.timestamp()):
            service.process_text("Give me 20 minutes.", speak=False)
        cfg = get_settings(reload=True).proactive
        self.assertTrue(quiet(cfg, self.local))
        self.assertFalse(quiet(cfg, self.local.replace(minute=21)))
        service.process_text("Stay quiet until I ask.", source="voice", speak=False)
        self.assertTrue(get_settings(reload=True).proactive.dnd)
        service.process_text("Resume proactive messages.", speak=False)
        self.assertFalse(quiet(get_settings(reload=True).proactive, self.local))
        self.assertIn("how many", command("stay quiet").lower())
        self.assertIsNone(command("stop"))
        service._responder.assert_not_called()

    def test_api_validation_and_revocation(self):
        from app.proactive_controls import controls
        with TestClient(create_app(BackendRuntime())) as client:
            def save(**values):
                return client.patch("/api/settings", json={"changes": {"proactive": values}})
            for invalid in [dict(custom_minutes=0), dict(quiet_start="25:01"), dict(frequency="always")]:
                self.assertEqual(save(**invalid).status_code, 422)
            token = controls.cancel
            result = save(enabled=True, greetings=False, frequency="relaxed")
            self.assertEqual(result.status_code, 200, result.text)
            self.assertTrue(token.is_set())
            self.assertFalse(result.json()["restart_required"])
            self.assertFalse(get_settings(reload=True).proactive.greetings)
