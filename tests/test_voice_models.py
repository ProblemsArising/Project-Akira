from __future__ import annotations

import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from app.voice_models import (
    VoiceModelNotFoundError,
    VoiceModelStore,
    VoiceModelValidationError,
)
from config.settings import get_settings


class VoiceModelStoreTests(unittest.TestCase):
    def setUp(self) -> None:
        self.temporary = tempfile.TemporaryDirectory()
        self.root = Path(self.temporary.name)
        self.settings_file = self.root / "settings.json"
        self.models = self.root / "voice_models"
        self.environment = patch.dict(
            os.environ,
            {"AKIRA_SETTINGS_FILE": str(self.settings_file)},
        )
        self.environment.start()
        get_settings(reload=True)
        self.store = VoiceModelStore(self.models)

    def tearDown(self) -> None:
        self.environment.stop()
        self.temporary.cleanup()

    def test_discovers_nested_models_and_pairs_index(self) -> None:
        voice = self.models / "Akira"
        voice.mkdir(parents=True)
        (voice / "akira_voice.pth").write_bytes(b"model")
        (voice / "added_IVF_akira_voice.index").write_bytes(b"index")

        models = self.store.list_models()

        self.assertEqual(len(models), 1)
        self.assertEqual(models[0].id, "Akira/akira_voice.pth")
        self.assertEqual(models[0].name, "Akira Voice · Akira")
        self.assertTrue(models[0].index_path.endswith("added_IVF_akira_voice.index"))
        self.assertFalse(models[0].active)

    def test_selection_persists_paths_and_enabled_state(self) -> None:
        self.models.mkdir(parents=True)
        model_path = self.models / "voice.pth"
        index_path = self.models / "voice.index"
        model_path.write_bytes(b"model")
        index_path.write_bytes(b"index")

        updated, selected = self.store.select(
            "voice.pth",
            enabled=True,
            pitch_shift=12,
            output_gain=1.35,
        )

        self.assertTrue(updated.rvc.enabled)
        self.assertEqual(updated.rvc.model_path, str(model_path.resolve()))
        self.assertEqual(updated.rvc.index_path, str(index_path.resolve()))
        self.assertEqual(updated.rvc.pitch_shift, 12)
        self.assertEqual(updated.rvc.output_gain, 1.35)
        self.assertEqual(self.store.selected_id(), "voice.pth")
        self.assertTrue(self.store.list_models()[0].active)

        disabled = self.store.disable()
        self.assertFalse(disabled.rvc.enabled)
        self.assertEqual(disabled.rvc.model_path, str(model_path.resolve()))


    def test_rejects_invalid_tune_and_output_gain(self) -> None:
        self.models.mkdir(parents=True)
        (self.models / "voice.pth").write_bytes(b"model")

        with self.assertRaisesRegex(VoiceModelValidationError, "tune"):
            self.store.select("voice.pth", pitch_shift=49)
        with self.assertRaisesRegex(VoiceModelValidationError, "output gain"):
            self.store.select("voice.pth", output_gain=4.01)

    def test_rejects_missing_traversal_and_non_model_paths(self) -> None:
        self.models.mkdir(parents=True)
        (self.root / "outside.pth").write_bytes(b"outside")
        (self.models / "notes.txt").write_text("not a model", encoding="utf-8")

        with self.assertRaises(VoiceModelValidationError):
            self.store.get("../outside.pth")
        with self.assertRaises(VoiceModelNotFoundError):
            self.store.get("missing.pth")
        with self.assertRaises(VoiceModelNotFoundError):
            self.store.get("notes.txt")


if __name__ == "__main__":
    unittest.main()
