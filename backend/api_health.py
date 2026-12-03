"""API health watcher: keeps an eye on every model API key in .env.

Run it as a script (python backend/api_health.py) or from the agent's
background thread (every 6 hours). It checks, for each provider key:

- Does the key still work? (GET /v1/models — 200 = working, 401/403 =
  invalid/expired, 429 = rate-limited, unreachable = network problem.)
- Which registered models are RETIRED? A model id that is no longer in
  the provider's live model list is flagged (this is how the Gemini 2.5
  retirement would have been caught instead of failing at chat time).
- How much credit is left? Only some providers expose this. OpenRouter's
  /v1/auth/key returns usage and limit. Other providers do not expose a
  quota endpoint, and the report says so plainly instead of guessing.

Results land in data/api-health.json (served at GET /api/api-health).
The report only lists PROBLEMS and changes — a healthy provider is one
line, so the user is not spammed with good news.
"""

import json
import os
from datetime import datetime, timezone
from pathlib import Path

import httpx
from dotenv import load_dotenv

PROJECT_DIR = Path(__file__).resolve().parent.parent
DATA_DIR = PROJECT_DIR / "data"
HEALTH_PATH = DATA_DIR / "api-health.json"
REGISTRY_PATH = PROJECT_DIR / "models.json"

load_dotenv(PROJECT_DIR / ".env")

# Imported lazily inside check_all so this module stays runnable on its own.
KNOWN_PROVIDERS = None


def _providers():
    global KNOWN_PROVIDERS
    if KNOWN_PROVIDERS is None:
        from api_setup import KNOWN_PROVIDERS as providers

        KNOWN_PROVIDERS = providers
    return KNOWN_PROVIDERS


def _get(url: str, headers: dict, timeout: int = 15):
    try:
        response = httpx.get(url, headers=headers, timeout=timeout,
                             trust_env=False)
        return response
    except Exception:
        return None


def _live_models(provider_id: str, key: str):
    """The provider's current model list, or (None, status) when it fails.

    Ids are normalised before use: Gemini's OpenAI-compatible endpoint
    returns ids with a "models/" prefix (models/gemini-3.5-flash-lite),
    while models.json stores the bare id (gemini-3.5-flash-lite). Without
    stripping the prefix every Gemini model looks retired.
    """
    from api_setup import _probe_models

    status, models = _probe_models(provider_id, key)
    if status != 200 or not isinstance(models, list):
        return None, status
    return [_normalise_id(m.get("id")) for m in models
            if isinstance(m, dict) and m.get("id")], status


def _normalise_id(model_id: str) -> str:
    """One canonical form for a model id (strip a leading 'models/')."""
    model_id = (model_id or "").strip()
    if model_id.startswith("models/"):
        model_id = model_id[len("models/"):]
    return model_id


def _openrouter_quota(key: str):
    """OpenRouter /v1/auth/key returns usage and limit for the key."""
    response = _get("https://openrouter.ai/api/v1/auth/key",
                    {"Authorization": f"Bearer {key}"})
    if response is None or response.status_code != 200:
        return None
    try:
        data = response.json().get("data", {})
    except ValueError:
        return None
    usage = data.get("usage")
    limit = data.get("limit")
    if usage is None and limit is None:
        return None
    return {"usage": usage, "limit": limit}


def check_all() -> dict:
    """Check every provider key and every registered hosted model.

    Returns the report dict and writes it to data/api-health.json.
    """
    providers = _providers()
    try:
        raw = json.loads(REGISTRY_PATH.read_text(encoding="utf-8"))
        entries = raw if isinstance(raw, list) else raw.get("models", [])
    except (OSError, ValueError):
        entries = []
    hosted = [e for e in entries if e.get("provider") != "ollama"]
    by_env = {}
    for entry in hosted:
        by_env.setdefault(entry.get("api_key_env"), []).append(entry)

    report = {
        "checked_at": datetime.now(timezone.utc).isoformat(),
        "providers": [],
        "problems": [],
    }
    for key_env, models in sorted(by_env.items()):
        provider_id = None
        for pid, config in providers.items():
            if config["api_key_env"] == key_env:
                provider_id = pid
                break
        if provider_id is None:
            report["providers"].append({
                "key_env": key_env, "status": "unknown provider",
                "models": [m["id"] for m in models]})
            report["problems"].append(
                f"{key_env}: provider not recognised, cannot check it.")
            continue
        config = providers[provider_id]
        key = os.environ.get(key_env, "")
        if not key:
            report["providers"].append({
                "provider": provider_id, "key_env": key_env,
                "status": "no key in .env",
                "models": [m["id"] for m in models]})
            report["problems"].append(
                f"{config['name']}: no key in .env — its "
                f"{len(models)} model(s) cannot work.")
            continue
        live_ids, status = _live_models(provider_id, key)
        if live_ids is None:
            if status in (401, 403):
                state = "key invalid or expired"
            elif status == 429:
                state = "rate-limited right now"
            elif status is None:
                state = "provider unreachable"
            else:
                state = f"check failed (HTTP {status})"
            report["providers"].append({
                "provider": provider_id, "key_env": key_env,
                "status": state, "models": [m["id"] for m in models]})
            report["problems"].append(
                f"{config['name']}: {state} — its models cannot be "
                "verified right now.")
            continue
        retired = [m["id"] for m in models
                   if _normalise_id(m["id"]) not in live_ids]
        quota = None
        if provider_id == "openrouter":
            quota = _openrouter_quota(key)
        entry = {
            "provider": provider_id,
            "provider_name": config["name"],
            "key_env": key_env,
            "status": "working",
            "models_checked": len(models),
            "retired": retired,
            "quota": quota,
        }
        if retired:
            entry["status"] = "working, but some models retired"
            report["problems"].append(
                f"{config['name']}: retired model(s): "
                f"{', '.join(retired)} — remove them from models.json or "
                "replace them with the provider's current models.")
        if quota is not None and quota.get("limit"):
            try:
                used = float(quota.get("usage") or 0)
                limit = float(quota["limit"])
                if limit > 0 and used / limit >= 0.9:
                    report["problems"].append(
                        f"{config['name']}: {used:.2f} of {limit:.2f} "
                        "credits used (90%+) — nearly out.")
            except (TypeError, ValueError):
                pass
        report["providers"].append(entry)
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    HEALTH_PATH.write_text(json.dumps(report, indent=2, ensure_ascii=False)
                           + "\n", encoding="utf-8")
    return report


def load_report() -> dict:
    """The last health report, or {} when no check has run yet."""
    try:
        return json.loads(HEALTH_PATH.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


if __name__ == "__main__":
    report = check_all()
    print(f"Checked {len(report['providers'])} provider(s) at "
          f"{report['checked_at']}")
    if report["problems"]:
        print("Problems:")
        for problem in report["problems"]:
            print(f" - {problem}")
    else:
        print("No problems: every key works and no model is retired.")
