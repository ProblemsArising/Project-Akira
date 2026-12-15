"""Local desktop follow-up commands. Only source references leave chat history."""
from __future__ import annotations

from dataclasses import replace
from datetime import datetime, timedelta
import re

from app.proactive import Opportunity
from app.proactive_scheduler import scheduler
from config.settings import get_settings


def deadline(words, now):
    if len(re.findall(r"\b(?:today|tomorrow|in \d+ (?:minute|hour|day)s?)\b", words)) > 1:
        return None
    match = re.search(r"\bin (\d{1,4}) (minute|hour|day)s?\b", words)
    if match:
        count = int(match[1])
        if count:
            return now + count * {"minute": 60, "hour": 3600, "day": 86400}[match[2]]
    match = re.search(r"\b(today|tomorrow) at ([01]?\d|2[0-3]):([0-5]\d)(?!\d|\s*[ap]m)", words)
    if match:
        day = datetime.fromtimestamp(now) + timedelta(days=int(match[1] == "tomorrow"))
        local = day.replace(hour=int(match[2]), minute=int(match[3]), second=0, microsecond=0)
        due = local.timestamp()
        if due > now and datetime.fromtimestamp(due) == local and local.replace(fold=1).timestamp() == due:
            return due
    return None


def label(due):
    return datetime.fromtimestamp(due).strftime("%Y-%m-%d %H:%M")


class Followups:
    def __init__(self, worker=scheduler):
        self.worker = worker
        self.pending = None
        self.source = None

    def saved(self, conversation, turn):
        if self.pending:
            self.source = (conversation, turn)

    def handle(self, text, conversation, history=None):
        words = " ".join(text.casefold().split()).rstrip("!.?")
        pending, source = self.pending, self.source
        self.pending = self.source = None
        if not words.startswith(("remind me", "follow-up", "follow up", "confirm follow", "list follow",
                                 "cancel follow", "complete follow", "snooze follow")):
            return None
        words = words.replace("follow-up", "followup").replace("follow up", "followup")
        cfg = get_settings().proactive
        if not cfg.enabled or not cfg.followups:
            return None
        worker = self.worker
        now = worker.clock()
        with worker.condition:
            if not worker.enabled or worker.failed:
                return "Follow-ups are unavailable. Check the proactive scheduler."
            if words == "confirm followup":
                if not pending or not source or source[0] != conversation or now >= min(pending):
                    return "No current request to confirm. Please repeat the topic and time."
                key = f"followup:{conversation}:{source[1]}"
                item = Opportunity(key, "followup", pending[0], pending[0] + 86400, priority=10)
                if history and not history.get_turn(conversation, source[1]):
                    return "That source message is no longer available."
                if worker.submit(item):
                    return f"Follow-up {source[1]} scheduled for {label(item.due)}."
                return "I couldn't save this follow-up."
            prefix = f"followup:{conversation}:"
            items = {k[len(prefix):]: v for k, v in worker.queue.items()
                     if k.startswith(prefix) and v.expires > now}
            if words == "list followups":
                lines = []
                for key, item in sorted(items.items(), key=lambda entry: entry[1].due):
                    source_turn = history.get_turn(conversation, int(key)) if history else None
                    if history and not source_turn:
                        worker.remove(item.key)
                        continue
                    detail = " — " + source_turn.user_text[:120] if source_turn else ""
                    lines.append(f"{key} — {label(item.due)}{detail}")
                return "\n".join(lines) or "No pending follow-ups here."
            action = re.fullmatch(r"(cancel|complete|snooze) followup (\d+)(?: (in \d{1,4} (?:minute|hour|day)s?))?", words)
            if action:
                item = items.get(action[2])
                if not item:
                    return "I couldn't find that follow-up in this conversation."
                if action[1] == "snooze":
                    due = deadline(words, now)
                    if not due:
                        return "How long? Try snooze follow-up 3 in 20 minutes."
                    if worker.submit(replace(item, due=due, expires=due + 86400)):
                        return f"Snoozed until {label(due)}."
                    return "I couldn't save that change."
                worker.remove(item.key)
                return "Follow-up removed." if not worker.failed else "I couldn't save that change."
            if words.startswith(("remind me ", "followup ")):
                if history is None:
                    return "Follow-ups require saved chat history."
                due = deadline(words, now)
                if not due:
                    return "When should I follow up? Include the topic and a time like tomorrow at 15:00 or in 30 minutes."
                self.pending = (due, now + 300)
                return (f"Follow up on this at {label(due)}? Say “confirm follow-up” next. "
                        "Automatic delivery is still in development.")
        return None
