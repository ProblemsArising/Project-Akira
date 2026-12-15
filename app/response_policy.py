"""English voice-turn decisions. Typed chat and Discord bypass these rules."""
from dataclasses import dataclass
from enum import Enum

from app.turns import needs_continuation


class Action(str, Enum):
    WAIT = "WAIT"
    ACKNOWLEDGE = "ACKNOWLEDGE"
    RESPOND = "RESPOND"
    ASK_FOLLOW_UP = "ASK_FOLLOW_UP"
    INITIATE = "INITIATE"


@dataclass(frozen=True)
class Decision:
    action: Action
    reply: str | None = None


def decide(text: str, *, backchannels: bool = True) -> Decision:
    """Match whole utterances so a longer request always keeps its meaning."""
    words = " ".join(text.casefold().replace("’", "'").split()).rstrip(".,!?…")
    if not words or needs_continuation(text):
        return Decision(Action.WAIT)
    if words in {"can i ask you something", "can i tell you something", "guess what"}:
        return Decision(Action.ASK_FOLLOW_UP, "What's on your mind?" if words != "guess what" else "What happened?")
    if words in {"start a conversation", "pick a topic", "ask me something", "start a new topic"}:
        return Decision(Action.INITIATE, "What's something you've been looking forward to lately?")
    if backchannels:
        if words in {"are you listening", "are you still there", "can you hear me", "you still there"}:
            return Decision(Action.ACKNOWLEDGE, "I'm listening.")
        if words in {"thanks", "thank you", "thanks akira", "thank you akira"}:
            return Decision(Action.ACKNOWLEDGE, "You're welcome.")
        if words in {"there's more", "i'm not finished", "let me finish", "hear me out"}:
            return Decision(Action.ACKNOWLEDGE, "Go ahead.")
    return Decision(Action.RESPOND)
