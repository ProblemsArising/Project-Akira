import threading
import unittest
from types import SimpleNamespace
from unittest.mock import Mock, patch

import numpy as np

from audio.partial import PartialTranscripts, decode
from audio.whisper_stt import WhisperTranscriber
from config.settings import AppSettings


class PartialTests(unittest.TestCase):
    def setUp(self):
        self.stop = threading.Event()
        self.text = []
        self.preview = PartialTranscripts(self.text.append, self.stop)
        self.addCleanup(self.preview.close)
        self.frames = [np.zeros((1600, 1), dtype=np.float32)] * 100

    def update(self, seconds, silence=0):
        self.preview.update(self.frames, 16000, seconds, silence)

    @patch("audio.partial.decode", return_value="  hello  ")
    def test_rate_window_and_duplicate_suppression(self, infer):
        self.update(1)
        self.update(1.6, .6)
        infer.assert_not_called()
        self.update(2)
        self.preview.pending.result(timeout=2)
        self.update(2.2)
        self.assertEqual(len(infer.call_args.args[0]), 80)
        self.update(3.9)
        self.assertEqual(infer.call_count, 1)
        self.update(4)
        self.preview.pending.result(timeout=2)
        self.update(4.1)
        self.assertEqual(self.text, ["hello"])

    @patch("audio.partial.decode")
    def test_one_private_check_without_display_previews(self, infer):
        infer.return_value = "wait a second"
        self.preview.publish = None
        confirm = Mock()
        self.preview.update(self.frames, 16000, .7, 0, confirm=confirm)
        self.preview.pending.result(timeout=2)
        self.preview.update(self.frames, 16000, .8, 0, confirm=confirm)
        self.preview.update(self.frames, 16000, 4, 0, confirm=confirm)
        confirm.assert_called_once_with("wait a second")
        self.assertEqual(infer.call_count, 1)
        self.assertFalse(self.text)

    @patch("audio.partial.decode")
    def test_no_backlog_or_late_results(self, infer):
        ready, release = threading.Event(), threading.Event()

        def slow(*args):
            ready.set()
            release.wait(2)
            return "old transcript"

        infer.side_effect = slow
        self.update(2)
        self.assertTrue(ready.wait(1))
        first = self.preview.pending
        self.update(5)
        self.assertIs(self.preview.pending, first)
        self.preview.reset()
        release.set()
        first.result(timeout=2)
        self.update(.3)
        self.assertEqual(self.text, [])
        self.assertEqual(infer.call_count, 1)

    @patch("audio.partial.decode", return_value="discard")
    def test_stop_suppresses_completed_result(self, infer):
        self.update(2)
        self.preview.pending.result(timeout=2)
        self.stop.set()
        self.update(3)
        self.assertEqual(self.text, [])

    @patch("audio.partial.decode", side_effect=RuntimeError("preview failed"))
    def test_failure_disables_only_previews(self, infer):
        self.update(2)
        self.preview.pending.exception(timeout=2)
        self.update(3)
        self.update(6)
        infer.assert_called_once()
        self.assertFalse(self.stop.is_set())
        self.assertEqual(self.text, [])

    @patch("audio.whisper_stt.get_transcriber")
    def test_stereo_48k_converted_to_whisper_mono(self, get):
        frame = np.ones((4800, 2), dtype=np.float32)
        frame[:, 0] = 0
        decode([frame], 48000)
        audio = get.return_value.preview.call_args.args[0]
        self.assertEqual(audio.shape, (1600,))
        self.assertEqual(audio.dtype, np.float32)
        self.assertAlmostEqual(float(audio[800]), .5, places=3)

    def test_same_model_and_separate_final_pass(self):
        settings = AppSettings()
        settings.stt.device = "cpu"
        settings.stt.language = "en"
        factory = Mock()
        factory.return_value.transcribe.side_effect = [
            ([SimpleNamespace(text="draft")], None),
            ([SimpleNamespace(text="final")], None),
        ]
        stt = WhisperTranscriber(settings, model_factory=factory)
        self.assertEqual(stt.preview(np.zeros(100)), "draft")
        self.assertEqual(stt.transcribe("input.wav"), "final")
        factory.assert_called_once()
        draft, final = factory.return_value.transcribe.call_args_list
        self.assertEqual(draft.kwargs["beam_size"], 1)
        self.assertEqual(draft.kwargs["language"], "en")
        self.assertEqual(final.kwargs["beam_size"], settings.stt.beam_size)

    def test_inhale_cannot_submit_okay_but_spoken_okay_is_allowed(self):
        settings = AppSettings()
        settings.stt.device = "cpu"
        factory = Mock()
        stt = WhisperTranscriber(settings, model_factory=factory)
        for duration, expected in ((0, ""), (.35, "Okay.")):
            factory.return_value.transcribe.return_value = (
                [SimpleNamespace(text="Okay.")], SimpleNamespace(duration_after_vad=duration))
            self.assertEqual(stt.preview(np.zeros(16000)), expected)
            self.assertEqual(stt.transcribe("input.wav"), expected)
        for call in factory.return_value.transcribe.call_args_list:
            self.assertTrue(call.kwargs["vad_filter"])
            self.assertEqual(call.kwargs["vad_parameters"]["threshold"], .6)

    def test_numeric_hallucinations_filtered_in_both_passes(self):
        settings = AppSettings()
        settings.stt.device = "cpu"
        factory = Mock()
        stt = WhisperTranscriber(settings, model_factory=factory)
        for text in ("1.0.0.0.0.0.0.0.0", "1.5kg 2.5kg 1kg 1kg 1kg"):
            factory.return_value.transcribe.return_value = (
                [SimpleNamespace(text=text)], SimpleNamespace(language="nn", language_probability=.39))
            self.assertEqual(stt.preview(np.zeros(100)), "")
            self.assertEqual(stt.transcribe("input.wav"), "")

    def test_language_confidence_alone_never_discards_normal_speech(self):
        from audio.whisper_stt import _numeric_loop
        low = SimpleNamespace(language_probability=.31)
        for text in ("Purple.", "1.0.0", "10.0.0.1", "1.5kg", "I lifted 1kg 1kg 1kg 1kg"):
            self.assertFalse(_numeric_loop(text, low))
        self.assertFalse(_numeric_loop("1.5kg 2.5kg 1kg 1kg 1kg", SimpleNamespace(language_probability=.97)))
