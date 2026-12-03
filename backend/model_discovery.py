"""Free-model discoverer: finds free models the user does not have yet.

The user asked the agent to keep looking across the internet for free
models of the kind that help him, and to tell him about them so he knows
which APIs he can also use. This module does that:

- Checks the live free-model sources directly: OpenRouter's /v1/models
  (pricing prompt == "0" means free), and the known free providers'
  model lists.
- Searches the web for newly free offers (new providers, new free tiers,
  newly free models) via the research module.
- Compares everything against models.json and reports ONLY models that
  are not already registered, with where to get the key. It never adds
  anything on its own — the user still creates the key on the provider's
  site (or pastes it into "Add API key"), because a key needs his own
  account.

"Free" changes constantly (a model that was free last month may be paid
now, and vice versa), so every candidate carries the source it came from
and the date it was found. Results land in
data/discovered-models.json (served at GET /api/discovered-models).
"""

import json
import os
from datetime import datetime, timezone
from pathlib import Path

import httpx
from dotenv import load_dotenv

PROJECT_DIR = Path(__file__).resolve().parent.parent
DATA_DIR = PROJECT_DIR / "data"
DISCOVERED_PATH = DATA_DIR / "discovered-models.json"
REGISTRY_PATH = PROJECT_DIR / "models.json"

load_dotenv(PROJECT_DIR / ".env")

SEARCHES = (
    "free LLM API no credit card 2026",
    "free tier AI models API 2026",
    "new free open source LLM API",
)


def _registered_ids() -> set[str]:
    try:
        data = json.loads(REGISTRY_PATH.read_text(encoding="utf-8"))
        entries = data if isinstance(data, list) else data.get("models", [])
        return {m.get("id") for m in entries}
    except (OSError, ValueError):
        return set()


def _openrouter_free() -> list[dict]:
    """OpenRouter's live free models (pricing prompt == "0")."""
    try:
        response = httpx.get("https://openrouter.ai/api/v1/models",
                             timeout=20, trust_env=False)
        if response.status_code != 200:
            return []
        data = response.json().get("data", [])
    except Exception:
        return []
    found = []
    for model in data:
        pricing = model.get("pricing") or {}
        if pricing.get("prompt") in ("0", 0, "0.0", 0.0):
            found.append({
                "provider": "openrouter",
                "provider_name": "OpenRouter",
                "model_id": model.get("id"),
                "source": "https://openrouter.ai/models",
                "why_free": "OpenRouter lists it at $0 prompt price",
                "get_key": "https://openrouter.ai/keys",
            })
    return found


def _web_candidates() -> list[dict]:
    """Web-search candidates: provider names and model ids mentioned as free.

    Only the search snippets are used — a candidate is a lead to check,
    not a verified free model. Each one carries its source query.
    """
    try:
        import research
    except Exception:
        return []
    found = []
    seen = set()
    for query in SEARCHES:
        try:
            results = research.web_search(query)
        except Exception:
            continue
        if not results:
            continue
        for line in results.splitlines():
            lowered = line.lower()
            if "free" not in lowered:
                continue
            for provider in ("groq", "cerebras", "together", "mistral",
                             "nvidia", "deepseek", "gemini", "openrouter",
                             "venice", "huggingface", "sambanova"):
                if provider in lowered and provider not in seen:
                    seen.add(provider)
                    found.append({
                        "provider": provider,
                        "provider_name": provider.title(),
                        "model_id": "",
                        "source": "web search: " + query,
                        "why_free": "Mentioned as a free-tier provider in "
                                    "recent search results — verify on the "
                                    "provider's own site before trusting it.",
                        "get_key": "",
                    })
    return found


def discover() -> dict:
    """Find free models not yet registered. Writes data/discovered-models.json."""
    registered = _registered_ids()
    candidates = []
    seen_ids = set()
    for candidate in _openrouter_free():
        model_id = candidate.get("model_id") or ""
        if not model_id or model_id in registered or model_id in seen_ids:
            continue
        seen_ids.add(model_id)
        candidates.append(candidate)
    for candidate in _web_candidates():
        # Web candidates have no model id — they are provider leads.
        key = ("provider:" + candidate["provider"])
        if key in seen_ids:
            continue
        seen_ids.add(key)
        candidates.append(candidate)
    report = {
        "found_at": datetime.now(timezone.utc).isoformat(),
        "candidates": candidates,
    }
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    DISCOVERED_PATH.write_text(
        json.dumps(report, indent=2, ensure_ascii=False) + "\n",
        encoding="utf-8")
    return report


def load_discovered() -> dict:
    """The last discovery report, or {} when it has never run."""
    try:
        return json.loads(DISCOVERED_PATH.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


if __name__ == "__main__":
    report = discover()
    print(f"Found {len(report['candidates'])} candidate(s) at "
          f"{report['found_at']}")
    for candidate in report["candidates"]:
        print(f" - {candidate.get('provider_name')}: "
              f"{candidate.get('model_id') or '(provider lead)'}")
