"""Conversation history: one JSON-lines file, appended to, never sent anywhere."""

import json
from datetime import datetime, timezone
from pathlib import Path

PROJECT_DIR = Path(__file__).resolve().parent.parent
DATA_DIR = PROJECT_DIR / "data"
HISTORY_PATH = DATA_DIR / "history.jsonl"


def append(mode: str, model: str | None, user_text: str, answer: str,
           extra: dict | None = None) -> None:
    """Append one exchange to the history file."""
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    record = {
        "time": datetime.now(timezone.utc).isoformat(),
        "mode": mode,
        "model": model,
        "user": user_text,
        "assistant": answer,
    }
    if extra:
        record.update(extra)
    with HISTORY_PATH.open("a", encoding="utf-8") as handle:
        handle.write(json.dumps(record, ensure_ascii=False) + "\n")


def recent(limit: int = 50) -> list[dict]:
    """The newest exchanges, oldest first. Empty list when there is no history."""
    if not HISTORY_PATH.exists():
        return []
    lines = HISTORY_PATH.read_text(encoding="utf-8").splitlines()
    records = []
    for line in lines[-limit:]:
        try:
            records.append(json.loads(line))
        except ValueError:
            continue
    return records


def clear() -> int:
    """Delete all history. Returns how many exchanges were removed.

    This only erases the history LOG (data/history.jsonl). Persistent
    memory (data/memory.json) is separate and is NOT touched — deleting
    history does not make the agent forget what it remembers.
    """
    if not HISTORY_PATH.exists():
        return 0
    count = len(HISTORY_PATH.read_text(encoding="utf-8").splitlines())
    HISTORY_PATH.unlink()
    return count
