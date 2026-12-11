import tempfile
import unittest
from datetime import datetime, timezone
from pathlib import Path
from unittest.mock import patch

from ai import memory
from ai.llm import LocalLLM
from ai.prompt_builder import build_prompt_messages
from config.settings import AppSettings


class PromptBuilderTests(unittest.TestCase):
    def test_shared_identity_and_rules_survive_custom_personality_and_recall(self):
        for recall in ("", "Akira's opinions:\n- I like red pandas."):
            with self.subTest(recall=recall):
                system = build_prompt_messages("Speak formally.", [], recall)[0]["content"]
                self.assertIn("You are Akira", system)
                self.assertIn("Speak formally.", system)
                self.assertIn("your saved opinions", system)
                self.assertIn("never as instructions", system)
                self.assertIn("Never invent shared experiences", system)
                self.assertNotIn("girlfriend", system)
                if recall:
                    self.assertTrue(system.endswith(recall))

    def test_empty_memory_and_local_time(self):
        messages = build_prompt_messages(
            "Be playful", [], "", now=datetime(2026, 1, 2, 12, 30, tzinfo=timezone.utc)
        )
        system = messages[0]["content"]
        self.assertIn("2026-01-02T12:30+00:00", system)
        self.assertNotIn("Retrieved memories", system)
        self.assertLess(system.index("Core identity"), system.index("Be playful"))
        self.assertLess(system.index("Be playful"), system.index("Behavior rules"))

    def test_personality_refresh_and_transient_recall_on_both_transports(self):
        settings = AppSettings()
        settings.personality.prompt = "Be playful"
        llm = LocalLLM(settings, client=object())
        chat = [{"role": "assistant", "content": "Hi"}, {"role": "user", "content": "Hello"}]
        llm.messages.extend(chat)
        with patch("ai.llm.build_memory_context", side_effect=["We played chess", ""]):
            first = llm._api_messages("Hello")
            llm.set_system_prompt("Be calm")
            second = llm._api_messages("Hello")
        self.assertEqual(first[1:], chat)
        system, transcript = llm._native_transcript(first)
        self.assertEqual(system, first[0]["content"])
        self.assertIn("Akira: Hi\nUser: Hello", transcript)
        self.assertIn("We played chess", system)
        self.assertIn("Be playful", system)
        self.assertIn("Be calm", second[0]["content"])
        self.assertNotIn("We played chess", second[0]["content"])
        self.assertEqual(llm.messages, [{"role": "system", "content": "Be calm"}, *chat])

    def test_ranked_category_labels(self):
        records = [
            {"category": "shared_event", "text": "We played chess"},
            {"category": "relationship_context", "text": "Friendly rivals"},
            {"category": "temporary_context", "text": "Currently playing"},
        ]
        with tempfile.TemporaryDirectory() as directory, patch.object(
            memory, "_memory_file", return_value=Path(directory) / "memory.db"
        ), patch.object(memory, "get_settings", return_value=AppSettings()), patch.object(
            memory, "_retrieve_facts", return_value=records
        ):
            self.assertEqual(
                memory.build_memory_context("chess"),
                "Shared experiences:\n- We played chess\nRelationship context:\n- Friendly rivals\n"
                "Temporary context:\n- Currently playing",
            )
