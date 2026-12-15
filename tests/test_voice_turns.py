from types import SimpleNamespace
import threading
import unittest
from unittest.mock import Mock, patch

import numpy as np

from app.conversation import ConversationService
from app.turns import InterruptedTurn, Turns, checkpoint, current_job, interruption_intent, needs_continuation


class DuplexTests(unittest.TestCase):
    def exercise_overlap(self, phase):
        entered = threading.Event()
        events, responses, spoken, results = [], [], [], []
        count = 0

        def record():
            nonlocal count
            count += 1
            if count == 1:
                return "first"
            if count == 2:
                if not entered.wait(2):
                    raise AssertionError("No concurrent job")
                service._turns.speech()
                return "second"
            service._stop_event.wait(3)

        def respond(text):
            responses.append(text)
            if phase == "thinking" and text == "first":
                entered.set()
                self.assertTrue(current_job.get().wait(2))
            return text + " reply"

        def speak(text):
            if phase == "speaking" and text.startswith("first"):
                entered.set()
                self.assertTrue(current_job.get().wait(2))
                checkpoint()
            spoken.append(text)

        def result(turn):
            results.append(turn)
            if turn.user_text == "second":
                service.request_stop()

        service = ConversationService(
            recorder=record, transcriber=str, responder=respond, speaker=speak,
            duplex=True, merge_seconds=.05, on_result=result, on_reply=None,
            on_event=lambda name, payload: events.append((name, payload)),
        )
        service.run_voice_loop()
        self.assertEqual(responses, ["first", "second"])
        self.assertEqual(spoken, ["second reply"])
        self.assertEqual(results[-1].user_text, "second")
        self.assertTrue(results[-1].spoken)
        states = [data["state"] for name, data in events if name == "voice.state"]
        self.assertIn("interrupted", states)
        self.assertEqual(states[-1], "idle")
        self.assertIsNone(current_job.get())
        self.assertFalse(any(name == "chat.failed" for name, data in events))
        return results

    def test_short_commands_and_sustained_speech(self):
        for text in ("So.", "So, so, so!", "uh oh", "Thanks!", "you", "…"):
            self.assertFalse(interruption_intent(text, sustained=True), text)
        for text in ("Stop!", "Hold on", "Hey Akira", "Please wait", "Tell me something else"):
            self.assertTrue(interruption_intent(text), text)
        self.assertFalse(interruption_intent("Change topics"))
        self.assertTrue(interruption_intent("Change topics", sustained=True))

    def test_noise_during_playback_leaves_room_for_real_interruption(self):
        playing = threading.Event()
        commands = []
        received = threading.Event()
        clips = iter(["story", "cough", "empty", "punctuation", "misheard", "command"])
        transcribe = Mock(side_effect=["Tell a story", "[coughing]", "", "...", "So.", "Stop"])
        respond = Mock(return_value="Reply")

        def record():
            clip = next(clips, None)
            if clip is None:
                self.assertTrue(received.wait(2))
                service.request_stop()
            elif clip != "story":
                self.assertTrue(playing.wait(2))
                self.assertFalse(service._turns.active.is_set())
                service._voice_activity()
                self.assertFalse(service._turns.active.is_set())
            return clip

        def speak(text):
            if not playing.is_set():
                playing.set()
                self.assertTrue(current_job.get().wait(2))
                checkpoint()

        service = ConversationService(
            recorder=record, transcriber=transcribe, responder=respond, speaker=speak,
            duplex=True, on_reply=None,
            on_event=lambda name, data: commands.append(data) if name == "voice.command" else None,
            on_result=lambda result: received.set(),
        )
        service.run_voice_loop()
        self.assertEqual(transcribe.call_count, 6)
        respond.assert_called_once_with("Tell a story")
        self.assertEqual(commands, [{"action": "silence"}])

    def test_early_confirmation_is_scoped_to_original_reply(self):
        service = ConversationService(recorder=Mock(), transcriber=Mock(),
                                      responder=Mock(), speaker=Mock(), duplex=True)
        with service._turns.job(True):
            service._voice_activity()
            service._confirm_speech("[clears throat]")
            self.assertFalse(service._confirm_speech("So."))
            self.assertFalse(current_job.get().is_set())
            service._confirm_speech("Wait a minute")
            self.assertTrue(current_job.get().is_set())
        with service._turns.job(True):
            service._confirm_speech("Old words")
            self.assertFalse(current_job.get().is_set())

    def test_capture_during_generation(self):
        self.assertEqual(len(self.exercise_overlap("thinking")), 1)

    def test_capture_during_playback(self):
        results = self.exercise_overlap("speaking")
        self.assertEqual(len(results), 2)
        self.assertFalse(results[0].spoken)

    def test_semantic_cues(self):
        for fragment in ("My favorite color is...", "I wanted to.", "Wait, because", "Um."):
            self.assertTrue(needs_continuation(fragment), fragment)
        for complete in ("What is an avalanche?", "Thank you.", "I like blueberries.", "Can you?"):
            self.assertFalse(needs_continuation(complete), complete)

    def test_combine_one_followup_before_reply(self):
        clips = iter(["My favorite color is...", "blue."])
        def record():
            value = next(clips, None)
            if value is None:
                service._stop_event.wait(2)
            return value
        respond = Mock(return_value="Nice!")
        service = ConversationService(
            recorder=record, transcriber=str, responder=respond, speaker=Mock(),
            on_reply=None, duplex=True, on_result=lambda result: service.request_stop(),
        )
        service.run_voice_loop()
        respond.assert_called_once_with("My favorite color is blue.")

    def test_stop_during_grace_drops_fragment(self):
        respond = Mock()
        service = ConversationService(
            recorder=lambda: "I wanted to", transcriber=str, responder=respond, speaker=Mock(),
            duplex=True, on_event=lambda name, data: service.request_stop()
            if name == "voice.state" and data["state"] == "waiting" else None,
        )
        service.run_voice_loop()
        respond.assert_not_called()

    def test_cancel_stream_rolls_back_and_closes(self):
        from ai.llm import LocalLLM
        from config.settings import AppSettings

        client = Mock()
        llm = LocalLLM(AppSettings(), client=client)
        llm._owns_client = True
        original = llm.messages.copy()
        turns = Turns(Mock())
        def chunks():
            delta = SimpleNamespace(content="draft")
            part = SimpleNamespace(choices=[SimpleNamespace(delta=delta, finish_reason=None)])
            yield part
            turns.speech()
            yield part

        stream = Mock()
        stream.__iter__ = lambda self: chunks()
        client.chat.completions.create.return_value = stream
        with patch.object(llm, "_api_messages", return_value=[]), patch("ai.llm.remember_turn") as save:
            with turns.job(True), self.assertRaises(InterruptedTurn):
                llm.ask("first")
            save.assert_not_called()
        self.assertEqual(llm.messages, original)
        stream.close.assert_called_once()

    def test_cancel_buffered_device_only(self):
        from audio.tts import SynthesizedAudio, DirectAudioPlayer

        turns = Turns(Mock())
        audio = SynthesizedAudio(samples=np.zeros(16000, dtype=np.float32), sample_rate=16000)
        with patch("audio.tts._prepare_output_audio", return_value=(audio.samples, 16000)), \
                patch("audio.tts.sd.OutputStream", create=True) as device:
            stream = device.return_value.__enter__.return_value
            stream.write.side_effect = lambda data: turns.speech()
            with turns.job(True), self.assertRaises(InterruptedTurn):
                DirectAudioPlayer().play(audio)
            stream.abort.assert_called_once()
            stream.write.assert_called_once()

    def test_streamed_reply_commits_once(self):
        from ai.llm import LocalLLM
        from config.settings import AppSettings
        client = Mock()
        llm = LocalLLM(AppSettings(), client=client)
        llm._owns_client = True
        stream = Mock()
        stream.__iter__ = lambda self: iter([
            SimpleNamespace(choices=[SimpleNamespace(
                delta=SimpleNamespace(content=word), finish_reason=None)])
            for word in ("Hi", " there")
        ])
        client.chat.completions.create.return_value = stream
        turns = Turns(Mock())
        with patch.object(llm, "_api_messages", return_value=[]), patch("ai.llm.remember_turn") as save:
            with turns.job(True):
                self.assertEqual(llm.ask("hello"), "Hi there")
            save.assert_called_once()
            self.assertEqual(save.call_args.args, ("hello", "Hi there"))
        stream.close.assert_called_once()

    def test_cancellation_between_synthesis_and_rvc(self):
        from audio.tts import TextToSpeech
        converter = Mock()
        speaker = TextToSpeech(audio_converter=converter)
        turns = Turns(Mock())
        with patch.object(speaker, "synthesize", side_effect=lambda text: turns.speech()), \
                patch.object(speaker, "play_audio") as play, turns.job(True):
            with self.assertRaises(InterruptedTurn):
                speaker.speak("interrupted")
        converter.convert.assert_not_called()
        play.assert_not_called()

    def test_typed_generation_interrupt_when_listening(self):
        service = ConversationService(
            recorder=lambda: None, transcriber=str, responder=lambda text: service._turns.speech(),
            speaker=Mock(), duplex=True, on_reply=None,
        )
        service._claim_listening(None)
        try:
            with self.assertRaises(InterruptedTurn):
                service.process_text("read a story")
            service._speaker.assert_not_called()
        finally:
            service._finish_listening()

    def test_short_noise_does_not_signal_barge_in(self):
        from audio.microphone import record_audio
        for count, threshold, expected in ((1, .24, 0), (20, .24, 1), (20, .8, 0), (45, .24, 1)):
            callback = Mock()
            sustained = Mock()
            capture = Mock(rate=16000, noise_floor=.001)
            capture.window.return_value.__enter__ = Mock(return_value=capture)
            capture.window.return_value.__exit__ = Mock(return_value=False)
            capture.read.side_effect = [(np.full((480, 1), level), False)
                                        for level in [.5] * count + [0] * 30]
            with patch("audio.microphone.wav.write"):
                record_audio(capture=capture, on_speech=callback, interruption_seconds=threshold,
                             on_sustained=sustained,
                             min_record_seconds=.03, end_silence_seconds=.12)
            self.assertEqual(callback.call_count, expected)
            self.assertEqual(sustained.call_count, int(count == 45))

    def test_unfinished_favorite_waits_and_is_not_submitted_alone(self):
        respond = Mock()
        states = []
        service = ConversationService(
            recorder=Mock(), transcriber=lambda path: "My favorite color is",
            responder=respond, speaker=Mock(), duplex=True,
            on_event=lambda kind, data: states.append(data["state"]) if kind == "voice.state" else None,
        )
        service._pipeline = Mock()
        service._pipeline.continuation.return_value = None
        service._process_recording("test.wav", listening=True)
        self.assertEqual(states, ["transcribing", "waiting", "listening"])
        respond.assert_not_called()

    def test_short_word_can_finish_after_deadline_without_barge_in(self):
        from app.voice_pipeline import VoicePipeline
        from contextlib import nullcontext
        from queue import Empty
        turns = Turns(Mock())
        turns.change("waiting")
        turns.onset()
        pipeline = VoicePipeline(nullcontext, Mock(), threading.Event())
        pipeline._recordings = Mock()
        pipeline._recordings.get.side_effect = [Empty(), "purple.wav"]
        self.assertEqual(pipeline.continuation(turns.voiced, grace=0), "purple.wav")
        self.assertEqual(turns.state, "waiting")
        turns.change("listening")
        turns.begin_capture()
        with turns.job(True):
            turns.onset()
            checkpoint()
