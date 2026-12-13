import threading
import unittest
from contextlib import contextmanager
from unittest.mock import Mock

from app.conversation import ConversationService


class VoicePipelineTests(unittest.TestCase):
    def test_recording_slot_reused_only_after_playback(self):
        stages = []
        workers = []
        processing = threading.current_thread()

        def record():
            workers.append(threading.current_thread())
            stages.append("record")
            if len(workers) == 3:
                service.request_stop()
                return None
            return "input.wav"

        def stage(name, value):
            self.assertIs(threading.current_thread(), processing)
            stages.append(name)
            return value

        service = ConversationService(
            recorder=record, transcriber=lambda path: stage("transcribe", "hello"),
            responder=lambda text: stage("reply", "hi"), speaker=lambda text: stage("play", None),
        )
        service.run_voice_loop()
        self.assertEqual(stages, ["record", "transcribe", "reply", "play"] * 2 + ["record"])
        self.assertIsNot(workers[0], processing)
        self.assertEqual(len(set(workers)), 1)
        self.assertFalse(workers[0].is_alive())

    def test_stop_releases_session_while_transcription_blocked(self):
        started, release, closed = threading.Event(), threading.Event(), threading.Event()
        replies = Mock()
        events = []

        @contextmanager
        def session():
            try:
                yield
            finally:
                closed.set()

        def transcribe(path):
            started.set()
            release.wait(5)
            return "stale"

        service = ConversationService(
            recorder=lambda: "input.wav", transcriber=transcribe, responder=replies,
            speaker=Mock(), capture_session=session, on_event=lambda kind, data: events.append(kind),
        )
        service.start_listening()
        try:
            self.assertTrue(started.wait(2))
            service.request_stop()
            self.assertTrue(closed.wait(2))
            self.assertFalse(service.start_listening())
        finally:
            release.set()
            service.stop_listening(wait=True, timeout=2)
        self.assertFalse(service.is_running)
        replies.assert_not_called()
        self.assertIn("voice.transcription.cancelled", events)

    def test_capture_failure_propagates_and_allows_restart(self):
        def record():
            raise RuntimeError("device disconnected")

        service = ConversationService(
            recorder=record, transcriber=str, responder=str, speaker=Mock(),
        )
        for _ in range(2):
            with self.assertRaisesRegex(RuntimeError, "device disconnected"):
                service.run_voice_loop()
            self.assertFalse(service.is_running)

    def test_capture_callback_can_stop_with_wait(self):
        def record():
            service.stop_listening(wait=True)
            return "late.wav"

        transcribe = Mock()
        service = ConversationService(
            recorder=record, transcriber=transcribe, responder=str, speaker=Mock(),
        )
        service.start_listening()
        self.assertTrue(service.wait_until_stopped(timeout=2))
        transcribe.assert_not_called()
