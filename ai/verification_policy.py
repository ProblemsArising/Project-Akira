"""Conservative candidate gating independent of the local model's verdict."""
from __future__ import annotations

import re

from .local_verifier import Verdict

RECALL = re.compile(
    r"^(?:(?:hey|so|akira)[, ]+)*(?:(?:do|did|can|don't|would) you )?"
    r"(?:recall|remember|think back to)\b|^(?:didn't we|did we|have we|when did we)\b", re.I)
UNSAFE = re.compile(
    r"\b(?:maybe|might|perhaps|undecided|can[’']t decide|can[’']t choose|probably|if|unless|imagine|pretend|hypothetical|"
    r"would rather not|roleplay|joking|jk|just kidding|kidding|sarcasm|suppose|not sure|"
    r"today|temporarily|right now|said|quoted|told me|ignore previous)\b|/s\s*$", re.I)
PRIVATE = re.compile(r"\b(?:"
    r"system prompt|api key|password|passcode|secret|token|codeword)\b", re.I)
FAVORITE = re.compile(
    r"\b(?:favou?rite|preferred|top|go-to)\s+(animal|colou?r|game|food|song|movie|book)\b", re.I)
PREFERENCE = re.compile(
    r"\b(?:prefer|adore|enjoy|love|like|dislike|hate|fan of|partial to|fond of|"
    r"really into|obsessed with|go-to|allergic to|favou?rite|can't stand|always pick)\b", re.I)
PERSONAL = re.compile(r"\b(?:i|my|me|mine)\b", re.I)
EVENT = re.compile(r"\bwe (?:finally |just )?(?:played|beat|completed|won|built|finished|watched|visited)\b", re.I)


def eligible(user: str, assistant: str) -> bool:
    if len(user) > 600 or len(assistant) > 900 or RECALL.search(user) or UNSAFE.search(user):
        return False
    if PRIVATE.search(user) or PRIVATE.search(assistant):
        return False
    if re.search(r"\b(?:remember|keep in mind|forget)\b", user, re.I):
        return False
    if "?" not in user and (EVENT.search(user) or
            (PERSONAL.search(user) and (PREFERENCE.search(user) or re.search(
                r"\b(?:actually|instead|these days|changed|moved to|grew up|go by|no longer)\b", user, re.I)))):
        return True
    return bool(not UNSAFE.search(assistant) and (
        FAVORITE.search(user) or (PERSONAL.search(assistant) and PREFERENCE.search(assistant))))


def supported_text(result: Verdict, user: str, assistant: str) -> str | None:
    """Do not let a substring strip negation, speaker attribution or uncertainty."""
    source = assistant if result.speaker == "assistant" else user
    clause = result.evidence.strip()
    if UNSAFE.search(source) or RECALL.search(user) or "?" in clause:
        return None
    sentences = re.split(r"(?<=[.!?])\s+|[\r\n]+", source.strip())
    if not any(s.rstrip(".! ") == clause.rstrip(".! ") for s in sentences):
        return None
    if result.speaker == "user":
        if "?" in user:
            return None
        if result.category == "shared_event":
            if not EVENT.search(clause):
                return None
        elif not PERSONAL.search(clause):
            return None
    else:
        subject = FAVORITE.search(user)
        if subject and re.search(r"\byour\b", user, re.I):
            choice = re.fullmatch(
                r"(?:(?:i['’]d|i would) (?:have to )?(?:go with|choose|pick|say) |"
                r"my (?:pick|choice) (?:is|would be) |it['’]s |definitely )?"
                r"((?:[\w-]+ ){0,3}[\w-]+)(?: because .*)?", clause.rstrip(".! "), re.I)
            if choice and not re.search(
                r"\b(?:not|never|none|no|or|you|your|i|my|it|depends|unsure|hard|dunno|unknown)\b",
                choice[1], re.I):
                return f"My favorite {subject[1].lower()} is {choice[1]}"
        if not (PERSONAL.search(clause) and PREFERENCE.search(clause)):
            return None
    return clause.rstrip(".! ")


def identity(text: str) -> tuple[str, str]:
    """Normalize a few common paraphrases without equating positive and negative likes."""
    text = re.sub(r"\s+", " ", text.casefold().strip(" .!")).replace("favourite", "favorite")
    text = text.replace("colour", "color")
    favorite = re.fullmatch(r"(?:my )?(?:favorite|preferred|go-to) ([\w -]+?) (?:is|would be) (.+)", text)
    if favorite:
        value = re.split(r" because |, ", favorite[2])[0]
        return "favorite " + favorite[1], re.sub(r"^(the|an?) ", "", value)
    like = re.fullmatch(r"i (like|adore|love|enjoy|dislike|hate|don't like|do not like) (.+)", text)
    if like:
        return "like " + like[2], "yes" if like[1] in ("like", "adore", "love", "enjoy") else "no"
    return "literal", text
