"""New-model watcher: checks public model hubs for newly released models.

It only notifies and records - it never downloads or connects anything.
Run it directly (python backend/watcher.py) or from cron / Task Scheduler
every 6 hours. New finds land in data/new-models.json, which the backend
shows at GET /api/new-models. Seen models live in data/seen-models.json.

Sources: the Hugging Face model API (newest first) and the Ollama library
page (best effort - if the page layout changes, that source is skipped).
"""

import json
import re
import sys
import urllib.request
from datetime import datetime, timezone
from pathlib import Path

PROJECT_DIR = Path(__file__).resolve().parent.parent
DATA_DIR = PROJECT_DIR / "data"
SEEN_PATH = DATA_DIR / "seen-models.json"
NEW_PATH = DATA_DIR / "new-models.json"

HF_URL = "https://huggingface.co/api/models?sort=createdAt&direction=-1&limit=25"
OLLAMA_LIBRARY_URL = "https://ollama.com/library"


def _fetch_json(url: str, timeout: int = 20):
    request = urllib.request.Request(url, headers={"User-Agent": "personal-ai-agent/1.0"})
    with urllib.request.urlopen(request, timeout=timeout) as response:
        return json.loads(response.read().decode("utf-8"))


def _fetch_text(url: str, timeout: int = 20) -> str:
    request = urllib.request.Request(url, headers={"User-Agent": "personal-ai-agent/1.0"})
    with urllib.request.urlopen(request, timeout=timeout) as response:
        return response.read().decode("utf-8", errors="ignore")


def _load(path: Path, default):
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return default


def _save(path: Path, data) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data, indent=2, ensure_ascii=False), encoding="utf-8")


def check() -> list[dict]:
    """Check the hubs, record anything new, and return the new finds."""
    seen = set(_load(SEEN_PATH, []))
    found = {}

    try:
        for model in _fetch_json(HF_URL):
            model_id = model.get("id")
            if model_id:
                found[f"hf:{model_id}"] = {"id": model_id, "source": "huggingface"}
    except Exception as error:  # noqa: BLE001 - a dead hub must not kill the run
        print(f"huggingface check failed: {error}", file=sys.stderr)

    try:
        page = _fetch_text(OLLAMA_LIBRARY_URL)
        for name in sorted(set(re.findall(r'href="/library/([a-z0-9][a-z0-9._-]*)"', page))):
            found[f"ollama:{name}"] = {"id": name, "source": "ollama-library"}
    except Exception as error:  # noqa: BLE001 - a dead hub must not kill the run
        print(f"ollama library check failed: {error}", file=sys.stderr)

    now = datetime.now(timezone.utc).isoformat()
    new = []
    for key, info in sorted(found.items()):
        if key not in seen:
            seen.add(key)
            new.append({**info, "first_seen": now})

    _save(SEEN_PATH, sorted(seen))
    previous_new = _load(NEW_PATH, [])
    _save(NEW_PATH, previous_new + new)
    return new


if __name__ == "__main__":
    new_models = check()
    if new_models:
        print(f"Found {len(new_models)} new model(s):")
        for model in new_models:
            print(f"  - {model['id']} ({model['source']})")
    else:
        print("No new models.")
