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

    def test_interrupted_check_backs_off(self):
        from ai.verification import Cancellation
        worker = Verification()
        worker.active = Cancellation()
        with patch("ai.verification.Timer"), patch("ai.verification.get_settings"):
            with worker.priority():
                self.assertTrue(worker.active.stopped.is_set())
            worker.active = None
            worker.schedule(None, None)
            self.assertIsNone(worker.pending)
            self.assertIn("paused", worker.reason)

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
            self.assertEqual(payload["max_tokens"], 24)
            self.assertEqual(payload["model"], "loaded")
            self.assertEqual(conn.request.call_args.args[:2], ("POST", "/v1/chat/completions"))
            self.assertFalse(payload["chat_template_kwargs"]["enable_thinking"])
            self.assertEqual(payload["response_format"]["type"], "json_schema")
            def answer(content):
                response.read.return_value = json.dumps(
                    {"choices": [{"message": {"content": json.dumps(content)}}]}).encode()
                return check_local(endpoint, "I adore tea.", "Nice.", Cancellation())
            result = answer({"pick": "P1"})
            self.assertEqual((result.speaker, result.evidence), ("user", "I adore tea."))
            with self.assertRaises(KeyError):
                answer({"pick": "A1"})
            response.status = 302
            with self.assertRaises(ValueError):
                check_local(endpoint, "a", "b", Cancellation())
            self.assertEqual(conn.request.call_count, 4)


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


from ai import memory
from ai.local_verifier import Endpoint, Verdict


class IntegrationTests(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.service = Verification()
        for context in (patch.object(memory, "_memory_file", return_value=Path(directory.name) / "test.db"),
                        patch.object(memory, "verifier", self.service), patch("ai.verification.Timer"),
                        patch.dict(os.environ, AKIRA_SETTINGS_FILE=str(Path(directory.name) / "config.json"))):
            context.start()
            self.addCleanup(context.stop)
        get_settings(reload=True)
        self.endpoint = Endpoint("127.0.0.1", 1234, "test")

    def queue(self, reply="I adore sea otters."):
        memory.remember_turn("Tell me about animals", reply, endpoint=self.endpoint)
        self.assertIsNotNone(self.service.pending)
        return Verdict("akira_opinion", "assistant", reply, reply)

    def finish(self, verdict):
        with patch.object(memory, "check_local", return_value=verdict):
            self.service._run(self.service.generation)

    def test_pending_evidence_and_edit(self):
        self.finish(self.queue())
        record, = memory.load_memory()["facts"]
        self.assertEqual(record["status"], "review")
        self.assertEqual(record["speaker"], "assistant")
        self.assertEqual(record["evidence"], "I adore sea otters.")
        self.assertNotIn("otters", memory.build_memory_context("otters"))
        memory.review_memory(memory.review_token(record), approve=True, wording="I like river otters")
        self.assertEqual(memory.list_opinions(), ["I like river otters"])
        self.assertIn("river otters", memory.build_memory_context("otters"))

    def test_conflicting_fox_does_not_replace_manual_opinion(self):
        memory.save_opinion("My favorite animal is the cat")
        reply = "I'd have to go with the fox because they are clever."
        memory.remember_turn("What's your favorite animal and why?", reply, endpoint=self.endpoint)
        self.finish(Verdict("akira_opinion", "assistant", reply, reply))
        original, suggestion = memory.load_memory()["facts"]
        self.assertEqual(suggestion["verification"], "Supported by quoted text")
        self.assertTrue(suggestion["conflict"])
        self.assertEqual(memory.list_opinions(), [original["text"]])
        self.assertNotIn("fox", memory.build_memory_context("fox"))

    def test_deleted_rejected_and_forgotten_stay_inactive(self):
        for action in ("delete", "reject", "forget"):
            with self.subTest(action=action):
                memory.clear_memory()
                reply = "I like sea otters."
                verdict = self.queue(reply)
                fact, = memory.load_memory()["facts"]
                token = memory.review_token(fact)
                if action == "reject":
                    memory.review_memory(token, approve=False)
                elif action == "forget":
                    memory.review_memory(token, approve=True)
                    memory.manage_memory(memory.review_token(memory.load_memory()["facts"][0]), "forget")
                else:
                    memory.manage_memory(token, action)
                before = memory.load_memory()
                self.finish(verdict)
                self.assertEqual(memory.load_memory(), before)

    def test_clear_disable_and_edit_while_waiting(self):
        for action in ("edit", "clear", "disable", "session"):
            memory.clear_memory()
            update_settings({"memory": {"live_verification": True}})
            memory.save_opinion("I like apples")
            result = self.queue()
            if action == "edit":
                memory.save_opinion("I prefer pears", "I like apples")
            if action == "clear":
                memory.clear_memory()
            if action == "disable":
                update_settings({"memory": {"live_verification": False}})
            if action == "session":
                self.service.invalidate()
            before = memory.load_memory()
            self.finish(result)
            self.assertEqual(memory.load_memory(), before)

    def test_user_preference_dedup_and_failure_fallback(self):
        memory.save_memory({"turns": [], "facts": []})
        user = "I adore hot tea."
        memory.remember_turn(user, "Cool", endpoint=self.endpoint)
        self.finish(Verdict("user_preference", "user", user, user))
        self.assertEqual(memory.load_memory()["facts"][0]["category"], "user_preference")
        memory.remember_turn(user, "Cool", endpoint=self.endpoint)
        self.assertIsNone(self.service.pending)
        self.queue("I enjoy music.")
        with patch.object(memory, "check_local", side_effect=TimeoutError):
            self.service._run(self.service.generation)
        self.assertEqual(self.service.status()["state"], "unavailable")
        self.assertEqual(len(memory.load_memory()["facts"]), 2)

    def test_memory_pressure_and_connection_refusal(self):
        for error in (MemoryError, ConnectionRefusedError):
            self.queue(f"I adore tea number {error.__name__}.")
            before = memory.load_memory()
            with patch.object(memory, "check_local", side_effect=error) as check:
                self.service._run(self.service.generation)
                check.assert_called_once()
            self.assertEqual(memory.load_memory(), before)
            self.assertEqual(self.service.status()["state"], "unavailable")
            self.assertIsNone(self.service.pending)

    def test_adore_survives_failure_and_interruption(self):
        user = "I adore strawberry lemonade."
        memory.remember_turn(user, "Nice!", endpoint=self.endpoint)
        with patch.object(memory, "check_local", side_effect=TimeoutError("private text")):
            self.service._run(self.service.generation)
        self.service.available(True)
        self.assertIn("timed out", self.service.reason)
        self.assertNotIn("private", self.service.reason)
        memory.remember_turn(user, "Another reply!", endpoint=self.endpoint)
        self.service.invalidate()
        facts = memory.load_memory()["facts"]
        self.assertEqual(len(facts), 1)
        self.assertEqual((facts[0]["category"], facts[0]["status"]), ("user_preference", "review"))
        self.assertIn("strawberry lemonade", facts[0]["text"])
