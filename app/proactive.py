"""Pure proactive policy. Callers supply fresh snapshots and one monotonic clock."""
from __future__ import annotations

from collections import Counter
from dataclasses import dataclass, field
from enum import Enum
from math import isfinite
from typing import Iterable


class Availability(str, Enum):
    UNKNOWN = "unknown"
    BUSY = "busy"
    AWAY = "away"
    ENGAGED = "engaged"
    AVAILABLE = "available"
    IDLE = "idle"


@dataclass(frozen=True)
class Activity:
    observed_at: float
    present: bool | None = None
    busy: bool | None = None
    voice_state: str = "unknown"
    direct_input: bool = False
    microphone_active: bool = False
    conversation_active: bool = False
    playback_active: bool = False
    idle: bool = False


@dataclass(frozen=True)
class Opportunity:
    key: str
    trigger: str
    due: float
    expires: float
    priority: int = 0
    topic: str | None = None  # Opaque evidence ID, never a generated claim.


@dataclass(frozen=True)
class Snapshot:
    now: float
    activity: Activity
    enabled: bool = False
    dnd: bool | None = None
    permitted: frozenset[str] = frozenset()
    cooldown_until: float | None = None
    model_ready: bool = False
    valid_topics: frozenset[str] = frozenset()
    neutral_allowed: bool = False
    # Increment when direct input arrives or the conversation changes.
    revision: int = 0
    trigger_deadlines: dict[str, float] = field(default_factory=dict)
    unanswered: bool = False
    less_often: bool = False


class Action(str, Enum):
    SEND = "send"
    DEFER = "defer"
    DISCARD = "discard"


@dataclass(frozen=True)
class Decision:
    candidate: Opportunity
    revision: int
    action: Action
    reason: str
    retry_at: float | None = None


def availability(activity: Activity, now: float) -> tuple[Availability, str]:
    """A listening device alone is not evidence that the user is available."""
    age = now - activity.observed_at
    if not 0 <= age <= 5:
        return Availability.UNKNOWN, "stale_activity"
    if activity.busy is True:
        return Availability.BUSY, "busy"
    if activity.present is False:
        return Availability.AWAY, "away"
    if activity.present is not True or activity.busy is not False:
        return Availability.UNKNOWN, "unknown_activity"
    for active, reason in (
        (activity.direct_input, "direct_input"),
        (activity.microphone_active, "microphone"),
        (activity.playback_active, "playback"),
        (activity.conversation_active, "conversation"),
    ):
        if active:
            return Availability.ENGAGED, reason
    if activity.voice_state in {"waiting", "collecting", "transcribing", "hearing",
                                "thinking", "speaking", "interrupted"}:
        return Availability.ENGAGED, activity.voice_state
    if activity.voice_state not in {"listening", "idle"}:
        return Availability.UNKNOWN, "unknown_voice"
    return (Availability.IDLE, "idle") if activity.idle else (Availability.AVAILABLE, "available")


def decide(candidates: Iterable[Opportunity], state: Snapshot) -> list[Decision]:
    """Highest priority first, then earliest due time, then stable key."""
    status, reason = availability(state.activity, state.now)
    now = state.now
    decisions = []
    selected = False
    items = list(candidates)
    counts = Counter(item.key for item in items)

    for item in sorted(items, key=lambda c: (-c.priority, c.due if isfinite(c.due) else 0, c.key)):
        def result(action, why, retry=None):
            return Decision(item, state.revision, action, why, retry)

        def defer(why, until):
            if until >= item.expires:
                return result(Action.DISCARD, "expires_before_retry")
            return result(Action.DEFER, why, until)

        if state.enabled is not True:
            decision = result(Action.DISCARD, "disabled")
        elif state.dnd is not False:
            decision = result(Action.DISCARD, "dnd" if state.dnd else "unknown_dnd")
        elif not item.trigger or item.trigger not in state.permitted:
            decision = result(Action.DISCARD, "permission")
        elif not item.key or counts[item.key] > 1:
            decision = result(Action.DISCARD, "invalid_key")
        elif not all(map(isfinite, (now, item.due, item.expires))) or item.due >= item.expires:
            decision = result(Action.DISCARD, "invalid_window")
        elif now >= item.expires:
            decision = result(Action.DISCARD, "expired")
        elif status == Availability.UNKNOWN:
            decision = result(Action.DISCARD, reason)
        elif state.cooldown_until is None or not isfinite(state.cooldown_until):
            decision = result(Action.DISCARD, "unknown_cooldown")
        elif item.topic is not None and (not item.topic or item.topic not in state.valid_topics):
            decision = result(Action.DISCARD, "missing_evidence")
        elif item.topic is None and state.neutral_allowed is not True:
            decision = result(Action.DISCARD, "neutral_denied")
        elif state.unanswered:
            decision = result(Action.DISCARD, "unanswered")
        elif item.due > now:
            decision = defer("not_due", item.due)
        elif status in {Availability.ENGAGED, Availability.AWAY, Availability.BUSY}:
            decision = defer(reason, now + 30)
        elif max(state.cooldown_until, state.trigger_deadlines.get(item.trigger, 0)) > now:
            decision = defer("cooldown", max(state.cooldown_until, state.trigger_deadlines.get(item.trigger, 0)))
        elif state.model_ready is not True:
            decision = result(Action.DISCARD, "model_unavailable")
        elif selected:
            decision = result(Action.DISCARD, "superseded")
        else:
            selected = True
            decision = result(Action.SEND, "eligible")
        decisions.append(decision)
    return decisions


def recheck(previous: Decision, state: Snapshot, reply: object) -> Decision:
    """Validate the same proposal again immediately before delivery."""
    if previous.action != Action.SEND:
        return previous
    current = decide([previous.candidate], state)[0]
    if previous.revision != state.revision:
        return Decision(previous.candidate, state.revision, Action.DISCARD, "conversation_changed")
    if current.action != Action.SEND:
        return current
    if not isinstance(reply, str) or not reply.strip() or len(reply) > 1000:
        return Decision(previous.candidate, state.revision, Action.DISCARD, "invalid_reply")
    return current
