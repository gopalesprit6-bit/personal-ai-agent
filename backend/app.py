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
import api_health
import api_setup
import history
import memory as agent_memory
import model_discovery
import orchestrator
from style import ANSWER_STYLE
import team as team_mode
import vault
from providers import ModelUnavailable, chat
from registry import available_models, find_models, get_model, load_registry
from router import needed_capability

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


@app.post("/api/add-key")
def add_key(payload: dict):
    """Add an API key: paste the key, the agent detects the provider,
    saves it to .env and registers its free models. The key is never
    returned or logged — the report carries only a masked form."""
    key = (payload.get("key") or "").strip()
    provider = (payload.get("provider") or "").strip() or None
    if not key:
        return JSONResponse({"ok": False, "error": "No key given."},
                            status_code=400)
    return api_setup.setup_api_key(key, provider)


@app.get("/api/api-health")
def get_api_health():
    return api_health.load_report()


@app.post("/api/api-health/check")
def run_api_health_check():
    return api_health.check_all()


@app.get("/api/discovered-models")
def get_discovered_models():
    return model_discovery.load_discovered()


@app.post("/api/discovered-models/check")
def run_discovery():
    return model_discovery.discover()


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
    """Plain chat: route automatically unless the user picked a model.

    Auto routing prefers fast hosted models (audit 3 Dec 2026: the weak
    local llama3.2:3b refuses trivial questions like "17x6" and drops the
    security lens, so it is only a last resort). Candidates are tried in
    order — a model whose key is present but whose calls fail (e.g.
    DeepSeek at $0.00 balance → HTTP 402) falls through to the next one
    instead of failing the chat.
    """
    candidates: list = []
    if model_id and model_id != "auto":
        entry = get_model(model_id)
        if entry is None:
            return {"answer": f"Unknown model: {model_id}", "model": None,
                    "error": "unknown_model"}
        if not entry["available"]:
            return {"answer": f"Model {model_id} is not available right now.",
                    "model": model_id, "error": "model_unavailable"}
        candidates = [entry]
    else:
        candidates = find_models(needed_capability(message),
                                 prefer_local=False)
        if not candidates:
            return {"answer": _no_model_message(needed_capability(message)),
                    "model": None, "error": "no_model_available"}

    messages = []
    memory_block = agent_memory.system_block()
    system = ANSWER_STYLE
    if memory_block:
        system += "\n\n" + memory_block
    messages.append({"role": "system", "content": system})
    messages.append({"role": "user", "content": message})
    last_error: str | None = None
    last_id: str | None = None
    for entry in candidates:
        try:
            answer = chat(entry, messages)
            return {"answer": answer, "model": entry["id"]}
        except ModelUnavailable as error:
            last_error = str(error)
            last_id = entry["id"]
    return {"answer": last_error or "No chat model is available.",
            "model": last_id, "error": "model_unavailable"}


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
    # timeout_graceful_shutdown: in-flight connections are force-closed
    # after 20 s instead of hanging the shutdown (see the SIGTERM
    # handler below).
    uvicorn.run(app, host="0.0.0.0", port=port, timeout_graceful_shutdown=20)


# SIGTERM handling (hang fix, 4 Dec 2026): a deploy restart sends SIGTERM;
# uvicorn's graceful shutdown waits for in-flight requests, and a 21-minute
# Orchestrate task kept the connection open past systemd's 90 s
# TimeoutStopSec, so systemd SIGKILLed the process mid-request. Chain to
# uvicorn's own handler (graceful shutdown starts at once) and add a
# hard backstop: a watchdog thread force-exits after the grace period,
# so the process can never hang a restart again. (The Kali unit also
# gets TimeoutStopSec=30 — see USAGE.md section 23.)
_SIGTERM_GRACE_SECS = 20


def _force_exit_after_grace() -> None:
    import time

    time.sleep(_SIGTERM_GRACE_SECS)
    print("[shutdown] grace period over - force-exiting", flush=True)
    os._exit(0)


@app.on_event("startup")
def _install_sigterm_handler() -> None:
    import signal
    import threading

    try:
        previous = signal.getsignal(signal.SIGTERM)
    except ValueError:
        return  # not on the main thread (tests) - nothing to install

    def _on_sigterm(signum, frame):  # noqa: ARG001
        print("[shutdown] SIGTERM received - stopping", flush=True)
        if callable(previous):
            try:
                previous(signum, frame)  # uvicorn: begin graceful shutdown
            except Exception:  # noqa: BLE001 - the watchdog still fires
                pass
        threading.Thread(target=_force_exit_after_grace, daemon=True,
                         name="sigterm-watchdog").start()

    try:
        signal.signal(signal.SIGTERM, _on_sigterm)
    except ValueError:
        pass  # not on the main thread - nothing to install


# Background watchers: API health every 6 hours, free-model discovery
# once a day. Both write their reports to data/ (served by the endpoints
# above) and never interrupt a chat. A failed check is logged, not
# retried — the next scheduled run picks it up.
def _background_watchers() -> None:
    import threading
    import time

    def loop() -> None:
        cycle = 0
        while True:
            try:
                api_health.check_all()
            except Exception as error:  # noqa: BLE001 - a failed check must not kill the thread
                print(f"[api-health] check failed: {error}", flush=True)
            cycle += 1
            # Discovery once a day (every 4th health cycle).
            if cycle % 4 == 0:
                try:
                    model_discovery.discover()
                except Exception as error:  # noqa: BLE001 - same as above
                    print(f"[discovery] check failed: {error}", flush=True)
            for _ in range(6 * 60 * 60):
                time.sleep(1)

    thread = threading.Thread(target=loop, daemon=True,
                              name="api-watchers")
    thread.start()


@app.on_event("startup")
def _start_background_watchers():
    _background_watchers()
