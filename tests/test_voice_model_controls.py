from __future__ import annotations

from pathlib import Path
import tempfile
import unittest

import numpy as np

from audio.rvc import RVCConfigurationError, RVCConverter, RVCModelConfig
from audio.tts import SynthesizedAudio


class _FakeLoader:
    def __init__(self) -> None:
        self.applied: dict[str, object] | None = None

    def apply_conf(self, **kwargs: object) -> None:
        self.applied = kwargs

    def generate_from_cache(self, **_: object) -> tuple[np.ndarray, int]:
        return np.array([0, 20_000, -20_000], dtype=np.int16), 48_000

    def unload_models(self) -> None:
        pass


class VoiceModelControlTests(unittest.TestCase):
    def setUp(self) -> None:
        self.temporary = tempfile.TemporaryDirectory()
        self.model = Path(self.temporary.name) / "voice.pth"
        self.model.write_bytes(b"model")

    def tearDown(self) -> None:
        self.temporary.cleanup()

    def test_tune_is_forwarded_and_output_gain_is_applied(self) -> None:
        loader = _FakeLoader()
        config = RVCModelConfig(
            model_path=self.model,
            pitch_shift=12,
            output_gain=2.0,
        )
        converter = RVCConverter(config, loader_factory=lambda **_: loader)

        converted = converter.convert(
            SynthesizedAudio(np.array([0.0], dtype=np.float32), 16_000)
        )

        self.assertIsNotNone(loader.applied)
        self.assertEqual(loader.applied["pitch_lvl"], 12)
        np.testing.assert_allclose(
            converted.samples,
            np.array([0.0, 1.0, -1.0], dtype=np.float32),
        )

    def test_output_gain_range_is_bounded(self) -> None:
        with self.assertRaisesRegex(RVCConfigurationError, "output_gain"):
            RVCModelConfig(model_path=self.model, output_gain=4.01)


if __name__ == "__main__":
    unittest.main()
