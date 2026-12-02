"""Model registry: loads models.json and reports which models are usable.

A local (Ollama) model is usable when Ollama answers on this machine.
A hosted model is usable only when its API key is present in the environment.
"""

import json
import os
import time
from pathlib import Path

from dotenv import load_dotenv

PROJECT_DIR = Path(__file__).resolve().parent.parent
REGISTRY_PATH = PROJECT_DIR / "models.json"

load_dotenv(PROJECT_DIR / ".env")

# Cache the Ollama reachability check so every request does not re-probe it.
_ollama_cache = {"up": False, "checked_at": 0.0}
CACHE_SECONDS = 10


def _ollama_is_up() -> bool:
    import httpx

    now = time.time()
    if now - _ollama_cache["checked_at"] < CACHE_SECONDS:
        return _ollama_cache["up"]
    host = os.environ.get("OLLAMA_HOST", "http://localhost:11434").rstrip("/")
    try:
        # trust_env=False: proxy env vars (e.g. a no_proxy list with bare
        # IPv6 entries) must not break calls to Ollama on this machine.
        response = httpx.get(f"{host}/api/tags", timeout=2, trust_env=False)
        up = response.status_code == 200
    except Exception:
        up = False
    _ollama_cache.update({"up": up, "checked_at": now})
    return up


def load_registry() -> list[dict]:
    """Return the raw model entries from models.json (empty list if unreadable)."""
    try:
        data = json.loads(REGISTRY_PATH.read_text(encoding="utf-8"))
        return data.get("models", [])
    except (OSError, ValueError):
        return []


def is_available(entry: dict) -> bool:
    """True when this model can actually be called right now."""
    provider = entry.get("provider", "ollama")
    if provider == "ollama":
        return _ollama_is_up()
    key_env = entry.get("api_key_env")
    if not key_env:
        return False
    return bool(os.environ.get(key_env))


def available_models() -> list[dict]:
    """All registered models, each with an 'available' flag for the UI."""
    models = []
    for entry in load_registry():
        item = dict(entry)
        item["available"] = is_available(entry)
        models.append(item)
    return models


def find_model(capability: str, prefer_local: bool = True) -> dict | None:
    """First available model with the given capability tag.

    Local (Ollama) models are preferred unless prefer_local is False.
    Returns None when nothing registered fits.
    """
    usable = [m for m in available_models()
              if m.get("available") and capability in m.get("capabilities", [])]
    if not usable:
        return None
    if prefer_local:
        local = [m for m in usable if m.get("provider") == "ollama"]
        if local:
            return local[0]
    return usable[0]


def get_model(model_id: str) -> dict | None:
    for entry in available_models():
        if entry["id"] == model_id:
            return entry
    return None
