"""Auto router: pick a model from the message content when the user chose Auto.

Coding questions go to a code-capable model, image questions to a vision-capable
model, everything else to a general chat model. Local models are preferred.
"""

from registry import find_model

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


def needed_capability(message: str) -> str:
    """Which capability tag this message needs: code, vision, or chat."""
    text = message.lower()
    if any(word in text for word in CODE_WORDS):
        return "code"
    if any(word in text for word in VISION_WORDS):
        return "vision"
    return "chat"


def route(message: str) -> dict | None:
    """The model entry to answer this message, or None when nothing fits."""
    return find_model(needed_capability(message))
