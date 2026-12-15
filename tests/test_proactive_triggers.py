from datetime import datetime
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import Mock, patch

from app.activity_triggers import ActivityTriggers
from app.conversation import ConversationService
from app.followups import Followups, deadline
from app.history import ChatHistoryStore
from app.proactive_controls import Controls
from app.proactive_scheduler import Scheduler
from config.settings import AppSettings
from config.settings_validation import validate_settings_changes, SettingsValidationError


class ActivityTests(unittest.TestCase):
    def setUp(self):
        self.source = ActivityTriggers()
        self.cfg = AppSettings().proactive
        self.cfg.enabled = True

    def sample(self, now, seconds, watched=None, active=()):
        return self.source.sample(now, seconds, watched or {}, active, self.cfg)

    def test_idle_once_until_activity(self):
        self.assertFalse(self.sample(0, 119))
        self.assertEqual(self.sample(5, 124)[0].trigger, "idle")
        self.assertFalse(self.sample(10, 129))
        self.assertFalse(self.sample(15, 0))
        self.assertEqual(self.sample(20, 122)[0].trigger, "idle")

    def test_away_and_return(self):
        self.assertFalse(self.sample(0, 305))
        self.assertFalse(self.sample(5, 1))
        self.assertFalse(self.sample(15, 11))
        self.assertEqual(self.sample(20, 16)[0].trigger, "return")
        self.assertFalse(self.sample(25, 21))
        self.assertFalse(self.sample(30, None))
        self.assertFalse(self.sample(35, 0))
        self.assertFalse(self.sample(50, 15))

    def test_resume_and_speaking_first(self):
        self.sample(0, 330)
        self.assertFalse(self.sample(600, 1))
        self.assertFalse(self.sample(620, 21))
        self.sample(625, 330)
        self.sample(630, 0)
        worker = Scheduler("unused", Controls())
        worker.monitor = self.source
        worker.engage()
        self.assertFalse(self.sample(650, 20))

    def test_debounce_and_privacy(self):
        watched = {"private.exe": "game"}
        self.assertFalse(self.sample(0, 0, watched))
        self.assertFalse(self.sample(5, 0, watched, watched))
        self.assertFalse(self.sample(10, 0, watched))
        self.assertFalse(self.sample(15, 0, watched, watched))
        event = self.sample(25, 0, watched, watched)[0]
        self.assertEqual(event.trigger, "game")
        self.assertTrue(event.key.endswith(":start"))
        self.assertNotIn("private", event.key)
        self.assertFalse(self.sample(30, 0, watched))
        self.assertTrue(self.sample(40, 0, watched)[0].key.endswith(":end"))

    @patch("app.activity_triggers.sys.platform", "win32")
    @patch("app.activity_triggers.idle_seconds", return_value=0)
    @patch("app.activity_triggers.running", return_value=set())
    def test_permission_and_failure(self, running, idle):
        self.cfg.application_names = ["Example.exe"]
        self.source.poll(0, self.cfg)
        running.assert_not_called()
        self.cfg.applications = True
        self.source.poll(5, self.cfg)
        running.assert_called_once_with({"example.exe": "application"})
        running.side_effect = OSError()
        self.assertFalse(self.source.poll(10, self.cfg))
        self.cfg.applications = False
        self.source.poll(15, self.cfg)
        self.assertEqual(running.call_count, 2)
        self.cfg.enabled = False
        self.source.poll(20, self.cfg)
        self.assertEqual(idle.call_count, 4)

    def test_invalid_executable_names(self):
        for name in ["*", "../game.exe", "game", "C:\\example.exe"]:
            with self.assertRaises(SettingsValidationError):
                validate_settings_changes({"proactive": {"game_names": [name]}}, AppSettings().to_dict())


class FollowupTests(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        root = Path(tmp.name)
        self.now = datetime(2026, 12, 15, 14).timestamp()
        self.settings = AppSettings()
        self.settings.proactive.enabled = True
        cfg = patch("app.followups.get_settings", return_value=self.settings)
        cfg.start()
        self.addCleanup(cfg.stop)
        self.worker = Scheduler(root / "pending.json", Controls(), clock=lambda: self.now)
        self.worker.configure(True)
        self.addCleanup(self.worker.stop)
        self.history = ChatHistoryStore(root / "history.db")
        self.service = ConversationService(recorder=Mock(), transcriber=Mock(), speaker=Mock(),
                                           history_store=self.history, on_reply=None,
                                           responder=Mock(return_value="model"))
        self.service._desktop_controls = True
        self.service._followups = Followups(self.worker)

    def say(self, words):
        return self.service.process_text(words, speak=False).reply

    def test_confirm_review_snooze_cancel(self):
        self.assertIn("2026-12-16 15:00", self.say("Follow up on my exam tomorrow at 15:00"))
        self.assertFalse(self.worker.queue)
        self.assertIn("scheduled", self.say("Confirm follow-up."))
        self.assertNotIn("exam", self.worker.path.read_text())
        self.assertIn("exam", self.say("List follow-ups"))
        self.assertIn("14:20", self.say("Snooze follow-up 1 in 20 minutes"))
        self.assertEqual(self.worker.queue["followup:1:1"].due, self.now + 1200)
        self.say("Cancel follow-up 1")
        self.assertFalse(self.worker.queue)

    def test_tentative_plans_and_expiry(self):
        self.assertEqual(self.say("My exam is tomorrow"), "model")
        self.assertIn("When", self.say("Remind me about my exam sometime"))
        self.say("Remind me in 30 minutes to review")
        self.now += 301
        self.say("Confirm follow up")
        self.assertFalse(self.worker.queue)

    def test_source_deletion_and_changed_plans(self):
        self.say("Remind me in 30 minutes to review")
        self.say("Actually my plans changed")
        self.say("Confirm follow-up")
        self.assertFalse(self.worker.queue)
        self.say("Remind me in 30 minutes to review")
        self.say("Confirm follow-up")
        self.assertTrue(self.worker.queue)
        self.worker.forget_conversation(self.service.current_conversation_id)
        self.assertFalse(self.worker.queue)

    def test_reject_past_and_ambiguous_time(self):
        for words in ("today at 13:00", "tomorrow at 3", "in 0 minutes", "tomorrow at 04:00 pm",
                      "in 5 minutes or in 30 minutes"):
            self.assertIsNone(deadline(words, self.now))
