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
