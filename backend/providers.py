"""Talking to models: local Ollama and OpenAI-compatible hosted APIs."""

import json
import os

import httpx

OLLAMA_HOST = os.environ.get("OLLAMA_HOST", "http://localhost:11434").rstrip("/")


class ModelUnavailable(Exception):
    """Raised when a model cannot be reached or refuses the request."""


def _tool_call_text(message: dict) -> str | None:
    """Translate a native tool_calls reply into the agent's JSON text.

    Reasoning models (notably Groq's gpt-oss) sometimes answer with a
    native tool call and no text. The agent loop only reads text, so turn
    the first tool call into the {"thought", "tool", "args"} JSON it
    parses. Returns None when there is no usable tool call.
    """
    tool_calls = message.get("tool_calls") or []
    if not tool_calls:
        return None
    fn = (tool_calls[0].get("function") or {})
    name = fn.get("name")
    if not name:
        return None
    raw_args = fn.get("arguments") or {}
    if isinstance(raw_args, dict):
        args = raw_args
    else:
        try:
            args = json.loads(raw_args)
        except ValueError:
            args = {}
    if not isinstance(args, dict):
        args = {}
    return json.dumps({"thought": "", "tool": name, "args": args})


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
    if content:
        return content
    # A native tool call with no text: translate it instead of failing.
    text = _tool_call_text(message)
    if text:
        return text
    # Some reasoning models answer with a tool call and no text. That is
    # not a usable chat reply: say so cleanly so the caller can fall back
    # to another model instead of crashing on None.
    raise ModelUnavailable(
        f"Model '{entry['id']}' answered with a tool call and no text."
    )


def _hosted_chat(entry: dict, messages: list[dict], timeout: float = 120) -> str:
    api_key = os.environ.get(entry.get("api_key_env", ""), "")
    if not api_key:
        raise ModelUnavailable(
            f"No API key found for {entry.get('display_name', entry['id'])}. "
            f"Set {entry.get('api_key_env')} in .env."
        )
    base_url = entry.get("base_url", "https://api.openai.com/v1").rstrip("/")
    headers = {"Authorization": f"Bearer {api_key}"}

    def _post(msgs):
        # trust_env=False: proxy env vars must not break model calls.
        try:
            return httpx.post(
                f"{base_url}/chat/completions",
                json={"model": entry["id"], "messages": msgs},
                headers=headers,
                timeout=timeout,
                trust_env=False,
            )
        except httpx.ConnectError:
            raise ModelUnavailable(
                f"Could not reach {base_url}. Check the network.")
        except httpx.HTTPError as error:
            raise ModelUnavailable(f"Could not reach {base_url}: {error}")

    response = _post(messages)
    if (response.status_code == 400 and messages
            and "tool choice" in response.text.lower()):
        # Groq rejects a native tool call when no tools were declared
        # (gpt-oss emits one for tool-JSON prompts, e.g. the planner /
        # decide prompts that ask for {"tool": ..., "args": ...}). Ask
        # once more, as plain text — the retry is the same prompt, only
        # the instruction changes, so a model that obeys it answers in
        # text and the 400 goes away.
        retry_messages = [dict(m) for m in messages]
        retry_messages[-1] = dict(retry_messages[-1])
        retry_messages[-1]["content"] = (
            str(retry_messages[-1].get("content", ""))
            + "\n\nReply as plain text only. Do not emit a function call "
              "or tool call.")
        response = _post(retry_messages)
    if response.status_code == 401:
        raise ModelUnavailable(f"API key rejected for {entry['id']}. Check .env.")
    if response.status_code != 200:
        raise ModelUnavailable(
            f"Hosted API returned HTTP {response.status_code}: "
            f"{response.text[:300]}")
    message = response.json()["choices"][0]["message"]
    content = message.get("content")
    if content:
        return content
    # A native tool call with no text: translate it instead of failing.
    text = _tool_call_text(message)
    if text:
        return text
    raise ModelUnavailable(
        f"Model '{entry['id']}' answered with a tool call and no text."
    )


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
