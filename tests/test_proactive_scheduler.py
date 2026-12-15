from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Event, RLock
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

from ai.verification import Verification
from app.proactive import Activity, Opportunity, Snapshot
from app.proactive_controls import BusySignals, Controls, quiet
from app.proactive_scheduler import Scheduler
from config.settings import AppSettings


class SchedulerTests(unittest.TestCase):
    def setUp(self):
        folder = TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.path = Path(folder.name) / "state.json"
        self.settings = AppSettings()
        self.settings.proactive.enabled = True
        self.settings.proactive.quiet_hours = False
        config = patch("app.proactive_controls.get_settings", return_value=self.settings)
        config.start()
        self.addCleanup(config.stop)
        self.now = 1_800_000_000
        self.arbiter = Verification()
        self.item = Opportunity("one", "idle", self.now, self.now + 120)
        self.generate = Mock(return_value="Hello")
        self.publish = Mock(return_value=True)
        self.scheduler = self.create()

    def create(self):
        scheduler = Scheduler(self.path, Controls(), clock=lambda: self.now, arbiter=self.arbiter)
        self.addCleanup(scheduler.stop)
        scheduler.configure(True)
        return scheduler

    def snapshot(self, now):
        return (Snapshot(now, Activity(now, True, False, "idle"), model_ready=True,
                         neutral_allowed=True), BusySignals(False, False, False))

    def step(self, scheduler):
        # Hold the condition so the asynchronous worker cannot race this tick.
        with scheduler.condition:
            scheduler.bind(self.snapshot, self.generate, self.publish)
            scheduler._step()

    def test_scheduler_uses_aware_local_time_for_active_snoozes(self):
        # In UTC-05 this instant was Dec 31, 1969. A naive local timestamp
        # can fail in the Windows C runtime even though Unix time is positive.
        self.now = 10000
        self.settings.proactive.snooze_until = 9999
        self.scheduler.submit(Opportunity("early", "idle", self.now, self.now + 120))
        with patch("app.proactive_controls.quiet", wraps=quiet) as check:
            self.step(self.scheduler)
        self.assertEqual(check.call_count, 2)
        for call in check.call_args_list:
            local = call.args[1]
            self.assertIsNotNone(local.utcoffset())
            self.assertEqual(local.timestamp(), self.now)
        self.publish.assert_called_once()

    def test_worker_lifecycle_and_coalescing(self):
        s = self.scheduler
        worker = s.worker
        s.configure(True)
        self.assertIs(s.worker, worker)
        self.assertTrue(s.submit(self.item))
        self.assertTrue(s.submit(self.item))
        self.assertEqual(len(s.queue), 1)
        done = Event()
        self.publish.side_effect = lambda *_: done.set() or True
        s.bind(self.snapshot, self.generate, self.publish)
        self.assertTrue(done.wait(2))
        s.stop()
        self.assertFalse(worker.is_alive())
        self.generate.assert_called_once()
        self.publish.assert_called_once()

    def test_restore_one_winner_and_limits(self):
        s = self.scheduler
        s.submit(self.item)
        s.submit(Opportunity("two", "return", self.now, self.now + 200))
        s.stop()
        restored = self.create()
        self.step(restored)
        self.publish.assert_called_once()
        restored.stop()
        again = self.create()
        self.assertFalse(again.queue)
        self.assertTrue(again.policy.unanswered)
        self.assertEqual(again.policy.last, self.now)
        again.engage()
        again.stop()
        self.assertFalse(self.create().policy.unanswered)
        self.assertNotIn("Hello", self.path.read_text())

    def test_corrupt_or_interrupted_write(self):
        s = self.scheduler
        s.submit(self.item)
        original = self.path.read_bytes()
        with patch("app.proactive_scheduler.os.replace", side_effect=OSError):
            s.remove("one")
        self.assertEqual(original, self.path.read_bytes())
        self.assertTrue(s.failed)
        self.path.write_text("{")
        broken = self.create()
        self.assertTrue(broken.failed)
        self.assertFalse(broken.submit(self.item))
        self.assertEqual(self.path.read_text(), "{")

    def test_sleep_expiry_and_deletion(self):
        s = self.scheduler
        s.submit(self.item)
        s.submit(Opportunity("two", "followup", self.now, self.now + 300))
        s.remove("two")
        s.stop()
        self.now += 200
        restored = self.create()
        self.assertFalse(restored.queue)
        self.step(restored)
        self.generate.assert_not_called()

    def test_preemption_and_late_nonstreaming_result(self):
        started, cancelled = Event(), Event()
        def generate(item, token):
            started.set()
            if token.wait(2):
                cancelled.set()
            return "late"
        s = self.scheduler
        s.bind(self.snapshot, generate, self.publish)
        s.submit(self.item)
        self.assertTrue(started.wait(2))
        with self.arbiter.priority():
            self.assertTrue(cancelled.wait(2))
        s.stop()
        self.publish.assert_not_called()
        self.assertFalse(s.policy.unanswered)

    def test_verification_and_foreground_block_generation(self):
        s = self.scheduler
        self.arbiter.pending = object()
        s.submit(self.item)
        self.step(s)
        self.arbiter.pending = None
        with self.arbiter.priority():
            s.submit(self.item)
            self.step(s)
        self.generate.assert_not_called()

    def test_settings_and_revision_rechecked(self):
        def revoke(*_):
            self.settings.proactive.dnd = True
            return "late"
        self.generate.side_effect = revoke
        self.scheduler.submit(self.item)
        self.step(self.scheduler)
        self.publish.assert_not_called()

    def test_disabled_and_bounded(self):
        s = self.scheduler
        s.LIMIT = 1
        s.submit(self.item)
        self.assertFalse(s.submit(Opportunity("two", "return", self.now, self.now + 300)))
        s.configure(False)
        self.assertFalse(s.submit(self.item))
        self.assertFalse(s.queue)

    def test_no_backend_start(self):
        from ai import llm
        with patch.object(llm, "_DEFAULT_LLM", None), patch.object(llm, "get_default_llm") as start:
            self.assertIsNone(llm.generate_opener("hi", Event()))
            start.assert_not_called()

    def test_live_adapter_cancels_and_never_mutates_history(self):
        import httpx
        from ai import llm
        backend = Mock(spec=llm.LocalLLM)
        backend._owns_client = backend._answered_locally = True
        backend._lock = RLock()
        backend.llm_settings = SimpleNamespace(base_url="http://localhost:8080/v1", model="test", api_key="")
        backend.messages = [{"role": "system", "content": "test persona"}]
        original = list(backend.messages)
        token = Event()

        def lines():
            yield 'data: {"choices":[{"delta":{"content":"Hey!"}}]}'
            yield 'data: {"choices":[{"delta":{},"finish_reason":"stop"}]}'

        def interrupted():
            yield next(lines())
            token.set()
            yield from lines()

        with patch.object(llm, "_DEFAULT_LLM", backend), patch.object(httpx, "stream") as stream:
            response = stream.return_value.__enter__.return_value
            response.iter_lines.side_effect = [lines(), interrupted()]
            self.assertEqual(llm.generate_opener("start", token), "Hey!")
            self.assertIsNone(llm.generate_opener("start", token))
            self.assertEqual(backend.messages, original)
            self.assertEqual(stream.return_value.__exit__.call_count, 2)
            backend.llm_settings.base_url = "https://example.com"
            self.assertIsNone(llm.generate_opener("start", Event()))
            self.assertEqual(stream.call_count, 2)

    def test_direct_input_clears_ephemeral_triggers(self):
        s = self.scheduler
        s.submit(self.item)
        s.submit(Opportunity("two", "followup", self.now + 20, self.now + 90))
        s.engage()
        self.assertEqual(list(s.queue), ["two"])
        s.stop()
        self.assertEqual(list(self.create().queue), ["two"])

    def test_backwards_clock_pauses_delivery(self):
        self.scheduler.submit(self.item)
        self.step(self.scheduler)
        self.scheduler.stop()
        self.now -= 1000
        self.assertTrue(self.create().failed)
