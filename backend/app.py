"""Personal AI Agent backend: serves the chat page and the JSON API.

Endpoints:
  GET  /                the chat page
  GET  /api/models      registered models with availability
  POST /api/chat        {"message", "model" (optional, "auto" default), "mode": chat|team|agent|orchestrate, "orchestrate_kind" (optional, "answer"|"task")}
  POST /api/team        {"task"}  - team mode only
  POST /api/agent       {"task"}  - agent mode only
  POST /api/orchestrate {"message"} or {"task"} - multi-model orchestration
  GET  /api/history     recent conversation history
  GET  /api/new-models  models the watcher has spotted recently
  GET  /api/health      liveness check

Run with:  python -m uvicorn backend.app:app --host 0.0.0.0 --port 8000
"""

import json
import os
import sys
from pathlib import Path

from dotenv import load_dotenv
from fastapi import FastAPI
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles

sys.path.insert(0, str(Path(__file__).resolve().parent))

import agent as agent_mode
import history
import memory as agent_memory
import orchestrator
import team as team_mode
import vault
from providers import ModelUnavailable, chat
from registry import available_models, get_model, load_registry
from router import route

load_dotenv(Path(__file__).resolve().parent.parent / ".env")

PROJECT_DIR = Path(__file__).resolve().parent.parent
FRONTEND_DIR = PROJECT_DIR / "frontend"
NEW_MODELS_PATH = PROJECT_DIR / "data" / "new-models.json"

app = FastAPI(title="Personal AI Agent")


@app.get("/")
def index():
    return FileResponse(FRONTEND_DIR / "index.html")


app.mount("/static", StaticFiles(directory=FRONTEND_DIR), name="static")


@app.get("/api/health")
def health():
    return {"ok": True}


@app.get("/api/models")
def models():
    return {"models": available_models()}


@app.get("/api/history")
def get_history(limit: int = 50):
    return {"history": history.recent(limit)}


@app.delete("/api/history")
def delete_history():
    return {"deleted": history.clear()}


@app.get("/api/new-models")
def new_models():
    if not NEW_MODELS_PATH.exists():
        return {"new_models": []}
    try:
        return {"new_models": json.loads(NEW_MODELS_PATH.read_text(encoding="utf-8"))}
    except ValueError:
        return {"new_models": []}


def _no_model_message(capability: str) -> str:
    if capability == "vision":
        return (
            "No vision-capable model is registered or available. Add a vision "
            "model (for example llava:7b) to models.json and pull it with "
            "`ollama pull llava:7b`."
        )
    if capability == "code":
        return (
            "No code-capable model is registered or available. Add a code model "
            "(for example qwen2.5-coder:7b) to models.json and pull it with "
            "`ollama pull qwen2.5-coder:7b`."
        )
    return (
        "No chat model is available. Start Ollama and pull a model "
        "(`ollama pull llama3.2`), or add a hosted model in models.json "
        "with its key in .env."
    )


def _do_chat(message: str, model_id: str | None) -> dict:
    """Plain chat: route automatically unless the user picked a model."""
    if model_id and model_id != "auto":
        entry = get_model(model_id)
        if entry is None:
            return {"answer": f"Unknown model: {model_id}", "model": None,
                    "error": "unknown_model"}
        if not entry["available"]:
            return {"answer": f"Model {model_id} is not available right now.",
                    "model": model_id, "error": "model_unavailable"}
    else:
        entry = route(message)
        if entry is None:
            from router import needed_capability
            return {"answer": _no_model_message(needed_capability(message)),
                    "model": None, "error": "no_model_available"}

    try:
        messages = []
        memory_block = agent_memory.system_block()
        if memory_block:
            messages.append({"role": "system", "content": memory_block})
        messages.append({"role": "user", "content": message})
        answer = chat(entry, messages)
    except ModelUnavailable as error:
        return {"answer": str(error), "model": entry["id"],
                "error": "model_unavailable"}
    return {"answer": answer, "model": entry["id"]}


# Phrases that mean "remember this durably". The fact is the text after
# the phrase. Only explicit remember requests are stored - the agent never
# guesses a fact from a passing remark.
_REMEMBER_PREFIXES = (
    "remember that ", "remember: ", "remember ", "note that ",
    "yaad rakhna ", "yaad rakh ", "remember this: ",
)


def _remember_from_message(message: str) -> str | None:
    """Extract a durable fact from an explicit remember request, or None.

    Returns the fact text when the message starts with (or contains) a
    remember phrase, and stores it in memory. Nothing else is stored.
    """
    lowered = message.lower().strip()
    for prefix in _REMEMBER_PREFIXES:
        idx = lowered.find(prefix)
        if idx != -1:
            fact = message[idx + len(prefix):].strip().rstrip(".")
            if fact and agent_memory.remember(fact):
                return fact
            if fact:
                return fact  # already remembered - still confirm it
    return None


@app.post("/api/chat")
def chat_endpoint(payload: dict):
    message = (payload.get("message") or "").strip()
    mode = payload.get("mode", "chat")
    model_id = payload.get("model")
    visible = bool(payload.get("visible"))
    if not message:
        return JSONResponse({"answer": "Type a message first.", "model": None},
                            status_code=400)

    # Explicit "remember ..." requests are stored in memory first, and the
    # reply confirms it. Nothing else is auto-stored.
    remembered = _remember_from_message(message)

    if mode == "team":
        result = team_mode.run(message)
    elif mode == "agent":
        result = agent_mode.run(message)
    elif mode == "orchestrate":
        result = _do_orchestrate(message, payload.get("orchestrate_kind"),
                                 visible=visible)
    else:
        result = _do_chat(message, model_id)

    if remembered:
        result["answer"] = (
            f"Remembered: {remembered}\n\n" + result.get("answer", ""))
        result["remembered"] = remembered
    result.setdefault("mode", mode)
    history.append(mode, result.get("model"), message, result.get("answer", ""),
                   {"steps": result.get("steps"), "parts": result.get("parts")})
    return result


# Words that mark a message as a job to DO rather than a question to answer.
# Used only when the user picks Orchestrate mode without choosing a kind.
_TASK_STARTERS = (
    "do ", "run ", "open ", "create ", "make ", "write ", "find ", "check ",
    "login", "log in", "search ", "download ", "install ", "delete ",
    "move ", "copy ", "ping ", "go on ", "start ", "build ", "fix ",
    "convert ", "upload ", "send ",
)


def _do_orchestrate(message: str, kind: str | None,
                    visible: bool = False) -> dict:
    """Orchestrate mode: answer a question with all models, or do a task."""
    if kind not in ("answer", "task"):
        lowered = message.lower()
        kind = ("task" if lowered.startswith(_TASK_STARTERS)
                or " and then " in lowered else "answer")
    if kind == "task":
        result = orchestrator.task(message, visible=visible)
        result["mode"] = "orchestrate-task"
    else:
        result = orchestrator.answer(message)
        result["mode"] = "orchestrate"
    return result


@app.post("/api/orchestrate")
def orchestrate_endpoint(payload: dict):
    """Direct orchestration endpoint: {"message": ...} to answer a question,
    or {"task": ...} to do a task. "kind": "answer"|"task" overrides.
    "visible": true runs shell steps in a real terminal window."""
    message = (payload.get("message") or payload.get("task") or "").strip()
    kind = payload.get("kind")
    visible = bool(payload.get("visible"))
    if not message:
        return JSONResponse(
            {"answer": "Give me a question or a task first.", "model": None},
            status_code=400)
    if kind is None:
        kind = "task" if payload.get("task") else "answer"
    result = _do_orchestrate(message, kind, visible=visible)
    mode = result.get("mode", "orchestrate")
    history.append(mode, result.get("model"), message, result.get("answer", ""),
                   {"steps": result.get("steps"), "parts": result.get("parts")})
    return result


@app.post("/api/team")
def team_endpoint(payload: dict):
    task = (payload.get("task") or "").strip()
    if not task:
        return JSONResponse({"answer": "Give the team a task first.", "model": None},
                            status_code=400)
    result = team_mode.run(task)
    result.setdefault("mode", "team")
    history.append("team", result.get("model"), task, result.get("answer", ""),
                   {"parts": result.get("parts")})
    return result


@app.post("/api/agent")
def agent_endpoint(payload: dict):
    task = (payload.get("task") or "").strip()
    if not task:
        return JSONResponse({"answer": "Give the agent a task first.", "model": None},
                            status_code=400)
    result = agent_mode.run(task)
    result.setdefault("mode", "agent")
    history.append("agent", result.get("model"), task, result.get("answer", ""),
                   {"steps": result.get("steps")})
    return result


@app.get("/api/vault")
def vault_list():
    """Saved logins, names only (site, username, url). Never a password."""
    return {"logins": vault.list_logins(), "backend": vault.backend_name()}


@app.post("/api/vault")
def vault_save(payload: dict):
    """Save a login: {"site", "username", "password", "url" (optional)}.

    The password is encrypted into the vault and never echoed back, never
    logged, and never written to history. Save logins here, never in chat.
    """
    try:
        saved = vault.save_login(
            payload.get("site", ""), payload.get("username", ""),
            payload.get("password", ""), payload.get("url", ""))
    except ValueError as error:
        return JSONResponse({"error": str(error)}, status_code=400)
    return {"saved": saved}


@app.delete("/api/vault/{site}")
def vault_delete(site: str):
    if not vault.delete_login(site):
        return JSONResponse({"error": f"No saved login for {site!r}"},
                            status_code=404)
    return {"deleted": site}


@app.post("/api/vault/login")
def vault_login_endpoint(payload: dict):
    """Log in with a saved credential: {"site": ...}.

    Runs the browser login flow and reports success/failure. The password
    is never returned, logged, or written to history.
    """
    site = (payload.get("site") or "").strip()
    if not site:
        return JSONResponse({"error": "Give a site name."}, status_code=400)
    import browser_tools

    result = browser_tools.vault_login(site)
    return {"site": site, "result": result}


@app.get("/api/memory")
def memory_list():
    """All remembered facts."""
    return {"facts": agent_memory.load()}


@app.post("/api/memory")
def memory_save(payload: dict):
    """Remember one fact: {"fact": ...}. Only what the user stated."""
    fact = (payload.get("fact") or "").strip()
    if not fact:
        return JSONResponse({"error": "Give a fact to remember."},
                            status_code=400)
    stored = agent_memory.remember(fact)
    return {"remembered": fact, "stored": stored}


@app.delete("/api/memory")
def memory_delete(payload: dict):
    """Forget facts containing the given text: {"fact": ...}."""
    fact = (payload.get("fact") or "").strip()
    if not fact:
        return JSONResponse({"error": "Give the fact to forget."},
                            status_code=400)
    removed = agent_memory.forget(fact)
    return {"forgotten": fact, "removed": removed}


if __name__ == "__main__":
    import uvicorn

    port = int(os.environ.get("PORT", "8000"))
    uvicorn.run(app, host="0.0.0.0", port=port)
