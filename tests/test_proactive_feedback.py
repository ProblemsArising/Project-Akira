from datetime import datetime, timezone
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from fastapi.testclient import TestClient
from app.api import BackendRuntime, create_app
from app.history import ChatHistoryStore
from app.proactive import Activity, Opportunity, Snapshot
from app.proactive_controls import BusySignals, Controls
from app.proactive_delivery import choose
from config.settings import AppSettings


class FeedbackTests(unittest.TestCase):
    def setUp(self):
        folder = TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.path = Path(folder.name) / "chat.db"
        self.db = ChatHistoryStore(self.path)
        self.cid, self.normal = self.db.record_turn(
            conversation_id=None, user_text="hello", assistant_text="hi", source="text")
        self.first = self.add("game")
        self.second = self.add("book")

    def add(self, topic):
        _, turn = self.db.record_turn(conversation_id=self.cid, user_text="",
                                      assistant_text="Private text", source="proactive", topic=topic)
        self.db.log_decision("idle", "delivered", "eligible", turn_id=turn,
                             context="user_preference", audio=False)
        return turn

    def test_repeat_replace_restart_undo_reset(self):
        for _ in range(3):
            self.db.feedback(self.first, "less")
        self.db.feedback(self.second, "helpful")
        db = ChatHistoryStore(self.path)
        self.assertFalse(db.feedback()["less"])
        self.assertTrue(db.feedback(self.second, "undo")["less"])
        db.feedback(self.first, "avoid")
        self.assertFalse(db.feedback()["less"])
        self.assertEqual(db.feedback()["avoided"], ["game"])
        self.assertFalse(db.feedback(action="reset")["avoided"])

    def test_avoid_survives_recent_window_and_adaptation_toggle(self):
        self.db.feedback(self.first, "avoid")
        for _ in range(6):
            self.add("movie")
        item = Opportunity("idle", "idle", 10, 100)
        self.assertNotEqual(choose(item, self.cid, self.db, "gamer", False).key, "game")
        self.db.feedback(self.first, "undo")
        self.assertEqual(choose(item, self.cid, self.db, "gamer", False).key, "game")

    def test_cooldown_and_permissions(self):
        cfg = AppSettings()
        cfg.proactive.enabled = True
        cfg.proactive.quiet_hours = False
        cfg.proactive.frequency = "custom"
        cfg.proactive.custom_minutes = 1
        policy = Controls()
        policy.last = 100
        state = Snapshot(170, Activity(170, True, False, "idle"), model_ready=True,
                         neutral_allowed=True, less_often=True)
        def check():
            return policy.evaluate([Opportunity("idle", "idle", 150, 300)], state,
                                   BusySignals(False, False, False), datetime.now(timezone.utc))[0]
        with patch("app.proactive_controls.get_settings", return_value=cfg):
            self.assertEqual(check().retry_at, 220)
            cfg.proactive.adapt_frequency = False
            self.assertEqual(check().reason, "eligible")
            cfg.proactive.dnd = True
            self.assertEqual(check().reason, "dnd")
            cfg.proactive.dnd = cfg.proactive.idle = False
            self.assertEqual(check().reason, "permission")

    def test_aggregate_prune_and_cascade(self):
        for _ in range(4):
            self.db.log_decision("idle", "defer", "busy")
        self.assertEqual(self.db.decisions()[0]["count"], 4)
        for _ in range(201):
            self.add("music")
        self.assertEqual(len(self.db.decisions()), 200)
        self.assertEqual(self.db.decisions(self.first), [])
        self.db.feedback(self.first, "avoid")
        self.db.delete_conversation(self.cid)
        self.assertFalse(self.db.decisions())
        self.assertFalse(self.db.feedback()["avoided"])

    def test_api_is_local_and_clear_keeps_history_and_feedback(self):
        runtime = BackendRuntime(history_factory=lambda: self.db)
        with TestClient(create_app(runtime)) as client:
            url = "/api/proactive/decisions"
            action = "/api/proactive/feedback"
            data = client.get(url, params={"turn_id": self.first}).json()
            self.assertNotIn("Private text", str(data))
            self.assertEqual(data["entries"][0]["audio"], 0)
            self.assertEqual(client.post(action, json={"turn_id": self.normal, "action":"avoid"}).status_code, 404)
            self.assertEqual(client.post(action, json={"turn_id": self.first, "action":"avoid"}).status_code, 200)
            self.assertTrue(client.delete(url).is_success)
            self.assertFalse(client.get(url).json()["entries"])
            self.assertEqual(self.db.feedback()["avoided"], ["game"])
            self.assertEqual(len(self.db.get_turns(self.cid)), 3)
            self.assertFalse(runtime.service_loaded)
