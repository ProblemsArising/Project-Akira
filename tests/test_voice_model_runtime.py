from __future__ import annotations

import sys
import types
import unittest
from unittest.mock import Mock, patch

from app.conversation import _create_rvc_converter
from config.settings import AppSettings


class VoiceModelRuntimeTests(unittest.TestCase):
    def test_disabled_conversion_does_not_import_runtime(self) -> None:
        settings = AppSettings()
        with patch.dict(sys.modules, {"audio.rvc": None}):
            self.assertIsNone(_create_rvc_converter(settings))

    def test_selected_settings_build_converter_configuration(self) -> None:
        settings = AppSettings()
        settings.rvc.enabled = True
        settings.rvc.model_path = "C:/voices/akira.pth"
        settings.rvc.index_path = "C:/voices/akira.index"
        settings.rvc.pitch_shift = 12
        settings.rvc.output_gain = 1.35
        settings.rvc.only_cpu = True
        settings.rvc.hubert_path = "C:/voices/hubert.pt"

        config_type = Mock(name="RVCModelConfig")
        converter_type = Mock(name="RVCConverter")
        fake_rvc = types.SimpleNamespace(
            RVCModelConfig=config_type,
            RVCConverter=converter_type,
        )
        with patch.dict(sys.modules, {"audio.rvc": fake_rvc}):
            converter = _create_rvc_converter(settings)

        config_type.assert_called_once_with(
            model_path="C:/voices/akira.pth",
            index_path="C:/voices/akira.index",
            only_cpu=True,
            pitch_algorithm="rmvpe+",
            pitch_shift=12,
            output_gain=1.35,
            index_influence=0.66,
            median_filter_radius=3,
            envelope_ratio=0.25,
            consonant_protection=0.33,
        )
        converter_type.assert_called_once_with(
            config_type.return_value,
            hubert_path="C:/voices/hubert.pt",
            rmvpe_path=None,
        )
        self.assertIs(converter, converter_type.return_value)

    def test_enabled_conversion_requires_selection(self) -> None:
        settings = AppSettings()
        settings.rvc.enabled = True
        with self.assertRaisesRegex(RuntimeError, "no voice model is selected"):
            _create_rvc_converter(settings)


if __name__ == "__main__":
    unittest.main()
