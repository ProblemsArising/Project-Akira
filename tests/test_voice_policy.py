from dataclasses import asdict
from threading import Event
import unittest
from unittest.mock import Mock

from app.conversation import ConversationService
from app.response_policy import Action, decide
from audio.capture import ContinuousCapture
from config.settings import AudioSettings
from config.settings_validation import SettingsValidationError, validate_settings_changes


class VoicePolicyTests(unittest.TestCase):
    def test_whole_turn_actions(self):
        for prompt, action in [
            ("My favorite color is", Action.WAIT),
            ("Are you listening?", Action.ACKNOWLEDGE),
            ("Guess what?", Action.ASK_FOLLOW_UP),
            ("Pick a topic.", Action.INITIATE),
            ("Thanks, how does this work?", Action.RESPOND),
        ]:
            self.assertEqual(decide(prompt).action, action, prompt)
        self.assertEqual(decide("Thanks!", backchannels=False).action, Action.RESPOND)

    def exercise(self, phrases, **options):
        clips = iter(phrases)
        events = []
        responder = Mock(return_value="Model reply")
        speaker = Mock()

        def record():
            clip = next(clips, None)
            if clip is None:
                if not service._stop_event.wait(2):
                    raise AssertionError("No result")
            return clip

        service = ConversationService(
            recorder=record, transcriber=str, responder=responder, speaker=speaker,
            duplex=True, on_reply=None, on_result=lambda result: service.request_stop(),
            on_event=lambda name, data: events.append((name, data)), **options,
        )
        service.run_voice_loop()
        self.assertEqual(service.voice_state, "idle")
        return responder, speaker, events

    def test_rapid_phrases_form_one_ordered_turn(self):
        respond, speak, events = self.exercise(
            ["My favorite color is", "purple", "What's yours?"], merge_seconds=.25,
        )
        respond.assert_called_once_with("My favorite color is purple. What's yours?")
        speak.assert_called_once_with("Model reply")
        self.assertEqual([d["parts"] for n, d in events if n == "voice.merged"], [2, 3])
        self.assertEqual([d["action"] for n, d in events if n == "voice.policy"], ["WAIT", "RESPOND"])

    def test_muted_ack_bypasses_model_and_audio(self):
        respond, speak, events = self.exercise(["Thanks!"], speech_enabled=lambda: False)
        respond.assert_not_called()
        speak.assert_not_called()
        self.assertIn(("voice.policy", {"action": "ACKNOWLEDGE"}), events)

    def test_ack_does_not_swallow_second_request(self):
        respond, _, _ = self.exercise(["Thanks", "Tell me more."], merge_seconds=.1)
        respond.assert_called_once_with("Thanks. Tell me more.")

    def test_follow_up_after_timeout(self):
        respond, speak, _ = self.exercise(["I wanted to"], continuation_seconds=.05)
        respond.assert_not_called()
        speak.assert_called_once_with("What were you going to say?")

    def test_bounds(self):
        current = {"audio": asdict(AudioSettings())}
        valid = {"audio": {"merge_seconds": 0.0, "backchannels": False}}
        self.assertEqual(validate_settings_changes(valid, current), valid)
        for key, value in (("merge_seconds", -1), ("continuation_seconds", 13),
                           ("interruption_seconds", 0)):
            with self.assertRaises(SettingsValidationError):
                validate_settings_changes({"audio": {key: value}}, current)

    def test_rapid_window_only_keeps_recent_audio(self):
        capture = ContinuousCapture(Mock(), Event(), rate=1000, frame_size=100,
                                    device=None, channels=1, retain=True)
        with capture.window():
            pass
        for i in range(12):
            capture._receive([i], 100, None, None)
        with capture.window(recent_seconds=.2):
            self.assertEqual(capture.read(100), ([10], False))
            self.assertEqual(capture.read(100), ([11], False))
        capture._receive([12], 100, None, None)
        with capture.window():
            capture._receive([13], 100, None, None)
            self.assertEqual(capture.read(100), ([13], False))
