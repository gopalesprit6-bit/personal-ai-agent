"""Auto router: pick a model from the message content when the user chose Auto.

Coding questions go to a code-capable model, image questions to a vision-capable
model, everything else to a general chat model. Chat mode prefers fast hosted
models (a weak local 3B model refuses trivial questions); callers that must
work offline pass prefer_local=True.
"""

import re

from registry import find_model


def needed_capability(message: str) -> str:
    """Which capability tag this message needs: code, vision, or chat.

    Whole-word matching: "capital" must NOT match "api", the way a raw
    substring match does (audit 3 Dec 2026 — "What is the capital of
    France?" was sent to a code model because "capital" contains "api").
    Same approach as orchestrator._needed_capability.
    """
    text = " " + message.lower() + " "
    for word in CODE_WORDS:
        if re.search(r"(?<!\w)" + re.escape(word) + r"(?!\w)", text):
            return "code"
    for word in VISION_WORDS:
        if re.search(r"(?<!\w)" + re.escape(word) + r"(?!\w)", text):
            return "vision"
    return "chat"


def route(message: str, prefer_local: bool = True) -> dict | None:
    """The model entry to answer this message, or None when nothing fits."""
    return find_model(needed_capability(message), prefer_local=prefer_local)

CODE_WORDS = (
    "code", "coding", "python", "javascript", "java", "function", "class",
    "debug", "bug", "error", "traceback", "exception", "compile", "script",
    "sql", "query", "regex", "api", "html", "css", "bash", "powershell",
    "git", "docker", "algorithm", "program",
)

VISION_WORDS = (
    "image", "picture", "photo", "screenshot", "drawing", "diagram",
    "what is in this", "describe this", "look at", "show me",
)
