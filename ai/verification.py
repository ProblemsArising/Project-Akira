"""One expiring post-reply check per process. Foreground work always wins."""
from __future__ import annotations

import atexit
import socket
from contextlib import contextmanager
from threading import Event, RLock, Timer
from time import monotonic


def get_settings():
    from config.settings import get_settings as current_settings
    return current_settings()


class Cancellation:
    """An interrupted HTTP request never shares the chat connection."""

    def __init__(self):
        self.stopped = Event()
        self.connection = None

    def cancel(self):
        self.stopped.set()
        sock = getattr(self.connection, "sock", None)
        if sock:
            try:
                sock.shutdown(socket.SHUT_RDWR)
            except OSError:
                pass


class Verification:
    idle = 6.0
    cooldown = 15.0
    ttl = 30.0

    def __init__(self):
        self.lock = RLock()
        self.generation = 0
        self.pending = self.active = self.timer = None
        self.foreground = 0
        self.proactive = None
        self.pause_until = 0.0
        self.last_start = float("-inf")
        self.state = "unavailable"
        self.completed = 0
        self.last_error = None
        self.reason = "Send a message to a local chat model first."

    def invalidate(self):
        with self.lock:
            if self.proactive is not None:
                self.proactive.set()
            self.generation += 1
            self.pending = None
            if self.timer:
                self.timer.cancel()
                self.timer = None
            if self.active:
                self.active.cancel()
            self.state, self.reason = "unavailable", "Waiting for a local chat reply."

    @contextmanager
    def priority(self):
        with self.lock:
            if self.active and not self.active.stopped.is_set():
                # Single-slot servers may keep generating after socket shutdown.
                self.pause_until = monotonic() + 90
            self.foreground += 1
            self.invalidate()
        try:
            yield
        finally:
            with self.lock:
                self.foreground -= 1
                self._arm()

    @contextmanager
    def reserve_proactive(self, cancel):
        """Never displace a foreground request or an outstanding memory check."""
        with self.lock:
            available = not (self.foreground or self.pending or self.active or
                             self.proactive or cancel.is_set() or monotonic() < self.pause_until)
            if available:
                self.proactive = cancel
        try:
            yield available
        finally:
            if available:
                with self.lock:
                    self.proactive = None
                    self._arm()

    def available(self, ready):
        with self.lock:
            if ready and self.last_error:
                self.state, self.reason = "unavailable", self.last_error
                return
            if not self.active and not self.pending:
                self.state = "ready" if ready else "unavailable"
                self.reason = ("Waiting for a candidate." if ready else
                               "Requires a successful local chat on a supported endpoint.")

    def schedule(self, check, apply):
        with self.lock:
            if not get_settings().memory.live_verification or self.pending or self.active:
                return
            if monotonic() < self.pause_until:
                self.reason = "Checks paused after an interruption. Rule-based memory is active."
                return
            self.pending = (monotonic(), check, apply)
            self.reason = "Waiting for idle time."
            self._arm()

    def _arm(self):
        if self.proactive or self.foreground or not self.pending or self.timer:
            return
        delay = max(self.idle, self.last_start + self.cooldown - monotonic())
        self.timer = Timer(delay, self._run, args=(self.generation,))
        self.timer.daemon = True
        try:
            self.timer.start()
        except RuntimeError:
            self.pending = self.timer = None
            self.state, self.reason = "unavailable", "Background worker unavailable."

    def current(self, generation):
        return generation == self.generation and get_settings().memory.live_verification

    def _run(self, generation):
        with self.lock:
            if generation != self.generation or not self.pending:
                return
            self.timer = None
            queued, check, apply = self.pending
            self.pending = None
            if not self.current(generation) or monotonic() - queued > self.ttl:
                self.reason = "Check expired."
                return
            self.active = token = Cancellation()
            self.last_start = monotonic()
            self.reason = "Checking a reply locally."
        state, reason = "unavailable", "Check failed. Using rule-based memory."
        try:
            result = check(token)
            if self.current(generation) and not token.stopped.is_set():
                reason = apply(result, lambda: self.current(generation))
                state = "ready"
        except Exception as error:
            from .local_verifier import diagnostic
            reason = diagnostic(error) + " Using rule-based memory."
        finally:
            with self.lock:
                self.active = None
                if generation == self.generation:
                    self.state, self.reason = state, reason
                    self.last_error = reason if state == "unavailable" else None
                    self.completed += 1

    def status(self):
        with self.lock:
            enabled = get_settings().memory.live_verification
            state = "busy" if self.active or self.pending else self.state
            return {
                "enabled": enabled, "completed": self.completed,
                "state": state if enabled else "disabled",
                "detail": self.reason if enabled else "Rule-based memory remains available.",
            }


verifier = Verification()
atexit.register(verifier.invalidate)
