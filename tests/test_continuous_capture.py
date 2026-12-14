import threading
import unittest
from unittest.mock import patch

import numpy as np

from audio.capture import ContinuousCapture
from audio.microphone import MicrophoneRecorder


class CaptureTests(unittest.TestCase):
    def setUp(self):
        stream = patch("audio.microphone.sd.InputStream")
        self.factory = stream.start()
        self.addCleanup(stream.stop)
        rate = patch("audio.microphone._supported_input_sample_rate", return_value=48000)
        rate.start()
        self.addCleanup(rate.stop)
        self.recorder = MicrophoneRecorder(input_device=7, frame_ms=20, calibration_seconds=.02,
                                           min_record_seconds=.01, end_silence_seconds=.015)

    def send(self, volume):
        callback = self.factory.call_args.kwargs["callback"]
        frame = np.full((960, 1), volume, dtype=np.float32)
        callback(frame, len(frame), None, False)
        frame.fill(0)  # PortAudio can reuse the source memory immediately.

    @patch("audio.microphone.wav.write")
    def test_two_turns_one_stream_and_no_playback_leak(self, write):
        with self.recorder.session():
            self.assertEqual(self.factory.call_args.kwargs["device"], 7)
            self.assertEqual(self.factory.call_args.kwargs["blocksize"], 960)
            capture = self.recorder._capture
            read = capture.read
            for turn in range(2):
                frames = iter([0, .4, 0] if turn == 0 else [.4, 0])

                def feed(size):
                    self.send(next(frames))
                    return read(size)

                with patch.object(capture, "read", side_effect=feed):
                    self.assertEqual(self.recorder.record(), "input.wav")
                self.send(.9)
                _, rate, data = write.call_args.args
                self.assertEqual(rate, 48000)
                self.assertEqual(len(data), 1920)
                self.assertTrue(12000 < data.max() < 14000)
            self.factory.return_value.close.assert_not_called()
        self.factory.assert_called_once()
        self.factory.return_value.close.assert_called_once()
        self.assertEqual(write.call_count, 2)

    @patch("audio.microphone.wav.write")
    def test_stop_during_speech_and_restart(self, write):
        with self.recorder.session():
            capture = self.recorder._capture
            read = capture.read
            frames = iter([0, .5, None])

            def feed(size):
                volume = next(frames)
                if volume is None:
                    self.recorder.request_stop()
                else:
                    self.send(volume)
                return read(size)

            with patch.object(capture, "read", side_effect=feed):
                self.assertIsNone(self.recorder.record())
            self.factory.return_value.close.assert_called_once()
        write.assert_not_called()
        self.recorder.reset()
        with self.recorder.session():
            self.assertIsNone(self.recorder._capture.noise_floor)
        self.assertEqual(self.factory.call_count, 2)
        self.assertEqual(self.factory.return_value.close.call_count, 2)

    def test_overflow_keeps_recent_frames_and_disconnect_exits(self):
        capture = ContinuousCapture(self.factory, threading.Event(), device=None,
                                    rate=1920, channels=1, frame_size=960)
        self.addCleanup(capture.close)
        with capture.window():
            for value in (.1, .2, .3):
                self.send(value)
            self.assertAlmostEqual(capture.read(960)[0][0, 0], .2)
            self.assertTrue(capture.read(960)[1])
            self.factory.return_value.active = False
            with self.assertRaisesRegex(RuntimeError, "stopped unexpectedly"):
                capture.read(960)

    def test_open_failure_releases_device(self):
        self.factory.return_value.start.side_effect = RuntimeError("busy")
        with self.assertRaisesRegex(RuntimeError, "busy"), self.recorder.session():
            self.fail("Unexpected recording")
        self.factory.return_value.close.assert_called_once()

    def test_listening_loop_closes_stream_on_processing_error(self):
        from app.conversation import ConversationService

        def fail(_):
            raise RuntimeError("transcription error")

        service = ConversationService(
            recorder=lambda: "test.wav", transcriber=fail, responder=str, speaker=print,
            capture_session=self.recorder.session,
        )
        with self.assertRaisesRegex(RuntimeError, "transcription error"):
            service.run_voice_loop()
        self.assertFalse(service.is_listening)
        self.factory.return_value.close.assert_called_once()

    def test_duplex_preserves_continuation_during_transcription(self):
        self.recorder.on_speech = lambda: None
        with self.recorder.session():
            capture = self.recorder._capture
            with capture.window():
                self.send(.5)
                capture.read(960)
            self.send(.7)
            with capture.window(continuation=True):
                data, overflow = capture.read(960)
                self.assertFalse(overflow)
                self.assertAlmostEqual(data[0, 0], .7)

    def test_rolling_evictions_are_not_live_overflows(self):
        self.recorder.on_speech = lambda: None
        with self.recorder.session():
            capture = self.recorder._capture
            with capture.window():
                pass
            for _ in range(400):
                self.send(.2)
            with capture.window(continuation=True):
                self.assertEqual(capture._frames.qsize(), 150)
                self.assertFalse(any(capture.read(960)[1] for _ in range(150)))

    def test_live_overflow_warning_is_session_throttled(self):
        with self.recorder.session(), patch("builtins.print") as log, \
                patch("audio.capture.monotonic", side_effect=[1, 1.1, 3, 10, 11]):
            for _ in range(5):
                self.recorder._capture.warn_overflow()
            self.assertEqual(log.call_count, 2)

    @patch("audio.microphone.wav.write")
    def test_live_speech_interrupts_after_whisper_backlog_and_click(self, write):
        from app.turns import Turns, current_job

        turns = Turns(lambda *_: None)
        self.recorder.on_speech = turns.speech
        self.recorder.reply_active = lambda: turns.active is not None
        with self.recorder.session():
            capture = self.recorder._capture
            capture.noise_floor = .001
            with capture.window():
                pass
            # A slow transcription fills the look-back buffer with stale audio.
            for _ in range(220):
                self.send(.75)
            read = capture.read
            with turns.job(True):
                turns.speaking()
                # An isolated click must leave the follow-up slot available.
                frames = iter([.2, 0] + [.4] * 16 + [0])
                def feed(size):
                    self.send(next(frames))
                    return read(size)
                with patch.object(capture, "read", side_effect=feed):
                    self.assertIsNone(self.recorder.record())
                    self.assertFalse(current_job.get().is_set())
                    self.assertEqual(self.recorder.record(), "input.wav")
                    self.assertTrue(current_job.get().is_set())
                    self.assertEqual(turns.state, "interrupted")
            write.assert_called_once()
            self.assertEqual(len(write.call_args.args[2]), 17 * 960)
