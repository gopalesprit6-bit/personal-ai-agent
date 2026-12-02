"""Talking to models: local Ollama and OpenAI-compatible hosted APIs."""

import os

import httpx

OLLAMA_HOST = os.environ.get("OLLAMA_HOST", "http://localhost:11434").rstrip("/")


class ModelUnavailable(Exception):
    """Raised when a model cannot be reached or refuses the request."""


def _ollama_chat(entry: dict, messages: list[dict], timeout: float = 120) -> str:
    payload = {
        "model": entry["id"],
        "messages": messages,
        "stream": False,
    }
    try:
        # trust_env=False: proxy env vars must not break local Ollama calls.
        response = httpx.post(f"{OLLAMA_HOST}/api/chat", json=payload,
                              timeout=timeout, trust_env=False)
    except httpx.ConnectError:
        raise ModelUnavailable(
            "Ollama is not running on this machine. Start it with `ollama serve` "
            "or run setup.sh / setup.ps1 again."
        )
    except httpx.HTTPError as error:
        raise ModelUnavailable(f"Could not reach Ollama: {error}")
    if response.status_code == 404:
        raise ModelUnavailable(
            f"Model '{entry['id']}' is not downloaded. Run `ollama pull {entry['id']}`."
        )
    if response.status_code != 200:
        raise ModelUnavailable(f"Ollama returned HTTP {response.status_code}.")
    message = response.json().get("message", {})
    content = message.get("content")
    if not content:
        # Some reasoning models answer with a tool call and no text. That is
        # not a usable chat reply: say so cleanly so the caller can fall back
        # to another model instead of crashing on None.
        raise ModelUnavailable(
            f"Model '{entry['id']}' answered with a tool call and no text."
        )
    return content


def _hosted_chat(entry: dict, messages: list[dict], timeout: float = 120) -> str:
    api_key = os.environ.get(entry.get("api_key_env", ""), "")
    if not api_key:
        raise ModelUnavailable(
            f"No API key found for {entry.get('display_name', entry['id'])}. "
            f"Set {entry.get('api_key_env')} in .env."
        )
    base_url = entry.get("base_url", "https://api.openai.com/v1").rstrip("/")
    headers = {"Authorization": f"Bearer {api_key}"}
    payload = {"model": entry["id"], "messages": messages}
    try:
        # trust_env=False: proxy env vars must not break model calls.
        response = httpx.post(
            f"{base_url}/chat/completions",
            json=payload,
            headers=headers,
            timeout=timeout,
            trust_env=False,
        )
    except httpx.ConnectError:
        raise ModelUnavailable(f"Could not reach {base_url}. Check the network.")
    except httpx.HTTPError as error:
        raise ModelUnavailable(f"Could not reach {base_url}: {error}")
    if response.status_code == 401:
        raise ModelUnavailable(f"API key rejected for {entry['id']}. Check .env.")
    if response.status_code != 200:
        raise ModelUnavailable(f"Hosted API returned HTTP {response.status_code}.")
    message = response.json()["choices"][0]["message"]
    content = message.get("content")
    if not content:
        # Reasoning models (notably Groq's gpt-oss) sometimes answer with a
        # native tool call and no text, which Groq itself rejects with
        # HTTP 400 when no tools were sent. Treat it as unusable so the
        # caller can fall back to another model instead of crashing on None.
        raise ModelUnavailable(
            f"Model '{entry['id']}' answered with a tool call and no text."
        )
    return content


def chat(entry: dict, messages: list[dict], timeout: float = 120) -> str:
    """Send a chat message list to one model entry and return its reply text."""
    if entry.get("provider") == "ollama":
        return _ollama_chat(entry, messages, timeout)
    return _hosted_chat(entry, messages, timeout)


def chat_text(entry: dict, text: str, system: str | None = None) -> str:
    """One-shot helper: a single user message, optionally with a system prompt."""
    messages = []
    if system:
        messages.append({"role": "system", "content": system})
    messages.append({"role": "user", "content": text})
    return chat(entry, messages)
