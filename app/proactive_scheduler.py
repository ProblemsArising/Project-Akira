"""One optional deadline worker. Triggers submit timestamps in Unix seconds."""
from __future__ import annotations

import json
import logging
import math
import os
import threading
import time
from dataclasses import asdict, replace
from datetime import datetime, timezone
from pathlib import Path
from tempfile import NamedTemporaryFile

from ai.verification import verifier
from app.proactive import Action, Opportunity
from app.proactive_controls import controls, quiet
from config.settings import _settings_path, get_settings
from app.activity_triggers import ActivityTriggers


class Scheduler:
    LIMIT = 64

    def __init__(self, path, policy, *, clock=time.time, arbiter=verifier):
        self.path = Path(path)
        self.policy = policy
        self.clock = clock
        self.arbiter = arbiter
        self.condition = threading.Condition(policy.lock)
        self.queue = {}
        self.worker = None
        self.enabled = self.failed = False
        self.adapters = None
        self.loaded = False
        self.running_key = None
        self.monitor = None
        self.next_sample = 0

    def bind_local(self, snapshot, build_prompt, publish, after=None, observe=None):
        """Connect the topic and delivery adapters without starting an LLM."""
        def generate(item, cancel):
            from ai.llm import generate_opener
            prompt = build_prompt(item)
            return generate_opener(prompt, cancel) if prompt else None

        self.bind(snapshot, generate, publish, after, observe)

    def bind(self, snapshot, generate, publish, after=None, observe=None):
        """Snapshot returns (Snapshot, BusySignals). Generation must honor cancel."""
        with self.condition:
            self.policy.invalidate()
            self.adapters = snapshot, generate, publish, after, observe
            self.condition.notify_all()

    def _pause(self):
        self.failed = True
        self.policy.invalidate()
        self.condition.notify_all()
        logging.warning("Proactive scheduler paused. Check local scheduler state.")

    def _load(self):
        if self.loaded:
            return
        self.loaded = True
        try:
            data = json.loads(self.path.read_text(encoding="utf-8"))
            if data["version"] != 1 or type(data["unanswered"]) is not bool:
                raise ValueError
            now = self.clock()
            history = data["delivered"]
            if not isinstance(history, dict) or len(history) > self.LIMIT:
                raise ValueError
            if any(not math.isfinite(t) or t < 0 or t > now for t in history.values()):
                raise ValueError
            items = [Opportunity(**row) for row in data["pending"]]
            if len(items) > self.LIMIT or not all(self._valid(item) for item in items):
                raise ValueError
            if len({i.key for i in items}) != len(items):
                raise ValueError
            self.queue = {i.key: i for i in items if i.expires > now}
            self.policy.by_trigger = history
            self.policy.last = max(history.values(), default=float("-inf"))
            self.policy.unanswered = data["unanswered"]
        except FileNotFoundError:
            pass
        except (OSError, ValueError, KeyError, TypeError, OverflowError):
            self._pause()

    @staticmethod
    def _valid(item):
        return (all(isinstance(v, str) and 0 < len(v) <= 128 for v in (item.key, item.trigger))
                and (item.topic is None or isinstance(item.topic, str) and len(item.topic) <= 128)
                and type(item.priority) is int and math.isfinite(item.due)
                and math.isfinite(item.expires) and 0 <= item.due < item.expires)

    def _save(self):
        if self.failed:
            return False
        temp = None
        try:
            data = dict(version=1, delivered=self.policy.by_trigger,
                        unanswered=self.policy.unanswered,
                        pending=[asdict(i) for i in self.queue.values()])
            self.path.parent.mkdir(parents=True, exist_ok=True)
            with NamedTemporaryFile("w", dir=self.path.parent, delete=False, encoding="utf-8") as out:
                temp = out.name
                json.dump(data, out, allow_nan=False)
                out.flush()
                os.fsync(out.fileno())
            os.replace(temp, self.path)
            return True
        except (OSError, ValueError):
            self._pause()
            return False
        finally:
            if temp:
                try:
                    Path(temp).unlink(missing_ok=True)
                except OSError:
                    pass

    def configure(self, enabled):
        with self.condition:
            self.enabled = enabled is True
            if self is scheduler:
                self.monitor = ActivityTriggers() if self.enabled else None
                self.next_sample = 0
                target = _settings_path().with_name("proactive.json")
                if target != self.path:
                    self.policy.invalidate()
                    self.path = target
                    self.loaded = self.failed = False
                    self.queue.clear()
                    self.policy.by_trigger.clear()
                    self.policy.last = float("-inf")
                    self.policy.unanswered = False
            if self.enabled:
                self._load()
                if self.monitor and not self.failed:
                    cfg = get_settings().proactive
                    for key, item in list(self.queue.items()):
                        if item.trigger != "followup" or not cfg.followups or item.expires <= self.clock():
                            self.remove(key)
                if not self.failed and self.worker is None:
                    self.worker = threading.Thread(target=self._loop, name="AkiraScheduler", daemon=True)
                    self.worker.start()
            else:
                self.policy.invalidate()
                if self.queue:
                    self.queue.clear()
                    self._save()
            self.condition.notify_all()

    def stop(self):
        with self.condition:
            self.enabled = False
            self.policy.invalidate()
            worker = self.worker
            self.condition.notify_all()
        if worker and worker is not threading.current_thread():
            worker.join(timeout=1)

    def submit(self, item):
        with self.condition:
            if self.failed or not self.enabled or not self._valid(item) or item.expires <= self.clock():
                return False
            for key in [k for k, old in self.queue.items() if old.expires <= self.clock()]:
                del self.queue[key]
            if item.trigger not in {"followup", "idle", "return", "application", "game"}:
                return False
            if item.key == self.running_key or (len(self.queue) >= self.LIMIT and item.key not in self.queue):
                return False
            self.queue[item.key] = item
            self.condition.notify_all()
            return self._save()

    def remove(self, key):
        with self.condition:
            if self.running_key == key:
                self.policy.invalidate()
            if self.queue.pop(key, None):
                self._save()
            self.condition.notify_all()

    def forget_conversation(self, conversation):
        prefix = f"followup:{conversation}:"
        with self.condition:
            if self.running_key and self.running_key.startswith(prefix):
                self.policy.invalidate()
            for key in list(self.queue):
                if key.startswith(prefix):
                    self.remove(key)

    def engage(self):
        with self.condition:
            if self.monitor:
                self.monitor.idle = True
                self.monitor.returned = None
                self.monitor.away = False
            dirty = self.policy.unanswered
            for key, item in list(self.queue.items()):
                if item.trigger != "followup":
                    del self.queue[key]
                    dirty = True
            self.policy.engage()
            if dirty and self.loaded:
                self._save()
            self.condition.notify_all()

    def _loop(self):
        try:
            while True:
                with self.condition:
                    if not self.enabled or self.failed:
                        self.worker = None
                        return
                    now = self.clock()
                    monitor = self.monitor
                    timeout = None
                    if monitor:
                        cfg = get_settings().proactive
                        if now >= self.next_sample or self.next_sample - now > 5:
                            self.next_sample = now + 5
                            for key, item in list(self.queue.items()):
                                if item.expires <= now:
                                    self.remove(key)
                            local = datetime.fromtimestamp(now, timezone.utc).astimezone()
                            if cfg.manual_busy or quiet(cfg, local) or self.policy.unanswered:
                                monitor.reset()
                            else:
                                for item in monitor.poll(now, cfg):
                                    self.submit(item)
                        timeout = 5
                    if not self.queue or not self.adapters:
                        self.condition.wait(timeout)
                        continue
                    delay = min(i.due for i in self.queue.values()) - now
                    if delay > 0:
                        self.condition.wait(min(delay, timeout or 30))
                        continue
                self._step()
        except Exception:
            with self.condition:
                self._pause()
                self.worker = None

    def _step(self):
        with self.condition:
            now = self.clock()
            items = [i for i in self.queue.values() if i.due <= now or i.expires <= now]
            if now < self.policy.last:
                self._pause()
                return
            if not items or not self.enabled or self.failed or not self.adapters:
                return
            snapshot, generate, publish, after, observe = self.adapters

            def record(decision, result, reason=None):
                if observe:
                    try:
                        observe(decision.candidate.trigger, result, reason or decision.reason)
                    except Exception:
                        logging.warning("Could not record proactive decision.")

            state, signals = snapshot(now)
            results = self.policy.evaluate(items, state, signals, datetime.fromtimestamp(now, timezone.utc).astimezone())
            winner = None
            for result in results:
                item = result.candidate
                self.queue.pop(item.key)
                if result.action != Action.SEND:
                    record(result, result.action.value)
                if result.action == Action.DEFER:
                    self.queue[item.key] = replace(item, due=result.retry_at)
                elif result.action == Action.SEND:
                    winner = result
            # Consume before inference. A crash can skip an opener but cannot replay it.
            if not self._save() or winner is None:
                return
            self.running_key = winner.candidate.key
            cancel = self.policy.cancel
        playback = None
        try:
            with self.arbiter.reserve_proactive(cancel) as granted:
                if not granted:
                    record(winner, "discard", "model_busy")
                    return
                try:
                    reply = generate(winner.candidate, cancel)
                except Exception:
                    record(winner, "discard", "generation_failed")
                    logging.warning("Proactive generation skipped.")
                    return
                with self.condition:
                    if cancel.is_set() or not self.enabled or self.failed:
                        record(winner, "discard", "cancelled")
                        return
                    now = self.clock()
                    state, signals = snapshot(now)
                    if self.policy.deliver(winner, state, signals, datetime.fromtimestamp(now, timezone.utc).astimezone(), reply, publish):
                        playback = self.policy.cancel
                        self._save()
                    else:
                        check = self.policy.last_check
                        record(check, "discard", "publication_skipped" if check.action == Action.SEND else check.reason)
            if playback is not None and after:
                try:
                    after(playback)
                except Exception:
                    logging.warning("Proactive playback skipped.")
        finally:
            with self.condition:
                self.running_key = None
                if self.policy.cancel in (cancel, playback) and self.policy.cancel.is_set():
                    self.policy.invalidate()


scheduler = Scheduler(_settings_path().with_name("proactive.json"), controls)
