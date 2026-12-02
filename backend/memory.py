"""Persistent memory: durable facts the user states, remembered across chats.

The user asked for "memory for everything, and the ability to answer":
this is the agent's notebook. When the user states a durable fact, a
preference, or a decision - their name, an account, a project fact, a
choice - it is written here, and it is read back at the start of every
chat/orchestrate call so later answers can use it.

Rules:
- Only record what the user actually stated. Never invent a fact, and
  never guess one from a passing remark. If a statement is not clearly a
  durable fact, it is not stored.
- The memory file is data/memory.json, a plain JSON list of
  {"fact": ..., "date": "YYYY-MM-DD"}. It is the user's own data and stays
  on this machine; nothing here is sent anywhere.
- Memory is a summary in the model's context, not a transcript: the model
  sees the short bullet list, not the whole file.
"""

import json
from datetime import date
from pathlib import Path

PROJECT_DIR = Path(__file__).resolve().parent.parent
DATA_DIR = PROJECT_DIR / "data"
MEMORY_PATH = DATA_DIR / "memory.json"

# Keep the context small: the model only ever sees this many facts.
MAX_FACTS_IN_CONTEXT = 30


def load() -> list[dict]:
    """All stored facts, oldest first. Empty list when there is no memory."""
    if not MEMORY_PATH.exists():
        return []
    try:
        data = json.loads(MEMORY_PATH.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return []
    if isinstance(data, dict):
        data = data.get("facts", [])
    if not isinstance(data, list):
        return []
    facts = []
    for item in data:
        if isinstance(item, dict) and str(item.get("fact", "")).strip():
            facts.append({"fact": str(item["fact"]).strip(),
                          "date": str(item.get("date", ""))})
        elif isinstance(item, str) and item.strip():
            facts.append({"fact": item.strip(), "date": ""})
    return facts


def _save(facts: list[dict]) -> None:
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    MEMORY_PATH.write_text(
        json.dumps({"facts": facts}, ensure_ascii=False, indent=2),
        encoding="utf-8")


def remember(fact: str) -> bool:
    """Store one fact the user stated. Returns False when it was blank or
    an exact duplicate of something already remembered."""
    fact = (fact or "").strip()
    if not fact:
        return False
    facts = load()
    lowered = fact.lower()
    if any(f["fact"].lower() == lowered for f in facts):
        return False
    facts.append({"fact": fact, "date": date.today().isoformat()})
    _save(facts)
    return True


def forget(fact: str) -> bool:
    """Remove facts containing the given text (case-insensitive).
    Returns True when at least one was removed."""
    needle = (fact or "").strip().lower()
    if not needle:
        return False
    facts = load()
    kept = [f for f in facts if needle not in f["fact"].lower()]
    if len(kept) == len(facts):
        return False
    _save(kept)
    return True


def summary() -> str:
    """Short bullet list for the model's system context. Empty when there
    is nothing remembered yet."""
    facts = load()
    if not facts:
        return ""
    lines = []
    for item in facts[-MAX_FACTS_IN_CONTEXT:]:
        stamp = f" ({item['date']})" if item.get("date") else ""
        lines.append(f"- {item['fact']}{stamp}")
    return "\n".join(lines)


def system_block() -> str:
    """A system-prompt block with the remembered facts, or "" when empty."""
    text = summary()
    if not text:
        return ""
    return (
        "Things the user has told you to remember (use them when answering, "
        "and do not contradict them):\n" + text
    )
