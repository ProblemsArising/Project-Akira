from __future__ import annotations

import json
import sqlite3
import tempfile
import unittest
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

from ai import memory


class MemorySafetyTests(unittest.TestCase):
    def settings(self):
        return SimpleNamespace(
            memory=SimpleNamespace(
                file="unused.json",
                max_turns=300,
                max_facts=200,
                max_context_chars=2500,
                recent_turns=0,
                relevant_limit=10,
            )
        )

    def test_remember_is_only_a_directive_at_statement_start(self):
        self.assertEqual(
            memory._extract_fact_candidates(
                "Of course in the end you won't remember anything... sorry"
            ),
            [],
        )
        self.assertEqual(
            memory._extract_fact_candidates(
                "Remember that the codeword is pineapple."
            ),
            ["The codeword is pineapple"],
        )

    def test_reported_meta_negation_does_not_create_false_preference(self):
        text = (
            "sorry its not like I like using you this way, its just the easiest "
            "to develop. of course in the end you wont remember anything... sorry"
        )
        self.assertEqual(memory._extract_fact_candidates(text), [])

    def test_direct_codeword_statement_is_saved(self):
        self.assertEqual(
            memory._extract_fact_candidates("codeword pineapple"),
            ["The codeword is pineapple"],
        )

    def test_negative_preference_is_preserved(self):
        self.assertEqual(
            memory._extract_fact_candidates("I don't like onions."),
            ["I don't like onions"],
        )

    def test_stable_preference_and_goal_are_extracted(self):
        self.assertEqual(
            memory._extract_fact_candidates(
                "I prefer local models. I want to build Akira into a companion."
            ),
            [
                "I prefer local models",
                "I want to build Akira into a companion",
            ],
        )

    def test_questions_and_temporary_states_are_not_promoted(self):
        self.assertEqual(
            memory._extract_fact_candidates(
                "Do I like local models? I'm tired. I was just testing backends."
            ),
            [],
        )

    def test_legacy_auto_facts_are_quarantined_and_backed_up(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "memories.json"
            path.write_text(
                json.dumps(
                    {
                        "facts": [
                            {
                                "text": "anything... sorry",
                                "source": "auto",
                                "created_at": "2026-07-22T02:10:12",
                                "last_seen": "2026-07-22T02:10:12",
                                "times_seen": 1,
                            },
                            {
                                "text": "The user prefers local models",
                                "source": "manual",
                                "created_at": "2026-07-22T02:10:12",
                                "last_seen": "2026-07-22T02:10:12",
                                "times_seen": 1,
                            },
                        ],
                        "turns": [],
                    }
                ),
                encoding="utf-8",
            )

            with mock.patch.object(memory, "_memory_file", return_value=path), mock.patch.object(
                memory, "get_settings", return_value=self.settings()
            ):
                loaded = memory.load_memory()
                context = memory.build_memory_context("local models")

            self.assertEqual(loaded["schema_version"], 2)
            self.assertEqual(loaded["facts"][0]["status"], "review")
            self.assertEqual(loaded["facts"][1]["status"], "active")
            self.assertNotIn("anything... sorry", context)
            self.assertIn("The user prefers local models", context)
            self.assertEqual(
                len(list(path.parent.glob("memories.pre-memory-safety-*.json"))),
                1,
            )

    def test_sqlite_import_preserves_source_order_metadata_and_clear(self):
        with tempfile.TemporaryDirectory() as directory:
            database = Path(directory) / "memories.db"
            legacy = database.with_suffix(".json")
            original = json.dumps({
                "schema_version": 2,
                "custom": {"language": "日本語"},
                "facts": [{"text": "green tea", "source": "manual", "custom": 42}],
                "turns": [{"user": "first"}, {"user": "second"}],
            }).encode()
            legacy.write_bytes(original)
            with mock.patch.object(memory, "_memory_file", return_value=database):
                first = memory.load_memory()
                self.assertEqual(first, memory.load_memory())
                self.assertEqual(first["facts"][0]["custom"], 42)
                self.assertEqual(first["custom"], {"language": "日本語"})
                self.assertEqual(first["turns"], [{"user": "first"}, {"user": "second"}])
                memory.clear_memory()
                self.assertEqual(memory.load_memory(), memory._blank_memory())
            self.assertEqual(legacy.read_bytes(), original)

    def test_interrupted_import_can_retry_after_repair(self):
        with tempfile.TemporaryDirectory() as directory:
            legacy = Path(directory) / "memories.json"
            legacy.write_text("{", encoding="utf-8")
            with mock.patch.object(memory, "_memory_file", return_value=legacy):
                with self.assertRaises(json.JSONDecodeError):
                    memory.load_memory()
                self.assertEqual(legacy.read_text(encoding="utf-8"), "{")
                legacy.write_text('{"turns": [{"user": "recovered"}]}', encoding="utf-8")
                self.assertEqual(memory.load_memory()["turns"], [{"user": "recovered"}])

    def test_concurrent_first_use_preserves_turns_and_deduplicates_facts(self):
        with tempfile.TemporaryDirectory() as directory:
            legacy = Path(directory) / "memory.json"
            legacy.write_text('{"turns": [{"user": "original"}]}', encoding="utf-8")
            with mock.patch.object(memory, "_memory_file", return_value=legacy), mock.patch.object(
                memory, "get_settings", return_value=self.settings()
            ):
                with ThreadPoolExecutor(max_workers=6) as workers:
                    list(workers.map(lambda i: memory.remember_turn("codeword pineapple", str(i)), range(12)))
                saved = memory.load_memory()
            self.assertEqual(saved["turns"][0], {"user": "original"})
            self.assertCountEqual([t["assistant"] for t in saved["turns"][1:]], map(str, range(12)))
            self.assertEqual(len(saved["facts"]), 1)
            self.assertEqual(saved["facts"][0]["times_seen"], 12)

    def test_existing_sqlite_preference_is_backfilled_on_read(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "memories.db"
            with mock.patch.object(memory, "_memory_file", return_value=path):
                memory.load_memory()
                with closing(sqlite3.connect(path)) as db, db:
                    db.execute("PRAGMA user_version = 0")
                    db.execute("INSERT INTO facts (lookup_key, record) VALUES (?, ?)", (
                        "tea", json.dumps({"kind": "preference", "text": "Tea", "status": "review"})
                    ))
                fact, = memory.load_memory()["facts"]
                self.assertEqual(fact["category"], "user_preference")
                self.assertEqual(fact["status"], "review")
                self.assertEqual(memory.load_memory()["facts"], [fact])

    def test_opinion_edit_persists_without_changing_user_fact(self):
        with tempfile.TemporaryDirectory() as directory, mock.patch.object(
            memory, "_memory_file", return_value=Path(directory) / "memory.db"
        ):
            memory.add_fact("Tea is best")
            memory.save_opinion("Tea is best")
            memory.save_opinion("Coffee is best", previous_text="Tea is best")
            self.assertEqual(memory.list_opinions(), ["Coffee is best"])
            with self.assertRaises(KeyError):
                memory.save_opinion("Water is best", previous_text="Tea is best")
            context = memory.build_memory_context("best")
            self.assertIn("Akira's opinions:\n- Coffee is best", context)
            self.assertIn("Long-term facts/preferences:\n- Tea is best", context)

    def test_provenance_survives_repeat_and_opinion_edit(self):
        with tempfile.TemporaryDirectory() as directory, mock.patch.object(
            memory, "_memory_file", return_value=Path(directory) / "memory.db"
        ):
            memory.remember_turn("Remember that the codeword is pineapple.", "Okay")
            memory.remember_turn("codeword pineapple", "Okay")
            memory.save_opinion("Teal")
            memory.save_opinion("Violet", previous_text="Teal")
            fact, opinion = memory.load_memory()["facts"]
            self.assertTrue(fact["origin_explicit"])
            self.assertFalse(fact["explicit"])
            self.assertEqual(fact["origin_text"], "Remember that the codeword is pineapple")
            self.assertEqual(fact["source_text"], "codeword pineapple")
            self.assertEqual(opinion["origin_text"], "Teal")
            self.assertEqual(opinion["source_text"], "Violet")
            self.assertRegex(opinion["created_at"], r"[+-]\d{2}:\d{2}$")

    def test_importance_persists_and_breaks_relevance_ties(self):
        with tempfile.TemporaryDirectory() as directory, mock.patch.object(
            memory, "_memory_file", return_value=Path(directory) / "memory.db"
        ):
            memory.remember_turn("I like iced tea.", "Okay")
            memory.remember_turn("Remember that I like hot tea.", "Okay")
            memory.remember_turn("I like hot tea.", "Okay")
            iced, hot = memory.load_memory()["facts"]
            self.assertGreater(hot["importance"], iced["importance"])
            self.assertEqual(hot["confidence"], iced["confidence"])
            context = memory.build_memory_context("tea", recent_turns=0, relevant_limit=1)
            self.assertIn("- I like hot tea", context)
            context = memory.build_memory_context("iced tea", recent_turns=0, relevant_limit=1)
            self.assertIn("- I like iced tea", context)

    def test_correction_and_reversal_keep_only_current_codeword_in_memory_context(self):
        with tempfile.TemporaryDirectory() as directory, mock.patch.object(
            memory, "_memory_file", return_value=Path(directory) / "memory.db"
        ):
            memory.remember_turn("codeword pineapple", "Pineapple")
            memory.remember_turn("codeword mango", "Mango")
            old, new = memory.load_memory()["facts"]
            self.assertEqual(old["status"], "superseded")
            self.assertEqual(old["superseded_by"], new["text"])
            self.assertNotIn("pineapple", memory.build_memory_context("codeword").lower())
            memory.remember_turn("codeword pineapple", "Okay")
            restored, replaced = memory.load_memory()["facts"]
            self.assertEqual(restored["status"], "active")
            self.assertNotIn("superseded_by", restored)
            self.assertEqual(replaced["status"], "superseded")

    def test_opposite_preferences_preserve_other_likes_and_opinions(self):
        with tempfile.TemporaryDirectory() as directory, mock.patch.object(
            memory, "_memory_file", return_value=Path(directory) / "memory.db"
        ):
            memory.save_opinion("I like coffee")
            memory.remember_turn("I like coffee. I like tea.", "Okay")
            memory.remember_turn("I don't like coffee.", "Okay")
            facts = memory.load_memory()["facts"]
            self.assertEqual([f["status"] for f in facts], ["active", "superseded", "active", "active"])

    def test_conversation_candidates_are_deduplicated_and_pending(self):
        with tempfile.TemporaryDirectory() as directory, mock.patch.object(
            memory, "_memory_file", return_value=Path(directory) / "memory.db"
        ):
            memory.save_opinion("My favorite color is blue")
            for _ in range(2):
                memory.remember_turn("We played Minecraft together.", "My favorite color is teal.")
            saved, event, opinion = memory.load_memory()["facts"]
            self.assertEqual(event["category"], "shared_event")
            self.assertEqual(opinion["category"], "akira_opinion")
            self.assertEqual(event["status"], "review")
            self.assertEqual(opinion["status"], "review")
            self.assertEqual(memory.list_opinions(), [saved["text"]])
            memory.save_opinion(opinion["text"])
            self.assertIn(opinion["text"], memory.list_opinions())

    def test_questions_and_uncertain_replies_do_not_suggest_opinions(self):
        self.assertEqual(list(memory._conversation_candidates(
            "We played Minecraft together?", "I like blue if it's sunny. My favorite color is teal?"
        )), [])

    def test_short_favorite_answer_and_minecraft_event_are_reviewable(self):
        with tempfile.TemporaryDirectory() as directory, mock.patch.object(
            memory, "_memory_file", return_value=Path(directory) / "memory.db"
        ):
            memory.remember_turn("What's your favorite animal?", "Foxes!")
            memory.remember_turn("We played Minecraft together.", "Cool!")
            opinion, event = memory.load_memory()["facts"]
            self.assertEqual(opinion["text"], "My favorite animal is Foxes")
            self.assertEqual(opinion["source_text"], "Foxes!")
            self.assertEqual(event["category"], "shared_event")
            self.assertEqual((opinion["status"], event["status"]), ("review", "review"))
            self.assertEqual(memory.list_opinions(), [])

    def test_conversational_favorite_answer(self):
        question = "What's your favorite animal?"
        for reply in ("Oh, foxes! They're adorable.", "I'd have to say **foxes** because they're clever.", "foxes 🦊"):
            self.assertEqual(memory._favorite_answer(question, reply), "My favorite animal is foxes")

    def test_recall_question_and_favorite_with_reason(self):
        reply = (
            "I'd have to go with the fox because they are smart and a little bit mischievous. "
            "They have that perfect mix of being clever and slightly playful, which reminds me "
            "of our gaming sessions when we're trying to outsmart each other. "
            "Plus, they're just really cool to watch in action."
        )
        with tempfile.TemporaryDirectory() as directory, mock.patch.object(
            memory, "_memory_file", return_value=Path(directory) / "memory.db"
        ):
            memory.remember_turn("What's your favorite animal and why?", reply)
            for suffix in ("?", ""):
                memory.remember_turn("Remember when we went skydiving together" + suffix,
                                     "You were terrified of the height.")
            opinion, = memory.load_memory()["facts"]
            self.assertEqual(opinion["text"], "My favorite animal is the fox")
            self.assertEqual(opinion["category"], "akira_opinion")
            self.assertEqual(opinion["status"], "review")
            context = memory.build_memory_context("skydiving", recent_turns=5)
            self.assertNotIn("skydiving", context)
            self.assertNotIn("terrified", context)

    def test_explicit_save_still_works_after_recall_question(self):
        self.assertEqual(memory._extract_fact_candidates(
            "Remember my old address? Remember that I live in London."
        ), ["I live in London"])

    def test_red_panda_reply_creates_one_pending_opinion(self):
        reply = (
            "I’d have to go with the red panda. They are just perfectly balanced between "
            "being adorable and slightly chaotic, which is basically my vibe when we're gaming. "
            "Plus, they look like they’re always ready for a snack or a nap."
        )
        with tempfile.TemporaryDirectory() as directory, mock.patch.object(
            memory, "_memory_file", return_value=Path(directory) / "memory.db"
        ):
            memory.remember_turn("What's your favorite animal?", reply)
            memory.remember_turn("What is your favorite animal?", "I would go with the red panda.")
            opinion, = memory.load_memory()["facts"]
            self.assertEqual(opinion["text"], "My favorite animal is the red panda")
            self.assertEqual(opinion["source_text"], reply)
            self.assertEqual(opinion["category"], "akira_opinion")
            self.assertEqual(opinion["status"], "review")

    def test_short_answers_require_clear_favorite_question(self):
        self.assertIsNone(memory._favorite_answer("What did you see?", "Foxes!"))
        self.assertIsNone(memory._favorite_answer("What's your favorite animal?", "Maybe foxes?"))
        self.assertIsNone(memory._favorite_answer("What's your favorite animal?", "I don't know."))

    def test_review_decisions_persist_and_stale_requests_fail(self):
        with tempfile.TemporaryDirectory() as directory, mock.patch.object(
            memory, "_memory_file", return_value=Path(directory) / "memory.db"
        ):
            memory.remember_turn("What's your favorite animal?", "Foxes!")
            memory.remember_turn("We played Minecraft together.", "Fun!")
            opinion, event = memory.load_memory()["facts"]
            token = memory.review_token(opinion)
            self.assertNotIn("Foxes", memory.build_memory_context("animal"))
            memory.review_memory(token, approve=True)
            with self.assertRaises(KeyError):
                memory.review_memory(token, approve=False)
            memory.review_memory(memory.review_token(event), approve=False)
            memory.remember_turn("We played Minecraft together.", "Fun!")
            self.assertEqual(memory.list_opinions(), [opinion["text"]])
            self.assertNotIn("Minecraft", memory.build_memory_context("Minecraft"))
            self.assertEqual(memory.load_memory()["facts"][1]["status"], "rejected")

    def test_forget_restore_and_delete_persistent_memory(self):
        with tempfile.TemporaryDirectory() as directory, mock.patch.object(
            memory, "_memory_file", return_value=Path(directory) / "memory.db"
        ):
            memory.remember_turn("codeword pineapple", "Okay")
            memory.remember_turn("How are you?", "Great")
            original, = memory.load_memory()["facts"]
            token = memory.review_token(original)
            memory.manage_memory(token, "forget")
            memory.remember_turn("codeword pineapple", "Okay")
            self.assertNotIn("pineapple", memory.build_memory_context("codeword"))
            with self.assertRaises(KeyError):
                memory.manage_memory(token, "delete")
            forgotten, = memory.load_memory()["facts"]
            memory.manage_memory(memory.review_token(forgotten), "restore")
            self.assertIn("pineapple", memory.build_memory_context("codeword"))
            restored, = memory.load_memory()["facts"]
            memory.manage_memory(memory.review_token(restored), "delete")
            saved = memory.load_memory()
            self.assertEqual(saved["facts"], [])
            self.assertEqual([t["user"] for t in saved["turns"]], ["How are you?"])

    def test_exports_are_independent_snapshots(self):
        with tempfile.TemporaryDirectory() as directory, mock.patch.object(
            memory, "_memory_file", return_value=Path(directory) / "memory.db"
        ):
            memory.save_opinion("I like café music")
            first = memory.export_memory()
            memory.clear_memory()
            second = memory.export_memory()
            self.assertNotEqual(first, second)
            self.assertEqual(json.loads(first.read_text(encoding="utf-8"))["facts"][0]["text"], "I like café music")
            self.assertEqual(json.loads(second.read_text(encoding="utf-8"))["facts"], [])

    def test_fts_backfills_existing_database_and_ranks_stemmed_matches(self):
        with tempfile.TemporaryDirectory() as directory, mock.patch.object(
            memory, "_memory_file", return_value=Path(directory) / "memory.db"
        ):
            memory.add_fact("I prefer tea")
            memory.add_fact("I enjoy hiking")
            with memory._memory_db(write=True) as db:
                db.execute("PRAGMA user_version = 2")
                db.execute("DROP TABLE memory_fts")
            context = memory.build_memory_context('hike " OR (*)', recent_turns=0)
            self.assertIn("hiking", context)
            self.assertNotIn("tea", context)

    def test_fts_tracks_opinion_edits_forgetting_restoration_and_deletion(self):
        with tempfile.TemporaryDirectory() as directory, mock.patch.object(
            memory, "_memory_file", return_value=Path(directory) / "memory.db"
        ):
            def indexed():
                with memory._memory_db() as db:
                    return [row[0] for row in db.execute("SELECT text FROM memory_fts")]

            memory.save_opinion("Foxes")
            memory.save_opinion("Pandas", previous_text="Foxes")
            self.assertEqual(indexed(), ["Pandas"])
            for action, expected in [("forget", []), ("restore", ["Pandas"]), ("delete", [])]:
                fact, = memory.load_memory()["facts"]
                memory.manage_memory(memory.review_token(fact), action)
                self.assertEqual(indexed(), expected)

    def test_local_embeddings_rank_related_words_and_skip_forgotten_records(self):
        settings = self.settings()
        settings.memory.embeddings_enabled = True
        settings.memory.embedding_model = "test-model"
        settings.memory.embedding_port = 1234
        vectors = {"automobile": [1, 0], "car": [1, 0], "tea": [0, 1]}
        with tempfile.TemporaryDirectory() as directory, mock.patch.object(
            memory, "_memory_file", return_value=Path(directory) / "memory.db"
        ), mock.patch.object(memory, "get_settings", return_value=settings), mock.patch(
            "ai.embeddings._embed", side_effect=lambda port, model, texts: [vectors[t] for t in texts]
        ) as embed:
            memory.add_fact("tea")
            memory.add_fact("car")
            memory.save_opinion("hidden")
            memory.manage_memory(memory.review_token(memory.load_memory()["facts"][-1]), "forget")
            context = memory.build_memory_context("automobile", relevant_limit=1)
            self.assertIn("- car", context)
            self.assertNotIn("tea", context)
            self.assertNotIn("hidden", str(embed.call_args_list))
            embed.reset_mock()
            memory.build_memory_context("automobile")
            embed.assert_called_once_with(1234, "test-model", ["automobile"])

    def test_embedding_failure_uses_fts_and_disabled_search_stays_offline(self):
        settings = self.settings()
        settings.memory.embeddings_enabled = False
        settings.memory.embedding_model = "test-model"
        settings.memory.embedding_port = 1234
        with tempfile.TemporaryDirectory() as directory, mock.patch.object(
            memory, "_memory_file", return_value=Path(directory) / "memory.db"
        ), mock.patch.object(memory, "get_settings", return_value=settings), mock.patch(
            "ai.embeddings._embed", side_effect=TimeoutError
        ) as embed:
            memory.add_fact("hiking")
            memory.add_fact("tea")
            expected = memory.build_memory_context("hike")
            embed.assert_not_called()
            settings.memory.embeddings_enabled = True
            self.assertEqual(memory.build_memory_context("hike"), expected)
            self.assertTrue(embed.called)

    def test_hybrid_recall_combines_disjoint_results_and_boosts_agreement(self):
        settings = self.settings()
        settings.memory.embeddings_enabled = True
        settings.memory.embedding_model = "test-model"
        settings.memory.embedding_port = 1234
        with tempfile.TemporaryDirectory() as directory, mock.patch.object(
            memory, "_memory_file", return_value=Path(directory) / "memory.db"
        ), mock.patch.object(memory, "get_settings", return_value=settings), mock.patch.object(
            memory, "semantic_search"
        ) as search:
            memory.add_fact("automobile")
            memory.add_fact("car")
            memory.add_fact("tea")
            automobile, car, tea = memory.load_memory()["facts"]
            search.return_value = [car]
            context = memory.build_memory_context("automobile", relevant_limit=2)
            self.assertIn("- automobile", context)
            self.assertIn("- car", context)
            self.assertNotIn("- tea", context)
            search.return_value = [car, automobile]
            context = memory.build_memory_context("automobile", relevant_limit=1)
            self.assertIn("- automobile", context)
            self.assertNotIn("- car", context)
            memory.manage_memory(memory.review_token(automobile), "forget")
            self.assertNotIn("automobile", memory.build_memory_context("automobile"))

    def test_hybrid_deduplicates_within_category_and_preserves_opinions(self):
        with tempfile.TemporaryDirectory() as directory, mock.patch.object(
            memory, "_memory_file", return_value=Path(directory) / "memory.db"
        ):
            memory.add_fact("Tea")
            memory.save_opinion("Tea")
            fact, opinion = memory.load_memory()["facts"]
            self.assertEqual(memory._fuse_rankings([fact, fact], [fact, opinion], 3), [fact, opinion])

    def test_ranked_context_keeps_opinion_before_fact_and_drops_long_history(self):
        settings = self.settings()
        ranked = [
            {"text": "I like red pandas.", "category": memory.MemoryCategory.AKIRA_OPINION},
            {"text": "User likes cats."},
        ]
        expected = "Akira's opinions:\n- I like red pandas.\nLong-term facts/preferences:\n- User likes cats."
        with tempfile.TemporaryDirectory() as directory, mock.patch.object(
            memory, "_memory_file", return_value=Path(directory) / "memory.db"
        ), mock.patch.object(memory, "get_settings", return_value=settings), mock.patch.object(
            memory, "_retrieve_facts", return_value=ranked
        ):
            memory.save_memory({"facts": [], "turns": [{"user": "long " * 100}]})
            for limit, result in [(len(expected), expected), (len(expected) - 1, expected.split("\nLong")[0]), (0, "")]:
                settings.memory.max_context_chars = limit
                self.assertEqual(memory.build_memory_context("animals", recent_turns=1), result)

    def test_categories_persist_and_deduplicate_independently(self):
        with tempfile.TemporaryDirectory() as directory, mock.patch.object(
            memory, "_memory_file", return_value=Path(directory) / "memory.db"
        ):
            for category in memory.MemoryCategory:
                memory.add_fact("Tea", category=category)
                memory.add_fact("Tea", category=category)
            facts = memory.load_memory()["facts"]
            self.assertCountEqual([f["category"] for f in facts], list(memory.MemoryCategory))
            self.assertTrue(all(f["times_seen"] == 2 for f in facts))
            memory.remember_turn("I prefer green tea.", "Got it")
            self.assertEqual(memory.load_memory()["facts"][-1]["category"], "user_preference")

    def test_remember_turn_stores_auditable_fact_metadata(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "memories.json"
            with mock.patch.object(memory, "_memory_file", return_value=path), mock.patch.object(
                memory, "get_settings", return_value=self.settings()
            ):
                memory.remember_turn("codeword pineapple", "Got it")
                saved = memory.load_memory()

            fact = saved["facts"][0]
            self.assertEqual(fact["text"], "The codeword is pineapple")
            self.assertEqual(fact["kind"], "reference")
            self.assertEqual(fact["status"], "active")
            self.assertEqual(fact["extraction_version"], 2)
            self.assertEqual(fact["source_text"], "codeword pineapple")
            self.assertGreaterEqual(fact["confidence"], 0.9)


if __name__ == "__main__":
    unittest.main()
