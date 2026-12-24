from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import Mock, patch

from ai.memory import opener_facts
from ai.llm import LocalLLM
from ai.verification import Verification
from app.conversation import ConversationService
from app.history import ChatHistoryStore
from app.proactive import Opportunity
from app.proactive_controls import Controls
from app.proactive_delivery import Delivery, choose, preferences, repeated
from app.proactive_scheduler import Scheduler
from config.settings import AppSettings


class DeliveryTests(unittest.TestCase):
    def override(self, name, *args, **kwargs):
        change = patch(name, *args, **kwargs)
        self.addCleanup(change.stop)
        return change.start()

    def setUp(self):
        folder = TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        root = Path(folder.name)
        cfg = self.cfg = AppSettings()
        cfg.proactive.enabled = cfg.tts.speak_replies = True
        cfg.proactive.quiet_hours = False
        for module in ("app.proactive_controls", "app.proactive_delivery"):
            self.override(module + ".get_settings", return_value=cfg)
        self.override("app.proactive_delivery.idle_seconds", return_value=130)
        self.facts = []
        self.load = self.override("ai.memory.opener_facts", return_value=self.facts)
        self.remember = self.override("ai.llm.remember_turn")
        self.backend = LocalLLM(cfg, client=Mock())
        self.backend._answered_locally = True
        self.override("ai.llm._DEFAULT_LLM", self.backend)
        self.generate = self.override("ai.llm.generate_opener", return_value="What game do you enjoy?")
        self.db = ChatHistoryStore(root / "chat.db")
        self.cid = self.db.create_conversation()
        self.events = []
        self.speaker = Mock()
        self.service = ConversationService(
            recorder=Mock(), transcriber=Mock(), responder=lambda text: "Nice!",
            history_store=self.db, conversation_id=self.cid, speaker=self.speaker,
            on_reply=None, on_event=lambda name, data: self.events.append(name),
            load_conversation_context=self.backend.load_short_term_history,
        )
        self.worker = Scheduler(root / "queue.json", Controls(), clock=lambda: 1000,
                                arbiter=Verification())
        self.worker.enabled = True
        self.delivery = Delivery(self.service)
        self.delivery.bind(self.worker)
        self.item = Opportunity("idle", "idle", 990, 1090)

    def run_item(self):
        self.assertTrue(self.worker.submit(self.item))
        self.worker._step()
        return self.db.get_turns(self.cid)

    def test_opener_preserves_attribution_and_both_reply_paths(self):
        turn, = self.run_item()
        self.assertEqual((turn.source, turn.user_text, turn.spoken), ("proactive", "", True))
        self.assertEqual(self.events.count("chat.proactive"), 1)
        self.assertIn("chat.proactive_playback", self.events)
        self.assertNotIn("chat.completed", self.events)
        self.remember.assert_not_called()
        expected = [{"role": "assistant", "content": turn.assistant_text}]
        self.assertEqual(self.backend.messages[1:], expected)
        self.service.activate_conversation(self.cid)
        self.assertEqual(self.backend.messages[1:], expected)
        self.service.process_text("Minecraft", speak=False)
        self.service.process_text("And chess", source="voice", speak=False)
        self.assertEqual([t.source for t in self.db.get_turns(self.cid)], ["proactive", "text", "voice"])
        self.assertTrue(self.db.recent_openers())
        self.db.delete_conversation(self.cid)
        self.assertEqual(self.db.recent_openers(), [])

    def test_muted_text_without_reading_memory(self):
        self.cfg.tts.speak_replies = self.cfg.proactive.memory = False
        self.assertFalse(self.run_item()[0].spoken)
        self.load.assert_not_called()
        self.speaker.assert_not_called()

    def test_proactive_audio_permission(self):
        self.cfg.proactive.speech = False
        self.assertFalse(self.run_item()[0].spoken)
        self.speaker.assert_not_called()

    def test_interrupt_after_display_keeps_one_complete_turn(self):
        def interrupt(reply):
            self.service._voice_activity()
            self.assertFalse(self.service._confirm_speech("so"))
            self.assertTrue(self.service._confirm_speech("stop"))
        self.speaker.side_effect = interrupt
        turn, = self.run_item()
        self.assertFalse(turn.spoken)
        self.assertEqual(turn.assistant_text, self.generate.return_value)
        self.assertIn("chat.proactive_finished", self.events)
        self.assertIsNone(self.service._turns.active)
        self.assertFalse(self.worker.policy.cancel.is_set())

    def test_switch_during_generation(self):
        self.generate.side_effect = lambda *_: self.service.start_new_conversation() and "Hey?"
        self.assertFalse(self.run_item())
        self.assertFalse(self.db.get_turns(self.service.current_conversation_id))

    def test_cancel_before_display(self):
        def cancel(prompt, token):
            token.set()
            return "Hey?"
        self.generate.side_effect = cancel
        self.assertFalse(self.run_item())
        self.assertFalse(self.events)

    def test_filter_and_revalidate_favorite(self):
        fact = dict(category="user_preference", text="My favorite game is chess",
                    status="active", created_at="2026-01-01")
        self.facts.extend([fact, dict(fact, category="shared_event", text="If we played chess"),
                           dict(fact, text="My favorite game is secret"),
                           dict(fact, category="akira_opinion", source="auto"),
                           dict(fact, category="akira_opinion", source="manual", text="My favorite food is rice")])
        for status in ("review", "quarantined", "deleted", "superseded"):
            self.facts.append(dict(fact, status=status))
        self.assertEqual([t.owner for t in preferences()], ["user_preference", "akira_opinion"])
        def change(prompt, token):
            self.assertIn("2026-01-01", prompt)
            self.assertIn("chess", prompt)
            fact.update(text="My favorite game is Go")
            return "Chess?"
        self.generate.side_effect = change
        self.assertFalse(self.run_item())

    def test_deleted_followup_source(self):
        _, tid = self.db.record_turn(conversation_id=self.cid, user_text="Remind me to paint",
                                     assistant_text="Confirm?", source="text")
        self.item = Opportunity(f"followup:{self.cid}:{tid}", "followup", 990, 1090)
        def delete(prompt, token):
            self.assertIn("paint", prompt)
            self.db.delete_conversation(self.cid)
            return "How is painting?"
        self.generate.side_effect = delete
        self.assertFalse(self.run_item())
        self.speaker.assert_not_called()

    def test_diversity_and_personality(self):
        def pick(persona):
            return choose(self.item, self.cid, self.db, persona, False).key
        self.assertEqual(pick("gamer"), "game")
        self.assertEqual(pick("music"), "music")
        self.db.record_turn(conversation_id=self.cid, user_text="", assistant_text="Play a game?",
                            source="proactive", topic="game")
        self.assertNotEqual(pick("gamer"), "game")
        self.assertTrue(repeated("PLAY, a game!", self.db.recent_openers()))

    def test_exhaustion_skips_inference(self):
        self.override("app.proactive_delivery.NEUTRAL", ())
        self.assertFalse(self.run_item())
        self.generate.assert_not_called()

    def test_unsupported_shared_history_is_suppressed(self):
        self.generate.return_value = "Remember when we went skydiving together?"
        self.assertFalse(self.run_item())

    def test_switch_away_and_back_invalidates_generation(self):
        def switch(*_):
            self.service.start_new_conversation()
            self.service.activate_conversation(self.cid)
            return "Hello?"
        self.generate.side_effect = switch
        self.assertFalse(self.run_item())

    def test_permission_revoked_during_generation(self):
        self.facts.append(dict(category="user_preference", text="My favorite game is Go",
                               status="active"))
        def revoke(*_):
            self.cfg.proactive.memory = False
            return "How about Go?"
        self.generate.side_effect = revoke
        self.assertFalse(self.run_item())

    def test_real_store_reads_only_current_favorites_and_manual_opinions(self):
        from ai import memory
        with TemporaryDirectory() as folder, patch(
            "ai.memory._memory_file", return_value=Path(folder) / "memories.db"
        ):
            memory.add_fact("My favorite color is blue")
            memory.add_fact("My favorite color is green")
            memory.save_opinion("My favorite animal is the fox")
            memory.add_fact("We watched a movie together")
            self.assertEqual({f["text"] for f in opener_facts()},
                             {"My favorite color is green", "My favorite animal is the fox"})

    def test_simultaneous_decisions_do_not_mix_context(self):
        self.cfg.tts.speak_replies = False
        self.facts.append(dict(category="user_preference", text="My favorite game is Go", status="active"))
        self.worker.submit(Opportunity("return", "return", 990, 1090, priority=-1))
        turn, = self.run_item()
        self.facts.clear()
        log = self.db.decisions()
        self.assertEqual([(r["trigger_type"], r["reason"]) for r in log],
                         [("idle", "eligible"), ("return", "superseded")])
        self.assertEqual(log[0]["turn_id"], turn.id)
        self.assertEqual(log[0]["context"], "user_preference")
        self.assertNotIn("favorite", str(log))
        self.db.clear_decisions()
        self.assertTrue(self.worker.policy.unanswered)
        self.assertEqual(self.worker.policy.last, 1000)

    def test_log_failure_does_not_retry_delivery(self):
        with patch.object(self.db, "log_decision", side_effect=OSError):
            self.assertEqual(len(self.run_item()), 1)
        self.assertTrue(self.worker.policy.unanswered)
        self.assertFalse(self.worker.queue)
