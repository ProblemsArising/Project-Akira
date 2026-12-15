import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

from app import desktop, voice_report
from app.conversation import ConversationService
from app.turns import current_job
from config.settings import AppSettings
from config.settings_validation import SettingsValidationError, validate_settings_changes


class VoicePolishTests(unittest.TestCase):
    def candidate(self, text, **options):
        def record():
            service._voice_activity()
            return "clip.wav"

        service = ConversationService(recorder=record, responder=Mock(), speaker=Mock(),
                                      transcriber=lambda path: text, duplex=True, **options)
        with service._turns.job(True):
            clip = service._record_voice()
            cancelled = current_job.get().is_set()
        return cancelled, service._transcribe_recording(clip) if clip else None

    def test_silence_only_on_whole_commands(self):
        for words in ("STOP!", "Wait.", "Akira, please stop.", "Hold on"):
            self.assertEqual(self.candidate(words), (True, None))
        for words in ("Wait, explain that", "Stop and tell me why", "Hey Akira"):
            self.assertEqual(self.candidate(words), (True, words))
        self.assertEqual(self.candidate("stopwatch"), (False, None))

    def test_custom_phrases_and_disabled_defaults(self):
        options = dict(silence_commands=["Enough now"], interruption_prefixes=["Kora"])
        self.assertEqual(self.candidate("Enough now!", **options), (True, None))
        self.assertEqual(self.candidate("Kora?", **options), (True, "Kora?"))
        self.assertEqual(self.candidate("Stop!", **options), (False, None))
        self.assertEqual(self.candidate("So...", **options), (False, None))

    def test_idle_speech_still_reaches_model(self):
        respond = Mock(return_value="okay")
        service = ConversationService(recorder=lambda: "a.wav", transcriber=lambda path: "Stop",
                                      responder=respond, speaker=Mock(), duplex=True, on_reply=None)
        service.process_voice_once()
        respond.assert_called_once_with("Stop")

    def test_phrase_validation(self):
        current = AppSettings().to_dict()
        for key, val in (("silence_commands", ["..."]), ("interruption_prefixes", ["a"] * 41),
                         ("sustained_seconds", .3), ("silence_commands", [123])):
            with self.assertRaises(SettingsValidationError):
                validate_settings_changes({"audio": {key: val}}, current)
        valid = {"audio": {"silence_commands": [], "sustained_seconds": 1.5}}
        self.assertEqual(validate_settings_changes(valid, current), valid)

    def test_real_service_report_has_no_chat_or_paths(self):
        with tempfile.TemporaryDirectory() as folder:
            output = Path(folder) / "session.json"
            with voice_report.session(output):
                service = ConversationService(
                    recorder=lambda: "secret.wav", transcriber=lambda path: "secret prompt",
                    responder=lambda text: "secret answer", on_reply=None,
                    speaker=lambda text: service._emit_event("avatar.lipsync.started", {"text": text}),
                )
                service.process_voice_once()
            self.assertIsNone(voice_report.active)
            raw = output.read_text(encoding="utf-8")
            self.assertNotIn("secret", raw)
            metrics = json.loads(raw)
            self.assertEqual(metrics["counts"]["voice_turns"], 1)
            self.assertTrue(metrics["resources"])
            for key in ("final_transcription", "request_to_reply", "reply_to_playback_dispatch"):
                self.assertEqual(metrics["timings"][key]["samples"], 1)
            with self.assertRaises(desktop.DesktopLaunchError):
                with voice_report.session(output):
                    self.fail("Should not overwrite a report")
            self.assertEqual(raw, output.read_text(encoding="utf-8"))

    def test_interruption_reporting(self):
        report = voice_report.VoiceReport()
        with patch("app.voice_report.time.monotonic", side_effect=[1., 1.25, 2., 3., 4.]):
            report.activity()
            report.observe("voice.state", {"state": "interrupted"})
            report.observe("voice.command", {"action": "silence"})
            report.activity()
            report.rejected()
            report.observe("voice.state", {"state": "interrupted"})
        result = report.snapshot()
        self.assertEqual(result["counts"]["interruptions"], 1)
        self.assertEqual(result["counts"]["voice.command"], 1)
        self.assertEqual(result["counts"]["rejected_final_transcripts"], 1)
        self.assertEqual(result["timings"]["activity_threshold_to_interrupt"]["median_ms"], 250)

    def test_no_report_by_default(self):
        self.assertIsNone(desktop.build_parser().parse_args([]).voice_report)
        self.assertEqual(desktop.build_parser().parse_args(["--voice-report", "x.json"]).voice_report,
                         Path("x.json"))
