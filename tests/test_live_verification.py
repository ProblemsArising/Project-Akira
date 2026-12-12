import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from ai.verification import Verification
from config.settings import get_settings, update_settings


class VerificationTests(unittest.TestCase):
    def test_default_upgrade_and_opt_out(self):
        with tempfile.TemporaryDirectory() as directory:
            file = Path(directory) / "settings.json"
            with patch.dict(os.environ, AKIRA_SETTINGS_FILE=str(file)):
                file.write_text(json.dumps({"memory": {"max_turns": 42}}))
                self.assertTrue(get_settings(reload=True).memory.live_verification)
                update_settings({"memory": {"live_verification": False}})
                self.assertFalse(get_settings(reload=True).memory.live_verification)
                self.assertEqual(get_settings().memory.max_turns, 42)
                self.assertEqual(Verification().status()["state"], "disabled")

    @patch("ai.verification.get_settings")
    def test_priority_cancels_stale_results(self, settings):
        from unittest.mock import Mock
        settings.return_value.memory.live_verification = True
        v = Verification()
        apply = Mock()
        with patch("ai.verification.Timer") as timer:
            with v.priority():
                v.schedule(lambda token: v.invalidate(), apply)
                v.schedule(lambda token: True, apply)
                timer.assert_not_called()
            timer.assert_called_once()
            v._run(v.generation)
            apply.assert_not_called()
            v.schedule(lambda token: True, apply)
            self.assertGreater(timer.call_args.args[0], 10)
            with v.priority():
                self.assertIsNone(v.pending)
            self.assertIsNone(v.active)

    def test_disabled_expired_or_switched_drops_job(self):
        from unittest.mock import Mock
        v = Verification()
        check = Mock()
        with patch("ai.verification.Timer"), patch("ai.verification.get_settings") as settings:
            memory = settings.return_value.memory
            memory.live_verification = False
            v.schedule(check, Mock())
            self.assertIsNone(v.pending)
            memory.live_verification = True
            v.schedule(check, Mock())
            saved = v.generation
            v.invalidate()
            v._run(saved)
            v.ttl = -1
            v.schedule(check, Mock())
            v._run(v.generation)
            check.assert_not_called()


class LocalRequestTests(unittest.TestCase):
    def test_loopback_only(self):
        from ai.local_verifier import Endpoint
        from config.settings import AppSettings
        llm = AppSettings().llm
        self.assertEqual(Endpoint.from_chat(llm).host, "127.0.0.1")
        for url in ["https://example.com/v1", "http://localhost.example", "http://user@localhost",
                    "http://192.168.0.1/v1", "http://127.0.0.1/proxy"]:
            llm.base_url = url
            self.assertIsNone(Endpoint.from_chat(llm))

    def test_exact_attribution(self):
        from ai.local_verifier import parse_verdict
        user, reply = "What do you like?", "I adore otters."
        data = dict(verdict="suggest", speaker="assistant", category="akira_opinion",
                    evidence=reply, text=reply)
        self.assertEqual(parse_verdict(json.dumps(data), user, reply).text, reply)
        self.assertIsNone(parse_verdict('{"verdict":"skip"}', user, reply))
        for change in (dict(category="unknown"), dict(speaker="user"), dict(text="I love cats"),
                       dict(evidence=user, text=user), dict(tool="save")):
            with self.assertRaises(ValueError):
                parse_verdict(json.dumps(dict(data, **change)), user, reply)

    def test_request_is_bounded_and_isolated(self):
        from ai.local_verifier import check_local, Endpoint
        from ai.verification import Cancellation
        with patch("ai.local_verifier.HTTPConnection") as client:
            conn = client.return_value
            response = conn.getresponse.return_value.__enter__.return_value
            response.status = 200
            response.read.return_value = b'{"choices":[{"message":{"content":"{\\"verdict\\":\\"skip\\"}"}}]}'
            endpoint = Endpoint("127.0.0.1", 1234, "loaded")
            self.assertIsNone(check_local(endpoint, "a", "b", Cancellation()))
            payload = json.loads(conn.request.call_args.args[2])
            self.assertEqual(len(payload["messages"]), 2)
            self.assertEqual(payload["max_tokens"], 128)
            self.assertEqual(payload["model"], "loaded")
            self.assertEqual(conn.request.call_args.args[:2], ("POST", "/v1/chat/completions"))
            response.status = 302
            with self.assertRaises(ValueError):
                check_local(endpoint, "a", "b", Cancellation())
            self.assertEqual(conn.request.call_count, 2)


class PolicyTests(unittest.TestCase):
    def test_fox_paraphrase_and_evidence(self):
        from ai.local_verifier import Verdict
        from ai.verification_policy import eligible, supported_text
        question = "Which animal is your favorite animal and why?"
        answer = "My pick would be the fox because they're clever."
        self.assertTrue(eligible(question, answer))
        result = Verdict("akira_opinion", "assistant", answer, answer)
        self.assertEqual(supported_text(result, question, answer), "My favorite animal is the fox")
        self.assertIsNone(supported_text(result, question, "Not true. " + answer + " Just kidding."))

    def test_no_checks_for_small_talk_explicit_saves_or_fiction(self):
        from ai.verification_policy import eligible
        for text in ["Hi there", "Remember that I adore cats", "Do you recall our trip?",
                     "I adore cats. Just kidding!", "Imagine we beat Minecraft", "My password is cats"]:
            self.assertFalse(eligible(text, "Okay."), text)
        self.assertTrue(eligible("We finally beat Minecraft together.", "Awesome!"))

    def test_no_speculative_recall_or_partial_negation(self):
        from ai import memory
        from ai.verification_policy import supported_text
        from ai.local_verifier import Verdict
        with tempfile.TemporaryDirectory() as folder, patch.object(
                memory, "_memory_file", return_value=Path(folder) / "memory.db"):
            memory.remember_turn("Do you recall our skydiving trip?", "I love skydiving with you.")
            memory.remember_turn("I like skydiving. Just kidding!", "Cool.")
            self.assertEqual(memory.load_memory()["facts"], [])
            self.assertNotIn("skydiving", memory.build_memory_context("skydiving", recent_turns=4))
        result = Verdict("user_preference", "user", "like tea", "like tea")
        self.assertIsNone(supported_text(result, "I don't like tea", "Good."))

