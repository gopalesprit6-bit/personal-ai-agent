"""Add an API key the easy way: paste the key, the agent does the rest.

The user used to edit .env by hand and the agent sometimes got stuck
working out which provider a key belongs to and which models it unlocks.
This module does that automatically:

1. Detect the provider — first by the key's prefix (most keys have a
   distinctive one), then by probing the candidate providers' /v1/models
   endpoint with the key. The first provider that answers 200 with a
   model list is the one. Prefix matches are tried first so the key is
   almost never sent to a provider it does not belong to.
2. Write the key into .env (replace the line if the provider already has
   one, else append) and reload .env in-process, so the key works at once
   with no restart.
3. Add the provider's free models to models.json (skipping ones already
   there). "Free" comes from the provider's own pricing when the models
   endpoint returns it (OpenRouter), else from the known-free list below.
   Providers with no standing free tier are still added, with a plain
   note that they run on credits, so the user is not misled.

The key is never logged and never returned in full — reports show only
a masked form (first 4 + ... + last 4 characters).
"""

import json
import os
import re
from pathlib import Path

import httpx
from dotenv import load_dotenv

PROJECT_DIR = Path(__file__).resolve().parent.parent
ENV_PATH = PROJECT_DIR / ".env"
REGISTRY_PATH = PROJECT_DIR / "models.json"

# Providers the agent knows how to set up. "prefix" is matched against the
# start of the key (several providers share "sk-", so prefix alone never
# decides — the probe does). "free_models" is the known-free list used when
# the provider's /v1/models answer carries no pricing. "free_tier" says
# whether the provider has a standing free tier (False = runs on credits).
KNOWN_PROVIDERS = {
    "groq": {
        "name": "Groq",
        "base_url": "https://api.groq.com/openai/v1",
        "api_key_env": "GROQ_API_KEY",
        "prefixes": ("gsk_",),
        "free_tier": True,
        "free_models": ["openai/gpt-oss-20b", "openai/gpt-oss-120b"],
        "signup": "https://console.groq.com/keys",
    },
    "gemini": {
        "name": "Google Gemini",
        "base_url": "https://generativelanguage.googleapis.com/v1beta/openai/",
        "api_key_env": "GEMINI_API_KEY",
        "prefixes": ("AIza",),
        "free_tier": True,
        "free_models": ["gemini-3.5-flash-lite", "gemini-3.5-flash",
                        "gemini-3-flash-preview"],
        "signup": "https://aistudio.google.com/apikey",
    },
    "nvidia": {
        "name": "NVIDIA NIM",
        "base_url": "https://integrate.api.nvidia.com/v1",
        "api_key_env": "NVIDIA_API_KEY",
        "prefixes": ("nvapi-",),
        "free_tier": True,
        "free_models": [
            "nvidia/nemotron-3-ultra-550b-a55b",
            "nvidia/nemotron-3.5-lightning-30b-a3b",
            "nvidia/nemotron-3-nano-omni-30b-a3b-reasoning",
            "nvidia/nemotron-3.5-super-vl-120b-a12b",
            "z-ai/glm-5.3-flash",
            "moonshotai/kimi-k3.1-pro",
            "minimaxai/minimax-m3.1-flash",
            "google/gemma-3-12b-it",
            "google/gemma-3-4b-it",
            "mistralai/mistral-large-4-1t-a52b",
            "nvidia/nemotron-3.5-bolt-e4b",
            "stepfun-ai/step-5-preview",
            "thinkingmachines/inkling-2-small",
            "poolside/laguna-xs-2.1",
        ],
        "signup": "https://build.nvidia.com",
    },
    "openrouter": {
        "name": "OpenRouter",
        "base_url": "https://openrouter.ai/api/v1",
        "api_key_env": "OPENROUTER_API_KEY",
        "prefixes": ("sk-or-v1-",),
        "free_tier": True,
        "free_models": [],  # decided by pricing (prompt == "0") instead
        "signup": "https://openrouter.ai/keys",
    },
    "deepseek": {
        "name": "DeepSeek",
        "base_url": "https://api.deepseek.com/v1",
        "api_key_env": "DEEPSEEK_API_KEY",
        "prefixes": ("sk-",),
        "free_tier": False,
        "free_models": ["deepseek-chat", "deepseek-reasoner"],
        "signup": "https://platform.deepseek.com/api_keys",
    },
    "venice": {
        "name": "Venice.ai",
        "base_url": "https://api.venice.ai/api/v1",
        "api_key_env": "VENICE_API_KEY",
        "prefixes": (),
        "free_tier": False,
        "free_models": ["venice-uncensored-1-2",
                        "qwen3-235b-a22b-instruct-2507",
                        "zai-org-glm-5-2", "deepseek-v3.2"],
        "signup": "https://venice.ai/settings/api",
    },
    "cerebras": {
        "name": "Cerebras",
        "base_url": "https://api.cerebras.ai/v1",
        "api_key_env": "CEREBRAS_API_KEY",
        "prefixes": ("csk-",),
        "free_tier": True,
        "free_models": ["llama-3.3-70b", "qwen-3-235b-a22b",
                        "openai/gpt-oss-120b"],
        "signup": "https://cloud.cerebras.ai",
    },
    "together": {
        "name": "Together AI",
        "base_url": "https://api.together.xyz/v1",
        "api_key_env": "TOGETHER_API_KEY",
        "prefixes": (),
        "free_tier": True,
        "free_models": ["meta-llama/Meta-Llama-3.1-8B-Instruct-Turbo",
                        "meta-llama/Llama-3.3-70B-Instruct-Turbo"],
        "signup": "https://api.together.ai/settings/api-keys",
    },
    "mistral": {
        "name": "Mistral AI",
        "base_url": "https://api.mistral.ai/v1",
        "api_key_env": "MISTRAL_API_KEY",
        "prefixes": (),
        "free_tier": True,
        "free_models": ["mistral-small-latest", "mistral-medium-latest"],
        "signup": "https://console.mistral.ai/api-keys",
    },
    "openai": {
        "name": "OpenAI",
        "base_url": "https://api.openai.com/v1",
        "api_key_env": "OPENAI_API_KEY",
        "prefixes": ("sk-", "sk-proj-"),
        "free_tier": False,
        "free_models": ["gpt-4o-mini", "gpt-4o"],
        "signup": "https://platform.openai.com/api-keys",
    },
    "anthropic": {
        "name": "Anthropic",
        "base_url": "https://api.anthropic.com/v1",
        "api_key_env": "ANTHROPIC_API_KEY",
        "prefixes": ("sk-ant-",),
        "free_tier": False,
        "free_models": ["claude-haiku-4-5", "claude-sonnet-4-5"],
        "signup": "https://console.anthropic.com/settings/keys",
    },
    "xai": {
        "name": "xAI",
        "base_url": "https://api.x.ai/v1",
        "api_key_env": "XAI_API_KEY",
        "prefixes": ("xai-",),
        "free_tier": False,
        "free_models": ["grok-4", "grok-3-mini"],
        "signup": "https://console.x.ai",
    },
    "huggingface": {
        "name": "Hugging Face",
        "base_url": "https://router.huggingface.co/v1",
        "api_key_env": "HF_TOKEN",
        "prefixes": ("hf_",),
        "free_tier": False,
        "free_models": [],
        "signup": "https://huggingface.co/settings/tokens",
    },
}

MAX_MODELS_PER_PROVIDER = 15


def mask_key(key: str) -> str:
    """Show only the start and end of a key, never the whole thing."""
    key = (key or "").strip()
    if len(key) <= 10:
        return key[:4] + "..."
    return key[:4] + "..." + key[-4:]


def _probe_models(provider_id: str, key: str, timeout: int = 10):
    """GET the provider's /v1/models with the key.

    Returns (http_status, models_list_or_None). Anthropic uses x-api-key
    instead of Bearer; every other provider here takes Bearer.
    """
    config = KNOWN_PROVIDERS[provider_id]
    headers = {"Accept": "application/json"}
    if provider_id == "anthropic":
        headers["x-api-key"] = key
        headers["anthropic-version"] = "2023-06-01"
    else:
        headers["Authorization"] = f"Bearer {key}"
    url = config["base_url"].rstrip("/") + "/models"
    try:
        response = httpx.get(url, headers=headers, timeout=timeout,
                             trust_env=False)
    except Exception:
        return None, None
    if response.status_code != 200:
        return response.status_code, None
    try:
        data = response.json()
    except ValueError:
        return response.status_code, None
    models = data.get("data") if isinstance(data, dict) else None
    if not isinstance(models, list):
        return response.status_code, None
    return 200, models


def detect_provider(key: str, hint: str | None = None):
    """Work out which provider a key belongs to.

    Returns (provider_id, models_list) on success, or (None, reason) when
    no provider accepted the key. The reason names what was tried, so the
    agent can tell the user what to check instead of guessing.
    """
    key = (key or "").strip()
    if not key:
        return None, "The key was empty."
    if len(key) < 8:
        return None, "The key is too short to be an API key."
    hint = (hint or "").strip().lower()
    if hint and hint not in ("auto", "auto-detect"):
        if hint not in KNOWN_PROVIDERS:
            return None, f"Unknown provider {hint!r}."
        status, models = _probe_models(hint, key)
        if status == 200 and models is not None:
            return hint, models
        return None, (
            f"The key was not accepted by {KNOWN_PROVIDERS[hint]['name']} "
            f"(HTTP {status or 'unreachable'}). Check the key or pick "
            "another provider.")
    # Prefix matches first — most keys are identified without probing
    # providers they do not belong to.
    ordered = []
    for provider_id, config in KNOWN_PROVIDERS.items():
        if any(key.startswith(prefix) for prefix in config["prefixes"]):
            ordered.append(provider_id)
    for provider_id in KNOWN_PROVIDERS:
        if provider_id not in ordered:
            ordered.append(provider_id)
    tried = []
    for provider_id in ordered:
        status, models = _probe_models(provider_id, key)
        if status == 200 and models is not None:
            return provider_id, models
        tried.append(f"{KNOWN_PROVIDERS[provider_id]['name']}: "
                     f"HTTP {status or 'unreachable'}")
    return None, (
        "No provider accepted this key. Tried: " + "; ".join(tried) +
        ". Check the key is complete (no missing characters) and that "
        "it belongs to one of the supported providers.")


def _write_env(key_env: str, key: str) -> None:
    """Write one KEY=... line into .env (replace if present, else append).

    Preserves every other line exactly. The file is created with mode
    0600 when it does not exist yet.
    """
    lines = []
    if ENV_PATH.exists():
        lines = ENV_PATH.read_text(encoding="utf-8").splitlines()
    pattern = re.compile(rf"^{re.escape(key_env)}=")
    replaced = False
    for i, line in enumerate(lines):
        if pattern.match(line.strip()):
            lines[i] = f"{key_env}={key}"
            replaced = True
    if not replaced:
        lines.append(f"{key_env}={key}")
    ENV_PATH.write_text("\n".join(lines) + "\n", encoding="utf-8")
    try:
        os.chmod(ENV_PATH, 0o600)
    except OSError:
        pass
    # Pick the key up in this process too, so the new models work at once
    # with no restart.
    load_dotenv(ENV_PATH, override=True)


def _free_model_ids(provider_id: str, live_models: list) -> list[str]:
    """Which model ids from the provider's live list to register.

    OpenRouter answers carry pricing — free means prompt price "0".
    Otherwise use the known-free list, intersected with what the provider
    actually returns (so a retired model is never added). When neither
    source applies, take up to 10 live models and let the health check
    sort out which ones really work.
    """
    config = KNOWN_PROVIDERS[provider_id]
    live_ids = []
    for model in live_models:
        model_id = model.get("id") if isinstance(model, dict) else None
        if model_id:
            live_ids.append(model_id)
    if not live_ids:
        return list(config["free_models"])
    priced_free = []
    for model in live_models:
        if not isinstance(model, dict):
            continue
        pricing = model.get("pricing") or {}
        prompt = pricing.get("prompt")
        if prompt in ("0", 0, "0.0", 0.0):
            priced_free.append(model["id"])
    if priced_free:
        return priced_free[:MAX_MODELS_PER_PROVIDER]
    known = [m for m in config["free_models"] if m in live_ids]
    if known:
        return known
    return live_ids[:10]


def _capabilities(model_id: str) -> list[str]:
    """Capability tags for a model id (vision when the name says so)."""
    lowered = model_id.lower()
    caps = ["chat", "code"]
    if any(word in lowered for word in
           ("vision", "vl", "multimodal", "90b", "11b")):
        caps.append("vision")
    return caps


def _add_models(provider_id: str, model_ids: list[str]) -> list[str]:
    """Add model entries to models.json, skipping ids already there.

    Returns the ids actually added.
    """
    try:
        data = json.loads(REGISTRY_PATH.read_text(encoding="utf-8"))
        entries = data if isinstance(data, list) else data.get("models", [])
    except (OSError, ValueError):
        entries = []
    existing = {m.get("id") for m in entries}
    config = KNOWN_PROVIDERS[provider_id]
    added = []
    for model_id in model_ids:
        if model_id in existing:
            continue
        display = model_id.split("/")[-1].replace("-", " ").title()
        entries.append({
            "id": model_id,
            "provider": "openai-compatible",
            "display_name": f"{display} ({config['name']})",
            "capabilities": _capabilities(model_id),
            "api_key_env": config["api_key_env"],
            "base_url": config["base_url"],
        })
        existing.add(model_id)
        added.append(model_id)
    REGISTRY_PATH.write_text(json.dumps(entries, indent=2, ensure_ascii=False)
                             + "\n", encoding="utf-8")
    return added


def setup_api_key(key: str, provider_hint: str | None = None) -> dict:
    """Detect a key's provider, save it to .env, register its free models.

    Returns a report dict: {ok, provider, provider_name, masked_key,
    added_models, already_present, note}. The key itself is never in it.
    """
    key = (key or "").strip()
    provider_id, result = detect_provider(key, provider_hint)
    if provider_id is None:
        return {"ok": False, "error": result, "masked_key": mask_key(key)}
    config = KNOWN_PROVIDERS[provider_id]
    live_models = result if isinstance(result, list) else []
    _write_env(config["api_key_env"], key)
    model_ids = _free_model_ids(provider_id, live_models)
    already = []
    try:
        data = json.loads(REGISTRY_PATH.read_text(encoding="utf-8"))
        entries = data if isinstance(data, list) else data.get("models", [])
        already = [m for m in model_ids
                   if m in {e.get("id") for e in entries}]
    except (OSError, ValueError):
        pass
    added = _add_models(provider_id, model_ids)
    note = ""
    if not config["free_tier"]:
        note = (f"{config['name']} has no standing free tier — it runs "
                "on credits, so check your balance there.")
    if provider_id == "huggingface":
        note = ("Hugging Face Inference Providers needs paid credits or "
                "PRO — this token is saved for API rate limits, no models "
                "were added.")
    return {
        "ok": True,
        "provider": provider_id,
        "provider_name": config["name"],
        "masked_key": mask_key(key),
        "added_models": added,
        "already_present": already,
        "note": note,
        "signup": config["signup"],
    }
