"""Live consent and rate limits. Scheduling and actual delivery live downstream."""
from __future__ import annotations

from dataclasses import dataclass, replace
from datetime import datetime
import re
import threading
import time

from app.proactive import Action, Snapshot, decide, recheck
from config.settings import PROACTIVE_GAPS, get_settings, update_settings


@dataclass(frozen=True)
class BusySignals:
    call: bool | None = None
    recording: bool | None = None
    focus: bool | None = None

    def combined(self, activity_busy, manual):
        signals = (activity_busy, self.call, self.recording, self.focus, manual)
        if any(value is True for value in signals):
            return True
        return False if all(value is False for value in signals) else None


def quiet(settings, local: datetime):
    if settings.dnd is not False or (settings.snooze_until > 0 and settings.snooze_until > local.timestamp()):
        return True
    if settings.quiet_hours is False:
        return False
    start, end = settings.quiet_start, settings.quiet_end
    clock = local.strftime("%H:%M")
    return start <= clock < end if start < end else clock >= start or clock < end


class Controls:
    def __init__(self):
        self.lock = threading.RLock()
        self.last = float("-inf")
        self.by_trigger = {}
        self.unanswered = False
        self.generation = 0
        self.input_revision = None
        self.cancel = threading.Event()

    def invalidate(self):
        with self.lock:
            self.generation += 1
            self.cancel.set()
            self.cancel = threading.Event()

    def engage(self):
        with self.lock:
            self.unanswered = False
            self.invalidate()

    def _snapshot(self, state: Snapshot, signals: BusySignals, local: datetime):
        if self.input_revision is not None and self.input_revision != state.revision:
            self.invalidate()
        self.input_revision = state.revision
        cfg = get_settings().proactive
        gap = 60 * PROACTIVE_GAPS.get(cfg.frequency, cfg.custom_minutes)
        if cfg.adapt_frequency and state.less_often:
            gap = min(86400, gap * 2)
        permitted = {key for key, flag in (
            ("idle", cfg.idle), ("return", cfg.greetings), ("followup", cfg.followups),
            ("application", cfg.applications), ("game", cfg.games),
        ) if flag is True}
        busy = signals.combined(state.activity.busy, cfg.manual_busy)
        return replace(
            state, enabled=cfg.enabled, dnd=quiet(cfg, local),
            permitted=frozenset(permitted), activity=replace(state.activity, busy=busy),
            valid_topics=state.valid_topics if cfg.memory is True else frozenset(),
            unanswered=self.unanswered,
            trigger_deadlines={key: when + gap * 2 for key, when in self.by_trigger.items()},
            cooldown_until=max(0, self.last + gap), revision=self.generation,
        )

    def evaluate(self, items, state, signals, local):
        with self.lock:
            return decide(items, self._snapshot(state, signals, local))

    def deliver(self, previous, state, signals, local, reply, publish):
        """Publish synchronously to local chat only. Count successful commits once."""
        with self.lock:
            result = recheck(previous, self._snapshot(state, signals, local), reply)
            self.last_check = result
            if result.action != Action.SEND:
                return False
            cfg = get_settings()
            speak = cfg.proactive.speech is True and cfg.tts.speak_replies is True
            if not publish(reply, speak):
                return False
            self.last = self.by_trigger[result.candidate.trigger] = state.now
            self.unanswered = True
            self.invalidate()
            return True


controls = Controls()


def command(text: str):
    words = " ".join(text.casefold().replace("’", "'").split()).rstrip("!.?")
    if not words.startswith(("give me ", "stay quiet", "don't bother me", "resume proactive", "do not bother me")):
        return None
    words = words.replace("do not bother me", "don't bother me")
    if get_settings().proactive.enabled is not True:
        return None
    if words == "resume proactive messages":
        changes = {"dnd": False, "snooze_until": 0}
        message = "I cleared the pause. Quiet hours and busy mode still apply."
    elif words in {"stay quiet until i ask", "don't bother me until i ask"}:
        changes = {"dnd": True, "snooze_until": 0}
        message = "I'll stay quiet until you say “resume proactive messages”."
    else:
        match = re.fullmatch(r"(?:give me|stay quiet for|don't bother me for) (\d{1,5}|an?|one) (minutes?|hours?)", words)
        if not match:
            if words in {"stay quiet", "don't bother me", "stay quiet for a while", "give me some time"}:
                return "For how many minutes or hours should I pause proactive messages?"
            return None
        amount, unit = match.groups()
        minutes = (int(amount) if amount.isdigit() else 1) * (60 if unit.startswith("hour") else 1)
        if not 1 <= minutes <= 1440:
            return "Please choose a pause between 1 and 1440 minutes."
        changes = {"snooze_until": int(time.time()) + minutes * 60}
        message = f"I paused proactive messages for {minutes} minutes."
    with controls.lock:
        update_settings({"proactive": changes})
        controls.engage()
    return message
