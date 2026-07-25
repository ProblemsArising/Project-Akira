from __future__ import annotations

import os
from pathlib import Path
import tempfile
import unittest
from unittest import mock

from fastapi.testclient import TestClient

from app.api import BackendRuntime, create_app
from app.voice_models import VoiceModelStore
from config.settings import get_settings


class VoiceModelApiTests(unittest.TestCase):
    def setUp(self) -> None:
        self.temporary = tempfile.TemporaryDirectory()
        self.root = Path(self.temporary.name)
        self.settings_file = self.root / "settings.json"
        self.environment = mock.patch.dict(
            os.environ,
            {"AKIRA_SETTINGS_FILE": str(self.settings_file)},
        )
        self.environment.start()
        get_settings(reload=True)

        self.models = self.root / "voice_models"
        self.models.mkdir()
        (self.models / "akira.pth").write_bytes(b"model")
        (self.models / "akira.index").write_bytes(b"index")
        self.store = VoiceModelStore(self.models)
        self.service_calls = 0

        def service_factory():
            self.service_calls += 1
            raise AssertionError("Voice-model selection must not load the conversation service")

        runtime = BackendRuntime(service_factory=service_factory)
        self.store_patch = mock.patch("app.api.VoiceModelStore", return_value=self.store)
        self.store_patch.start()
        self.client_context = TestClient(create_app(runtime))
        self.client = self.client_context.__enter__()

    def tearDown(self) -> None:
        self.client_context.__exit__(None, None, None)
        self.store_patch.stop()
        self.environment.stop()
        self.temporary.cleanup()

    def test_audio_page_injects_selector_assets(self) -> None:
        page = self.client.get("/audio")
        stylesheet = self.client.get("/static/voice-models/styles.css")
        script = self.client.get("/static/voice-models/app.js")

        self.assertEqual(page.status_code, 200)
        self.assertIn('id="voiceModelPanel"', page.text)
        self.assertIn('id="voiceModelTune"', page.text)
        self.assertIn('id="voiceModelOutputGain"', page.text)
        self.assertIn("/static/voice-models/styles.css", page.text)
        self.assertIn("/static/voice-models/app.js", page.text)
        self.assertEqual(stylesheet.status_code, 200)
        self.assertEqual(script.status_code, 200)
        self.assertEqual(self.service_calls, 0)

    def test_lists_selects_and_disables_voice_model(self) -> None:
        listed = self.client.get("/api/voice-models")
        self.assertEqual(listed.status_code, 200)
        self.assertFalse(listed.json()["enabled"])
        self.assertEqual(listed.json()["pitch_shift"], 0)
        self.assertEqual(listed.json()["output_gain"], 1.0)
        self.assertEqual(listed.json()["models"][0]["id"], "akira.pth")

        selected = self.client.post(
            "/api/voice-models/select",
            json={
                "model_id": "akira.pth",
                "enabled": True,
                "pitch_shift": 12,
                "output_gain": 1.35,
            },
        )
        self.assertEqual(selected.status_code, 200)
        self.assertTrue(selected.json()["enabled"])
        self.assertFalse(selected.json()["restart_required"])
        self.assertEqual(selected.json()["pitch_shift"], 12)
        self.assertEqual(selected.json()["output_gain"], 1.35)
        saved = get_settings(reload=True).rvc
        self.assertEqual(saved.model_path, str((self.models / "akira.pth").resolve()))
        self.assertEqual(saved.pitch_shift, 12)
        self.assertEqual(saved.output_gain, 1.35)

        disabled = self.client.post("/api/voice-models/disable")
        self.assertEqual(disabled.status_code, 200)
        self.assertFalse(disabled.json()["enabled"])
        self.assertEqual(disabled.json()["selected_id"], "akira.pth")
        self.assertEqual(self.service_calls, 0)

    def test_unknown_model_returns_404(self) -> None:
        response = self.client.post(
            "/api/voice-models/select",
            json={"model_id": "missing.pth", "enabled": True},
        )
        self.assertEqual(response.status_code, 404)


if __name__ == "__main__":
    unittest.main()
