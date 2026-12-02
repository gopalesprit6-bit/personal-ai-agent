# Personal AI Agent

A self-hosted personal AI assistant that runs on your own machine — one chat
window, many models behind it, and the ability to do real work on the machine.
Everything runs locally; conversation data never leaves your machine unless
you deliberately pick a hosted model.

- **Chat** — talk to a model, or let the Auto router pick one for you.
- **Team** — a task is split into 2–5 parts, run in parallel on
  capability-matched models, then merged into one final answer.
- **Agent** — the model uses tools (shell, read/write files, list folders,
  and a real Chromium browser) inside one workspace folder, up to 25 steps,
  every action logged. It keeps working until the task is done or it is
  genuinely blocked, and then it tells you exactly what it needs.
- **New-model watcher** — checks public model hubs every 6 hours and records
  newly released models. It never downloads or connects anything.

## What you need

- Python 3.10 or newer
- [Ollama](https://ollama.com/download) for local models (the setup script
  installs it if it can, otherwise it prints the manual steps)
- [Tailscale](https://tailscale.com/download) if you want to reach the agent
  from other devices

## Setup

### Linux

```bash
bash setup.sh
```

This installs Ollama if missing, pulls local models that fit your RAM
(under 8 GB: `llama3.2:3b`; 8–15 GB: `llama3.2` + `qwen2.5-coder:7b`;
16 GB and up: also `llava:7b` for vision), creates a Python venv, installs
dependencies, copies `.env.example` to `.env`, installs a systemd user
service so the backend starts at login, and schedules the watcher in cron
(every 6 hours).

Then open http://localhost:8000 — or start it by hand with `./start.sh`.

### macOS

```bash
bash setup.sh
```

Same script, it detects macOS itself. Ollama is installed via Homebrew if
available (`brew install --cask ollama`); without Homebrew it prints the
download link. Autostart uses launchd (`~/Library/LaunchAgents/`), the
watcher uses cron (every 6 hours). Then open http://localhost:8000.

### Windows

In PowerShell, from this folder:

```powershell
.\setup.ps1
```

This installs Ollama via winget if available (otherwise it prints the
download link), pulls the same RAM-fitted models, creates the venv,
installs dependencies, creates `.env`, registers a Task Scheduler task
that starts the agent at logon, and schedules the watcher every 6 hours.
Then open http://localhost:8000 — or double-click `start-agent.bat`.

If PowerShell blocks the script, run this once first (as your normal user):

```powershell
Set-ExecutionPolicy -Scope CurrentUser RemoteSigned
```

## Reaching it over Tailscale

The server listens on `0.0.0.0:8000`, so it answers on every interface,
including the Tailscale one. From any device signed into the same tailnet:

```
http://<tailscale-ip>:8000
```

Find the machine's Tailscale IP with `tailscale ip -n 1` (the setup script
prints it). Nothing is exposed to the public internet and there is no
account system — Tailscale membership is the gate, so keep your tailnet
private. The terminal client works the same way:

```bash
python cli.py --url http://<tailscale-ip>:8000 "summarise this file for me"
```

## Using it

New here? Read **[USAGE.md](USAGE.md)** — the plain-language guide:
install, the four modes, saved logins, memory, visible terminal, the
half-answer rule, adding your own model, Kali always-ready, and
troubleshooting.

- **Mode buttons** switch between Chat, Team, Agent, and Orchestrate. In Team,
  Agent, and Orchestrate mode the model selector is disabled — those modes
  pick models themselves.
- **Orchestrate** is the all-models mode: pick "Answer a question" to have
  the question split into pieces, each answered by the best-suited model,
  and merged into one organised answer; pick "Do a task" to have the task
  planned with the strongest model and executed step by step with all
  models helping where a decision is needed. Details: `ORCHESTRATION.md`.
- **Auto** in the model selector lets the router decide: coding questions go
  to a code-capable model, image questions to a vision-capable model,
  everything else to a general chat model. Local models are preferred.
- Every answer shows which model gave it. In Agent mode you also see each
  tool step; in Team mode you see which model did which part.
- History is kept in `data/history.jsonl` on this machine.
- Tool actions are logged in `logs/tool-actions.log` — read it any time to
  see exactly what the agent did.
- The agent can only work inside the `workspace/` folder. Put files there
  when you want it to work on them.

## How autonomous can it be?

Honestly, it depends on the model behind it.

- **Small local models** (3B–8B on Ollama) handle simple tool tasks well:
  list files, read a document, run a command, open a web page and summarise
  it. They struggle with long multi-step jobs and with strict JSON tool
  calls, and they may need you to break a big task into smaller ones.
- **Long multi-step autonomous work** — research a topic across several
  pages, gather results, write a report — works best with a strong hosted
  model registered in `models.json` (API key in `.env`). That is the
  trade-off: local is free and private, hosted is smarter.
- **The agent only runs while the machine is on.** Unlike a cloud
  assistant, it cannot work while the machine is off or asleep. If you
  start a long Agent task, leave the machine awake until it finishes.
- **It stops when it is blocked.** If a task needs a login, a one-time
  code, a human decision, or a payment, the agent stops and tells you
  exactly what it needs instead of guessing. The browser keeps a persistent
  profile in `data/browser-profile`, so sites where you are already signed
  in stay signed in — but the agent never asks for, stores, or types
  passwords.

## Adding models

Full step-by-step guide — adding a model yourself, running it on a
Windows PC, running it on a Kali Linux VM, and where the free Gemini key
comes from: [MODELS-AND-SETUP-GUIDE.md](MODELS-AND-SETUP-GUIDE.md).

Edit `models.json`. Local entries look like this:

```json
{"id": "llama3.2", "display_name": "Llama 3.2 (local)",
 "provider": "ollama", "capabilities": ["chat"]}
```

Capabilities are any of `chat`, `code`, `vision`, `audio`. For a hosted
model, use provider `openai-compatible` and add `api_key_env` (the `.env`
variable holding the key) and `base_url`. A hosted model only counts as
available when its key is present in `.env` — see `.env.example`.

### Add your own model (quick)

1. Put the provider's API key in `.env` (one line, e.g. `MY_KEY=...`).
2. Add one entry to `models.json`:
   ```json
   {"id": "my-model", "display_name": "My Model (hosted)",
    "provider": "openai-compatible", "base_url": "https://api.example.com/v1",
    "api_key_env": "MY_KEY", "capabilities": ["chat"]}
   ```
3. Restart the agent. The model appears in the selector when its key is
   present in `.env`; without the key it stays hidden. A local Ollama
   model needs no key — just `ollama pull <name>` and an `ollama` entry.

To see what the watcher found lately: open the API at
`http://localhost:8000/api/new-models`, or read `data/new-models.json`.
New models are recorded only — add them to `models.json` yourself.

## Terminal client

```bash
python cli.py "what is 2 + 2?"
python cli.py --model qwen2.5-coder:7b "write a python function that reverses a string"
python cli.py --team "plan a weekend trip to Jaipur and draft the packing list"
python cli.py --agent "list the files in the workspace and tell me which are text files"
python cli.py --url http://<tailscale-ip>:8000 "hi from my laptop"
```

## Running on a VM

A VM is just a machine running a guest operating system — the setup scripts
detect the **guest OS** and work exactly the same as on a physical machine.
Pick the script for the guest OS: `setup.sh` for a Linux or macOS guest,
`setup.ps1` for a Windows guest. Tailscale is what makes the VM reachable:
install Tailscale inside the guest, join the same tailnet, and the agent is
available at the VM's Tailscale IP on port 8000. Nothing else about the
setup changes — the guest's RAM still decides which local models get pulled,
and autostart is installed inside the guest (systemd / launchd / Task
Scheduler) so the agent comes back up when the VM restarts. For a
Kali Linux VM specifically — Tailscale inside the VM, RAM sizing per
model, and reaching it from the host — see
[MODELS-AND-SETUP-GUIDE.md](MODELS-AND-SETUP-GUIDE.md).

## Files

| Path | What it is |
|---|---|
| `backend/app.py` | FastAPI backend + API (`/api/chat`, `/api/team`, `/api/agent`, `/api/orchestrate`, `/api/models`) |
| `backend/orchestrator.py` | Orchestrate mode: all models together (answer + task flows) |
| `backend/registry.py` | Loads `models.json`, checks availability |
| `backend/providers.py` | Ollama + OpenAI-compatible hosted calls |
| `backend/router.py` | Auto model routing by message content |
| `backend/team.py` | Team mode orchestration |
| `backend/agent.py` | Agent mode tool loop (max 25 steps, plan-act-verify) |
| `backend/browser_tools.py` | Chromium browser tool (persistent profile) |
| `backend/tools.py` | Shell / file / browser tools, blocklist, action log |
| `backend/watcher.py` | New-model watcher (Hugging Face + Ollama library) |
| `backend/history.py` | Conversation history file |
| `frontend/index.html` | Dark chat UI |
| `cli.py` | Terminal client |
| `models.json` | Model registry (edit to add models) |
| `MODELS-AND-SETUP-GUIDE.md` | Adding models, Windows PC + Kali VM setup, key sources |
| `setup.sh` / `setup.ps1` | One-command setup (Linux/macOS / Windows) |
| `start.sh` / `start-agent.bat` | Manual start (Linux/macOS / Windows) |
| `service/` | systemd unit (Linux) and launchd plist (macOS) |
| `workspace/` | The agent's sandbox folder |
| `data/history.jsonl` | Conversation history |
| `data/browser-profile` | Chromium profile — signed-in sites stay signed in |
| `data/new-models.json` | Models the watcher spotted |
| `logs/tool-actions.log` | Every tool action the agent took |

## Troubleshooting

- **"No chat model is available"** — Ollama is not running, or no model is
  downloaded. Run `ollama serve` in one terminal and
  `ollama pull llama3.2` in another, then reload the page.
- **Page does not load** — check the backend is running:
  `curl http://localhost:8000/api/health` should print `{"ok": true}`.
  If autostart did not take, run `./start.sh` (Linux/macOS) or
  `start-agent.bat` (Windows) and watch the output.
- **A model answer is empty or weird** — small local models sometimes ignore
  the JSON tool format in Agent mode; the loop treats plain text as the final
  answer. A bigger model (8B+) behaves better.
- **"Browser not installed" in Agent mode** — Playwright or Chromium is
  missing. Run `.venv/bin/python -m playwright install chromium`
  (Linux/macOS) or `.venv\Scripts\python.exe -m playwright install chromium`
  (Windows). On Linux, if Chromium fails to launch for missing system
  libraries, run `sudo .venv/bin/python -m playwright install-deps chromium`.
  Everything else works without the browser.
- **Watcher finds nothing** — it needs internet to reach the model hubs, and
  it only records models it has not seen before. Check `logs/watcher.log`.
