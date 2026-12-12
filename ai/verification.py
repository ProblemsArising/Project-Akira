"""Process-local controls for optional, post-reply memory checks."""

from __future__ import annotations

from threading import RLock

from config.settings import get_settings


class Verification:
    def __init__(self):
        self.lock = RLock()
        self.generation = 0
        self.pending = None
        self.active = None
        self.state = "unavailable"
        self.reason = "Send a message to a local chat model first."

    def invalidate(self):
        with self.lock:
            self.generation += 1
            self.pending = None
            if self.active:
                self.active.cancel()

    def status(self):
        with self.lock:
            enabled = get_settings().memory.live_verification
            state = "busy" if self.active or self.pending else self.state
            return {
                "enabled": enabled,
                "state": state if enabled else "disabled",
                "detail": self.reason if enabled else "Rule-based memory remains available.",
            }


verifier = Verification()
