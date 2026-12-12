import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from ai.verification import Verification
from config.settings import get_settings, update_settings


class VerificationTests(unittest.TestCase):
    def test_default_upgrade_and_opt_out(self):
        with tempfile.TemporaryDirectory() as directory:
            file = Path(directory) / "settings.json"
            with patch.dict(os.environ, AKIRA_SETTINGS_FILE=str(file)):
                file.write_text(json.dumps({"memory": {"max_turns": 42}}))
                self.assertTrue(get_settings(reload=True).memory.live_verification)
                update_settings({"memory": {"live_verification": False}})
                self.assertFalse(get_settings(reload=True).memory.live_verification)
                self.assertEqual(get_settings().memory.max_turns, 42)
                self.assertEqual(Verification().status()["state"], "disabled")

    @patch("ai.verification.get_settings")
    def test_priority_cancels_stale_results(self, settings):
        from unittest.mock import Mock
        settings.return_value.memory.live_verification = True
        v = Verification()
        apply = Mock()
        with patch("ai.verification.Timer") as timer:
            with v.priority():
                v.schedule(lambda token: v.invalidate(), apply)
                v.schedule(lambda token: True, apply)
                timer.assert_not_called()
            timer.assert_called_once()
            v._run(v.generation)
            apply.assert_not_called()
            v.schedule(lambda token: True, apply)
            self.assertGreater(timer.call_args.args[0], 10)
            with v.priority():
                self.assertIsNone(v.pending)
            self.assertIsNone(v.active)

    def test_disabled_expired_or_switched_drops_job(self):
        from unittest.mock import Mock
        v = Verification()
        check = Mock()
        with patch("ai.verification.Timer"), patch("ai.verification.get_settings") as settings:
            memory = settings.return_value.memory
            memory.live_verification = False
            v.schedule(check, Mock())
            self.assertIsNone(v.pending)
            memory.live_verification = True
            v.schedule(check, Mock())
            saved = v.generation
            v.invalidate()
            v._run(saved)
            v.ttl = -1
            v.schedule(check, Mock())
            v._run(v.generation)
            check.assert_not_called()
