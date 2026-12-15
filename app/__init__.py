"""Application services for Project Akira."""


__all__ = [
    "ChatHistoryStore",
    "ConversationResult",
    "ConversationService",
    "ConversationSummary",
    "HistoryTurn",
    "ListeningControlSession",
]


def __getattr__(name):
    # Settings import app.paths before conversation defaults are available.
    from importlib import import_module
    if name not in __all__:
        raise AttributeError(name)
    module = "history"
    if name in {"ConversationResult", "ConversationService"}:
        module = "conversation"
    elif name == "ListeningControlSession":
        module = "listening_controls"
    return getattr(import_module(f".{module}", __name__), name)
