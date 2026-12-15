"""Session-local voice turn state and cooperative cancellation."""
import re
from contextlib import contextmanager
from contextvars import ContextVar
from threading import Event, RLock

from config.settings import INTERRUPTION_PREFIXES, SILENCE_COMMANDS


def has_words(text: str) -> bool:
    """Ignore punctuation and common nonverbal Whisper captions."""
    words = re.sub(r"[^\w]+", " ", text.casefold()).strip()
    return any(char.isalnum() for char in words) and words not in {
        "cough", "coughs", "coughing", "clears throat", "throat clearing",
        "sneeze", "sneezing", "breathing", "noise", "silence", "music", "laughter",
    }


def phrase(text: str) -> str:
    return " ".join(re.findall(r"[^\W_]+", text.casefold()))


def interruption_intent(text: str, *, sustained: bool = False,
                        triggers=INTERRUPTION_PREFIXES + SILENCE_COMMANDS) -> bool:
    """Require stronger evidence for talking over a reply than for idle chat."""
    if not has_words(text):
        return False
    normalized = phrase(text)
    if any(normalized == key or normalized.startswith(key + " ") for key in triggers if key):
        return True
    words = normalized.split()
    # A sustained cough may still decode to a single word or repeated filler.
    evidence = set(words) - {"so", "uh", "um", "hmm", "ah", "oh", "er", "mm"}
    return len(evidence) >= (2 if sustained else 3)


class InterruptedTurn(Exception):
    """A newer utterance superseded this job."""


current_job: ContextVar[Event | None] = ContextVar("akira_job", default=None)


def checkpoint():
    job = current_job.get()
    if job is not None and job.is_set():
        raise InterruptedTurn()


class Turns:
    def __init__(self, emit):
        self.emit = emit
        self.lock = RLock()
        self.state = "idle"
        self.active = None
        self.voiced = Event()

    def change(self, state):
        with self.lock:
            if state == self.state:
                return
            self.state = state
            self.emit("voice.state", {"state": state})

    def begin_capture(self):
        with self.lock:
            self.voiced.clear()
            if self.active is not None or self.state in {"waiting", "collecting"}:
                return False
            self.change("listening")
            return True

    def reply_active(self):
        with self.lock:
            return self.active is not None and not self.active.is_set()

    def speaking(self):
        with self.lock:
            checkpoint()
            if self.state == "thinking":
                self.change("speaking")

    def finish(self):
        with self.lock:
            if self.active is current_job.get():
                self.active = None

    def onset(self):
        # A single short word can finish a sentence. Keep barge-in separate.
        with self.lock:
            if self.state in {"waiting", "collecting"}:
                self.voiced.set()

    def speech(self):
        with self.lock:
            self.voiced.set()
            if self.active is not None:
                if not self.active.is_set():
                    self.active.set()
                    self.change("interrupted")
                    print("Speech detected during reply. Interruption requested.")
            else:
                self.change("hearing")

    def cancel(self):
        with self.lock:
            if self.active is not None:
                self.active.set()
                self.change("interrupted")

    @contextmanager
    def job(self, enabled, event=None):
        if not enabled:
            yield
            return
        event = event if event is not None else Event()
        token = current_job.set(event)
        try:
            with self.lock:
                self.active = event
                self.change("thinking")
            yield
        finally:
            current_job.reset(token)
            with self.lock:
                self.active = None
                if self.state != "idle":
                    self.change("hearing" if self.voiced.is_set() else "listening")


def missing_favorite(text: str) -> bool:
    """Avoid submitting an unfinished favorite as a standalone preference."""
    return bool(re.fullmatch(r"my favou?rite [\w -]+ is[ .,?!…]*", text.strip(), re.I))


def needs_continuation(text: str) -> bool:
    """Conservative English cues for a thought cut off by a long pause."""
    words = text.strip().casefold().replace("’", "'")
    if missing_favorite(words):
        return True
    if not words or words.endswith(("?", "!")):
        return False
    if words.endswith(("...", "…", ",")):
        return True
    words = words.rstrip(". ")
    if words in {"um", "uh", "well", "let me think", "hold on", "one second"}:
        return True
    return bool(re.search(
        r"\b(?:and|or|but|because|although|for example|such as|instead of|what i mean is|"
        r"i was thinking about|i was going to|i (?:want|need|wanted) to|i'd like to|can you|could you|the reason is|"
        r"my (?:favorite|favourite) [\w-]+ is|i think that|i wonder if|a|an|the)$", words
    ))
