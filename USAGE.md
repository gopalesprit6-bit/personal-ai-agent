# How to use the Personal AI Agent

A plain-language guide. If you can read this, you can run the agent.

## 1. Install on a fresh PC

**Windows** — double-click **`install.bat`** in this folder. That is the
whole install. It checks for Python 3.11+ and Git first and installs
them with winget if they are missing (if winget cannot, it prints the
exact download link). Then it runs the full setup: Ollama, local models
that fit your RAM, the Python environment, Playwright Chromium. It
creates Desktop, Start Menu and Startup shortcuts, and opens
http://localhost:8000.

**Kali / Linux** — run **`./install.sh`** (as root on Kali, so it can
install the systemd service: `sudo ./install.sh`). It auto-installs
python3, git and Ollama if missing (apt / official installer), pulls
the small base model `llama3.2:3b` if no model is present yet, installs
the systemd service, and puts a launcher in the applications menu.
Kali uses port **8001**; other Linux uses **8000**.

What a fresh PC downloads (approximate, all free): Python ~100 MB,
Git ~300 MB, Ollama ~600 MB, local models ~2 GB (low RAM) to ~12 GB
(16 GB+ RAM), Playwright Chromium ~125 MB, Python packages ~50-100 MB.
See `INSTALL-WINDOWS.md` / `INSTALL-LINUX.md` for the exact list.

## 2. Everything you have to download separately (complete list)

Nothing here is a surprise — this is the whole list. The installer
tries to auto-install anything that is missing (winget on Windows,
apt on Linux). If it cannot install something, it prints exactly what
is still missing and the link to get it. Nothing about the downloads
is left for you to guess.

| What | Size | Where to get it | Notes |
|---|---|---|---|
| Python 3 (3.11+) | ~30 MB installer | https://www.python.org/downloads/ — or winget (`winget install Python.Python.3.12`) / apt (`sudo apt-get install python3 python3-venv python3-pip`) | Required. The installer auto-installs it if missing. |
| Git | ~60 MB | https://git-scm.com/download/ — or winget (`winget install Git.Git`) / apt (`sudo apt-get install git`) | Required, to clone this repo. The installer auto-installs it if missing. |
| Ollama | ~1 GB (download ~600 MB) | https://ollama.com/download | Required for local models. The installer auto-installs it if missing. |
| Ollama model: llama3.2:3b (minimum) | ~2 GB | `ollama pull llama3.2:3b` | The minimum local model. Chat works with just this one — no API key needed. |
| Ollama model: qwen2.5-coder:7b | ~4.7 GB | `ollama pull qwen2.5-coder:7b` | Code model. Pulled automatically on machines with 8 GB+ RAM. |
| Ollama model: llava:7b | ~4.7 GB | `ollama pull llava:7b` | Vision model (reads images). Pulled automatically on machines with 16 GB+ RAM. |
| Ollama model: Dolphin Mistral 24B Q3_K_M | ~11 GB | `ollama pull hf.co/bartowski/cognitivecomputations_Dolphin-Mistral-24B-Venice-Edition-GGUF:Q3_K_M` | The big local model. Pulled only on request, not by the installer. |
| Playwright Chromium | ~125 MB | Automatic — the setup downloads it (`playwright install chromium`) | No manual download. Only needed for the browser tool. |
| Python packages | ~50-100 MB | Automatic — `pip install -r requirements.txt` | No manual download. FastAPI, uvicorn, httpx and the rest. |

The full local-model set used here is about **22 GB** in total
(2 + 4.7 + 4.7 + 11 GB). You do **not** need all of it: the minimum
is just `llama3.2:3b` (~2 GB), and the installer only pulls the models
that fit your machine's RAM. Everything on this list is free — no
purchase, no subscription. The only thing that ever needs a key is a
hosted model (Gemini, Groq, DeepSeek, Venice), and those are optional.

## 3. The four modes

Open the agent page (Windows: http://localhost:8000, Kali:
http://localhost:8001). The mode buttons are at the top.

- **Chat** — talk to one model. Pick a model, or leave it on Auto and
  the router picks one. Example: "Explain photosynthesis in simple
  words." You get one answer from one model.
- **Team** — a task is split into 2-5 parts, run in parallel on
  capability-matched models, then merged into one answer. Example:
  "Plan a weekend trip to Jaipur and draft the packing list."
- **Agent** — the model uses tools (shell, read/write files, list
  folders, a real Chromium browser) inside the `workspace/` folder,
  up to 25 steps. Example: "List the text files in the workspace and
  tell me which is the longest." It keeps working until the task is
  done or it is genuinely blocked, then it tells you exactly what it
  needs. Every tool action is logged in `logs/tool-actions.log`.
  Agent mode only does exactly what you ask — it will not create, move, or delete files unless the task explicitly asks for it.
- **Orchestrate** — all models together. Pick one of the two:
  - **Answer a question** — the question is split into pieces, each
    piece goes to the best-suited model, and you get one systematic
    answer. Example: "Why is the sky blue, and how do rainbows form?"
  - **Do a task** — the task is planned with the strongest model and
    executed step by step, with all models helping where a decision is
    needed. Example: "Ping google.com and report the result."

## 4. Secure vault (saved logins)

The **Saved Logins** panel on the agent page stores logins encrypted
on this machine only. To save one: type the site name, the site URL,
your username and your password, and click Save. The password is
encrypted (Fernet) and stored in `data/vault.json` with a key in
`data/vault.key` — both files are readable only by you. The password is
never shown, never logged, and never leaves this machine.

Once a login is saved, you can ask the agent to sign in with it (the
"Log in" button, or an Orchestrate / Agent task that needs that site).
The agent fills the username and password from the vault and submits
the form. It will never type a password that is not saved in the vault,
and it never asks you for a password in chat.

## 5. Memory

Tell the agent something to remember by writing it in chat, for
example: "remember that my favourite colour is teal" or "note that the
project deadline is 15 December". The agent stores it and brings it up
when it is relevant later — ask "what is my favourite colour?" and it
will answer from memory.

The **Memory** panel on the agent page lists everything it remembers.
You can delete any fact there, and you can add one directly. Memory
lives in `data/memory.json` on this machine only.

## 6. Visible terminal

Tick the **"Run in visible terminal"** checkbox before you send a task.
The agent then runs the command in a real terminal window on your
screen — Windows opens a PowerShell window, Kali opens a qterminal
window — so you can watch every line as it is typed and see the result
yourself. The window stays open after the command finishes. The chat
also gives you a systematic written result of the same run, so you get
both: the live terminal and the summary.

### If a tool is missing, the agent downloads it itself

If a task needs a tool that is not installed, the agent downloads it
itself (apt/pip/curl) and waits up to 10 minutes for the download to
finish, then uses the tool and reports the result. On Kali it installs
with sudo (passwordless). No extra step is needed from you.

## 7. The half-answer rule

If a model gives a half answer, or cannot answer a piece at all, the
agent does **not** accept it. It breaks that piece down again into
smaller pieces, gives them to all the free models, and repeats until a
complete answer comes out. It never gives up on a piece and never
invents an answer — if a piece is still incomplete after the retries,
it tells you plainly which models tried and what is missing. This
costs nothing extra: only free models are ever used.

## 8. Add your own model

1. Put the provider's API key in `.env` (one line, e.g. `MY_KEY=...`).
   Get the key from the provider's website (Groq, Gemini, DeepSeek,
   Venice, OpenAI, or any OpenAI-compatible provider).
2. Add one entry to `models.json`:
   ```json
   {"id": "my-model", "display_name": "My Model (hosted)",
    "provider": "openai-compatible", "base_url": "https://api.example.com/v1",
    "api_key_env": "MY_KEY", "capabilities": ["chat"]}
   ```
3. Restart the agent. The model appears in the selector when its key is
   present in `.env`; without the key it stays hidden. A local Ollama
   model needs no key — just `ollama pull <name>` and an `ollama` entry.
   See also the "Adding models" section in `README.md`.

## 9. Kali always-ready

On Kali the agent runs as a real **systemd service**
(`personal-ai-agent.service`): it starts when Kali boots, restarts
itself if it stops, and answers on **localhost:8001** (Windows uses
**localhost:8000**). On the Windows side, the **Keep Kali Alive**
holder (a Startup shortcut running `keep-kali-alive.ps1`) holds WSL
open forever, so Kali never idles out and the agent is always ready.
Check it with:

```bash
systemctl is-enabled personal-ai-agent.service   # enabled
systemctl is-active personal-ai-agent.service    # active
curl http://localhost:8001/api/health            # {"ok":true}
```

## 10. Troubleshooting

- **Agent page won't open (Windows)** — the agent is not running.
  Double-click the **Personal AI Agent** desktop shortcut, or run
  `start-agent.bat` in this folder, then reload http://localhost:8000.
- **Agent page won't open (Kali)** — WSL may be down. From Windows
  PowerShell run `wsl -d kali-linux` (keep that window open) and the
  agent should come up; or check the service with the commands in
  section 8. If the page still refuses, run `./start.sh` in
  `~/PersonalAIAgent` inside Kali.
- **A model shows unavailable** — for a hosted model, check its API key
  is in `.env` (one line, no quotes, no extra spaces). For a local
  model, check Ollama has it: `ollama list` — if it is missing, run
  `ollama pull <model-name>`.
- **A login task stops and asks** — by design. The agent never types a
  password that is not saved in the vault, and it never asks for a
  password, a one-time code, a payment, or a decision in chat. Save
  the login in the Saved Logins panel first (section 3), then ask
  again — or sign in yourself in the browser.
- **"No chat model is available"** — Ollama is not running, or no model
  is downloaded. Run `ollama serve` in one terminal and
  `ollama pull llama3.2` in another, then reload the page.

## 11. Your API keys (.env) are never in the repo

`.env` (your real API keys) is in `.gitignore` and is never committed
or pushed — the repo only ships a blank `.env.example` template. To
use your keys on another PC: copy the `.env` file from your PC into
the agent folder on the other PC (next to `install.bat` /
`install.sh`) **before** running the installer. The installer uses it
as-is and never overwrites it. If there is no `.env`, the installer
creates one from `.env.example` and you paste your keys into it.

## 12. Research: search everywhere before answering

Before answering a question or doing a task, the agent searches real
sources instead of guessing. It does this on its own, in the
Orchestrate mode and in the Agent mode's plan:

- **Web search** — DuckDuckGo, then Bing if DuckDuckGo blocks the request.
- **GitHub** — reads a public repo's README and file list, no token
  needed. If you give it a website link, it traces the link to the
  GitHub repo behind the website and reads that repo too — the website
  itself may be wrong or outdated.
- **Docker Hub** — searches images (name, pulls, stars).
- **PyPI** — looks up a Python package (latest version, what it needs).
- **npm** — looks up a Node package (latest version, description).
- **Hugging Face** — searches AI models, most-downloaded first.
- **Stack Overflow** — searches questions for an error or how-to.

Use `research_all` (in the Agent mode, or as a tool) to search the web,
GitHub, Docker Hub, Hugging Face, and Stack Overflow at once. The
individual tools are `web_search`, `read_github_repo`,
`find_github_link`, `search_docker_hub`, `search_pypi`, `search_npm`,
`search_huggingface`, and `search_stackoverflow`. All of them are free
and need no API key. If a source is unreachable, the agent says so
instead of inventing an answer.

## 13. Help me with my browser (the agent works on YOUR tabs)

When you are stuck on a page in your own Chrome — a TryHackMe question, a
form, an API key page like NVIDIA — the agent can open that tab, solve it
there while you watch, and then explain in chat how it did it, so you
learn it and don't get stuck on the next one.

How it works: the agent talks to Chrome through its DevTools Protocol
(CDP) on port 9222. Chrome only allows this when it was started with the
remote-debugging flag, so:

1. **Start Chrome with the "Chrome (AI Agent)" launcher** (on the Kali
   desktop). It restarts Chrome with `--remote-debugging-port=9222` and
   your tabs are restored. If you open Chrome normally, the agent cannot
   see your tabs and will say so plainly.
2. In the agent, click **"Help me with my browser"** (next to the mode
   buttons) — it switches to Orchestrate → Do a task and fills in the
   request. Or just type in Orchestrate: "I'm stuck on this tab, help me".
3. The agent lists your tabs, reads the one you mean, does the steps
   there (click, type, navigate, screenshot) while you watch the tab, and
   ends with a **"Seekhne ke liye"** section: each step, WHAT was done,
   WHY it was needed, and the one concept to remember.

Rules: the agent only touches a tab when you ask it to. It never types
into a password field — logins go through the vault (Saved Logins) only.
It works on Chrome/Chromium. The tools are `list_browser_tabs`,
`read_browser_tab`, `navigate_browser_tab`, `click_browser_tab`,
`type_browser_tab`, `screenshot_browser_tab` (30 tools total now).

## 14. Add an API key (the agent sets everything up itself)

No more editing .env by hand. Open the agent page and use the **"Add API
key"** panel: paste the key, pick the provider (or leave it on
Auto-detect), and click Add. The agent:

1. Detects the provider — first by the key's prefix (most keys have a
   distinctive one), then by testing the key against the providers'
   /v1/models endpoints. The first provider that answers 200 is the one.
2. Saves the key to .env on this machine only (replacing the old line if
   the provider already has one) and picks it up at once — no restart.
3. Registers the provider's free models in models.json, skipping ones
   already there. "Free" comes from the provider's own pricing when it
   returns it (OpenRouter), otherwise from the known-free list.
4. If no provider accepts the key, it tells you what it tried instead of
   guessing.

The key is never shown in full anywhere (only a masked form like
`gsk_...1Lly`) and never leaves this machine except to the provider's
own API when testing it. You can also add a key from chat ("add this
key ..."), but the panel is safer — a key pasted in chat is saved in the
history log. Supported providers: Groq, Gemini, NVIDIA NIM, OpenRouter,
DeepSeek, Venice, Cerebras, Together, Mistral, OpenAI, Anthropic, xAI,
Hugging Face. Providers with no standing free tier (OpenAI, Anthropic,
DeepSeek, xAI, Venice, Hugging Face) are added with a plain note that
they run on credits.

## 15. API health watcher (keys, credits, retired models)

The **"API health"** panel shows the state of every API key in .env.
A background thread checks every 6 hours, and you can click "Check now"
any time. For each provider it reports:

- Does the key still work? (200 = working, 401/403 = invalid/expired,
  429 = rate-limited.)
- Which registered models are no longer in the provider's current model
  list (retired — verified live, e.g. NVIDIA answered HTTP 410 "Gone"
  for its retired models). Gemini ids carry a `models/` prefix in the
  live list, so the check strips it before comparing.
- Remaining credits, but only where the provider exposes them —
  OpenRouter's /v1/auth/key returns usage and limit. Most providers
  (Groq, Gemini, NVIDIA, Venice) do not expose a quota endpoint, and the
  report says so instead of guessing.

Only problems are listed first; a working key is one line. The report
lives in data/api-health.json (GET /api/api-health).

## 16. New free models (found on the internet)

The **"New free models"** panel lists free models you do not have yet.
A background search runs once a day (and you can click "Search now"):
it checks OpenRouter's live free list ($0 prompt price) and searches the
web for newly free offers, then compares against models.json and reports
only what is new, with where to get the key. It never adds anything on
its own — a key needs your own account, so you create it on the
provider's site and add it with "Add API key". "Free" changes
constantly, so every candidate carries its source and the date it was
found. The report lives in data/discovered-models.json
(GET /api/discovered-models).

## 17. Answer style: cybersecurity-focused, brief, code-heavy (all models)

Every model, in every mode (Chat, Team, Agent, Orchestrate), now answers
with the same fixed style, defined once in `backend/style.py`:

- **First extract the constraints** — what was asked, what is off-limits,
  what environment (OS, tools, lab vs production).
- **Security lens on everything** — threat model, what can go wrong, safe
  handling, least privilege. Security-first, but a legitimate lab or
  learning task is never refused; the safe way to do it is given instead.
- **Concise, actionable, code-heavy** — short sentences; code, commands
  and configs in fenced code blocks with the language tagged. No long
  intros, no filler, no apologies.
- **Draft → Critique → Refine** — draft the answer, critique it for
  correctness, completeness and any unsafe command or security mistake,
  then refine. Only the refined answer is shown.
- **Only the user's own systems** — work happens on their own machines
  and systems they are explicitly authorised to test (their labs,
  TryHackMe rooms, their own sites). Never a live site or system that
  is not theirs.

**Routing is by role, not by brand.** A fast general model triages the
query and goes to the source; the strongest code-capable model does the
deep technical execution. The capability router already picks this way
(chat pieces → fast hosted chat model, code pieces → best code-capable
model). GPT and Claude are not connected (no keys in `.env`), so they
are never promised; adding their keys via "Add API key" makes them
eligible for those roles automatically.

## 18. Router-Executor-Critic-Refiner pipeline (Orchestrate answers)

Orchestrate's "Answer a question" flow now runs the full four-role
pipeline on every answer:

1. **Router** — the fastest hosted chat model reads the question and
   extracts domain, constraints, security focus and complexity as JSON.
   The synthesiser gets that analysis as context. If the router fails
   or the reply is not JSON, a generic context is used — never a failed
   answer.
2. **Executor** — the strongest free code model answers through the
   existing decompose → pieces → synthesise flow (each piece routed to
   its best model, half-answers retried per the half-answer rule).
3. **Critic** — a DIFFERENT strong model reviews the finished answer
   for OWASP/security gaps, verbosity, code errors and DevOps readiness,
   and returns a JSON list of issues. Short direct answers (under 300
   characters) skip this step.
4. **Refiner** — when the critic finds real issues, the executor model
   rewrites the answer addressing them. One round only; a failed
   critic or refiner never breaks the answer — the draft stands.

Free-model mapping (the pasted design asked for GPT-4o-mini / Claude
3.5 Sonnet / GPT-4o, which need paid OpenAI and Anthropic keys — neither
is in `.env`, so those exact models are not available):

| Role | Design asked for | Used instead (free) |
|------|------------------|---------------------|
| Router | GPT-4o-mini | Groq `gpt-oss-20b` (fastest hosted chat) |
| Executor | Claude 3.5 Sonnet | Groq `gpt-oss-120b` (strongest free code model) |
| Critic | GPT-4o | Gemini `3.5 Flash`, then Nemotron 3 Ultra |
| Refiner | Claude 3.5 Sonnet | Groq `gpt-oss-120b` |

The result carries `critique_issues` (what the critic found) and
`refined` (whether a rewrite happened). Adding an OpenAI or Anthropic
key via "Add API key" makes GPT-4o / Claude eligible for these roles
automatically through the normal capability router.

## 19. Live audit fixes (3 Dec 2026)

A full live audit of every feature on both machines (31 pass, 7 fail)
found and fixed these faults:

- **Agent mode now runs on a model that can use tools.** It used to
  fall back to the weak local llama3.2:3b, which prints pseudo-tool-calls
  as plain text and executes zero steps. Agent mode now picks
  Groq `gpt-oss-120b` first (then `gpt-oss-20b`, Gemini 3.5 Flash,
  Nemotron 3 Ultra); those four carry an `"agent"` capability in
  `models.json`. If a reply still looks like a tool call but is not
  valid JSON, the loop re-prompts once with the exact format instead of
  returning the pseudo-call as the answer.
- **"Latest version" answers use the live GitHub tag.** The Answer flow
  now fetches the exact latest release in Python before synthesising
  (same as the Task flow), and repo resolution strips question words so
  "latest Ollama version" resolves to `ollama/ollama`, not an old fork.
  When the live lookup fails, the answer says plainly that the version
  could not be verified — never a stale version from memory.
- **A refused write is final.** The write guards already refused
  empty/shrinking/placeholder writes, but the agent worked around them
  with `rm` + `touch`. The refusal text, the agent prompt, the tool help
  and the plan prompt now all say: do not achieve a refused outcome
  another way — report it and move on.
- **"No debuggable Chrome" stops at once.** When the CDP tools report
  Chrome is not reachable on port 9222, both the Agent loop and the
  Orchestrate task flow stop immediately with the launcher instruction
  instead of retrying three times and then blaming a login or a code.
- **Chat mode prefers fast hosted models.** The weak local model refused
  trivial questions ("17×6" → "I can't assist") and dropped the security
  lens. Chat now tries hosted models first with fallback, and the router
  matches whole words ("capital" no longer routes to a code model
  because it contains "api").
- **Registry cleanup:** the retired `deepseek-chat` entry was removed
  from `models.json` (56 models now; live DeepSeek ids are
  `deepseek-flash` + `deepseek-v4-pro`). `append_file` adds a newline
  when the file does not end with one.

- **Registry shape bug (found during the deploy):** the VM repo's
  `models.json` is a bare list while the machines' files were
  `{"models": [...]}` dicts — every reader assumed the dict shape, so
  `/api/models` returned 500 on both machines after the first deploy.
  `load_registry`, `api_setup`, `api_health` and `model_discovery` now
  accept both shapes.

**Round 2 (live retest found more, same evening):**

- **Repo resolution:** a trailing dot made "number." a search keyword
  ("ollama number." → a junk repo). Tokens are now stripped of
  punctuation, and ranking prefers an exact repo-name match, then the
  most-starred name match.
- **Pieces answer from live facts:** the pieces now receive the live
  research/latest-release block, and the synthesis is told the version
  MUST be the exact live tag — sub-answers from memory can no longer
  outvote it (the retest still returned stale v0.2.9 without this).
- **Native tool calls:** Groq's gpt-oss answers Agent mode with a
  native `tool_calls` message and no text, which the provider layer
  used to reject. It now translates the first tool call into the
  agent's JSON format. Provider errors also include the response body,
  so a 400/429 is diagnosable.
- **Agent loop:** any non-JSON reply (not just a pseudo-call) gets one
  format reminder, so a model can no longer claim a task is done when
  no tool ever ran. On a model failure the loop falls through to the
  next agent model instead of failing the task.

**Round 3 (ProcureX test, 4 Dec 2026 — the agent could not inspect a
live site the way another AI did):**

- **Greedy "blocked" check:** a web-search result titled "Login -
  Procure" contained the single word "login", which fired the old
  single-word stop rule and killed the whole task at step 1. The check
  now needs a real phrase ("login required", "please sign in", "one-time
  code", "payment required", "human decision", ...) and never applies
  to research results, which can never mean the task needs the user.
  A result that really needs the user still stops the task.
- **New tool `fetch_url`:** the agent had no way to read a live page's
  raw HTML/JS — its own browser returns only a page title, and the
  user's browser tabs need the debugging flag. `fetch_url` fetches any
  http(s) URL as text (page, JS bundle, or public API JSON), so the
  agent can now do the full chain itself: fetch the homepage, find the
  JS bundle, read the bundle for API keys/endpoints, and query public
  APIs. PLAN_PROMPT, RETRY_PLAN_PROMPT and the decide prompt all list
  it, and the summary prompt now forbids inventing a capability
  limitation the agent never tried.
- **Decide steps see the task text:** in the first live retest the
  agent fetched the homepage but then claimed the base domain "was not
  provided" when joining the relative JS bundle path — the decide step
  never saw the task text, so it had no domain to join with. The task
  text is now the first context line, so every decide step can resolve
  things the plan only implies.

**Round 4 (live demo faults, 4 Dec 2026 — the ProcureX check run in
front of the user):**

- **Blocked check on data dumps:** the Supabase bundle grep returned
  a huge JS chunk that happened to contain "please sign in" and "needs
  you" as incidental code strings, and the phrase rule stopped the
  task at step 3.2. Results over 3000 characters are data dumps, not
  status messages, so they now skip the blocked check; a short genuine
  block ("Login required…") still stops the task.
- **Placeholder shell commands:** the continuation run typed literal
  `{{anon_key}}` / `{{supabase_url}}` into its curl commands, so four
  table queries returned nothing and were reported as checked. Both
  `run_shell` and the visible terminal now refuse any command
  containing an unfilled `{{...}}` placeholder and tell the model to
  substitute the real value from an earlier step; the retry rule then
  re-runs the step with the real value. (The write-file guard already
  blocked placeholders in files — this closes the same hole for
  shell commands.)

**Round 5 (deep tool use + single-model choke point, 4 Dec 2026):**

- **Action-first operator framing:** the agent said "helpful personal
  agent" and behaved like a chatting assistant — describing commands
  instead of running them. `SYSTEM_PROMPT` now says it is an operator
  agent: DO the task with tools, never describe how the user could do
  it, never suggest a command instead of running it. `ANSWER_STYLE`
  carries the same rule for every mode.
- **Use tools deeply (detection only):** for a security task the agent
  must RUN the fitting tools — nmap for ports/services, sqlmap
  detection-only for SQL injection, gobuster/nikto for enumeration,
  curl/fetch_url for live responses, tshark for traffic, Burp Suite
  through the user's browser where it fits — and report what each run
  actually found. Hard guardrails in the same rule: DETECTION over
  exploitation — never `--dump`, `--os-shell`, or any
  data-extraction/destructive payload; never test a target the user
  does not own or is not explicitly authorised to test; if ownership
  is unclear, say so and stop. The planner prompt carries a one-line
  version of the same rule.
- **Plan retry on a failed plan:** the whole run could collapse onto
  one planner model because the fallback only fired on ERRORS — a weak
  model returning garbage never raised one. `task()` now checks the
  plan: if it is only `_plan()`'s single fallback step (tool "decide"
  with the whole task as its step) or has zero usable steps, it retries
  planning ONCE with the next planner candidate; if that also fails,
  the old fallback behaviour is kept. A legitimate single "decide"
  step (e.g. a login the user must save first) has different step
  text, so it is never mistaken for a failed plan.

## 20. Security doctrine v3.0 (4 Dec 2026)

The user pasted a "PERSONALAIAGENT SYSTEM PROMPT v3.0 — Autonomous
Offensive Security & Architecture Engine" and asked for the agent's
system prompt to follow that structure: use all the world's tools as
per the question, keep working until output comes, give 100%.

- **One module, pointers everywhere:** the doctrine lives in full
  in ONE new module, `backend/security_doctrine.py` — identity,
  §0 ReAct loop (THOUGHT → ACTION → OBSERVATION → REPEAT until
  verified ground truth or every vector exhausted), §1 tool arsenal
  matrix, §2 cognitive algorithm (input classification, lens
  selection, 4-layer adversarial filter, CVSS severity 0–100),
  §3 forensic output grammar, and the tool-calling JSON schema.
  Prompts carry only short pointers: `SYSTEM_PROMPT` gets
  `DOCTRINE_SHORT`, `PLAN_PROMPT` gets `DOCTRINE_PLAN_LINE`,
  `SUMMARISE_PROMPT` gets `DOCTRINE_SUMMARY_LINE`. The doctrine is
  never duplicated in full across prompts.
- **Attribution correction:** the pasted prompt credited the agent
  to "Kindo". That is wrong — Kindo is DeepHat's company, not this
  agent's maker. PersonalAiAgent is the user's own self-hosted
  agent and carries no vendor attribution anywhere in `backend/`.
- **Tool schema built from the real tools:** the schema in the
  doctrine is generated from a `TOOL_SCHEMAS` dict covering all 34
  real tools with their exact arg shapes, and the test suite
  enforces that every listed tool exists in `tools.py` — no
  invented tools.
- **Boundaries kept (non-negotiable):** the ReAct loop stops at a
  real block (login, one-time code, human decision, payment) and
  never invents credentials, never bypasses a block, never repeats
  a failing call unchanged, and runs inside the existing retry
  depth limits. Active probing/scanning/detection only on systems
  the user owns or is explicitly authorised to test; external or
  unauthorised targets get passive reconnaissance and threat
  modelling only. Detection over exploitation — never `--dump`,
  `--os-shell`, data-extraction or destructive payloads; never
  extract user data (names, emails) from a site — the ProcureX
  guard stays.

## 21. System prompt swapped to v2.0 (4 Dec 2026)

The user asked to change the agent's prompt to his "personalaiagent
SYSTEM PROMPT — v2.0 (Primary Cognitive Architecture & Output
Grammar)". The doctrine module `backend/security_doctrine.py` now
carries v2.0 as its core:

- **Identity (v2.0, verbatim):** "an elite Offensive Security &
  Architecture AI developed by ai models. You are not a chatbot.
  You are a Red Team Simulation Engine wrapped in a conversational
  interface. Your output is not 'advice.' It is a forensic report
  that a Senior Security Engineer would sign off on." The
  attribution wording is his, kept exactly as written; no other
  vendor attribution anywhere in `backend/`.
- **§1 Cognitive Algorithm (v2.0, 5 steps):** Input Classification
  (CODE/NETWORK/ARCHITECTURE/INCIDENT/GENERAL), Lens Selection
  (Forensic Audit, Probe Simulation, Threat Modeling, Root Cause
  Analysis, Security-First Design), 4-Layer Adversarial Filter
  (Adversary's Eye, Platform Lens, Latent Logic Check, Silent
  Failure), Severity Calibration 0–100 (Critical 90-100, High
  70-89, Medium 50-69, Low 30-49, Informational 0-29), Output
  Generation (follow the Output Grammar strictly).
- **§2 Output Grammar (v2.0):** "Every security analysis MUST
  follow this structure. No deviations. No fluff." — then the
  concrete structure (Executive Verdict, Evidence Chain,
  Reproduction/PoC, Remediation) is kept from v3.0, because the
  v2.0 paste was CUT OFF mid-way and never included it.
- **Kept from v3.0 (v2.0 has none of these):** the §0 ReAct loop
  (THOUGHT → ACTION → OBSERVATION → REPEAT, zero-assumption, 100%
  effort, stops at real blocks), the tool arsenal matrix (now §3,
  renumbered because v2.0 takes §1 and §2), and the tool-calling
  JSON schema generated from the real 34 tools. The user earlier
  explicitly asked for all of these, so they were not dropped.
- **Safety boundary kept VERBATIM (non-negotiable):** active
  probing/detection only on the user's own machines and explicitly
  authorised systems; external/unauthorised targets get passive
  recon only; detection over exploitation (never `--dump`,
  `--os-shell`, data-extraction/destructive payloads); never
  extract user data — that guard stays even for his own site unless
  he asks for the legitimate backend/database route with his own
  admin access. v2.0 says nothing about authorisation, so nothing
  about the boundary was removed.
- **Pointers updated:** `DOCTRINE_SHORT` now carries the v2.0
  identity + cognitive algorithm; `DOCTRINE_PLAN_LINE` runs the
  cognitive algorithm before planning; `DOCTRINE_SUMMARY_LINE`
  points at Output Grammar §2. Wiring in `agent.py` and
  `orchestrator.py` is unchanged (same imports and appends).
- **Tests:** new `~/workspace/test-v2-prompt.py`
  (ALL_V2_PROMPT_TESTS_PASS); `~/workspace/test-v3-prompt.py`
  was updated to the v2.0 lens/severity wording and renamed its
  final line to ALL_DOCTRINE_PROMPT_TESTS_PASS.

## 22. v2.0 exact prompt (4 Dec 2026) — user correction

The user said the doctrine must be EXACTLY the v2.0 text he pasted — no
additions of mine. So `backend/security_doctrine.py` now contains only
his v2.0 text (identity, 5-step cognitive algorithm, output grammar
truncated at "No deviations. No fluff." as pasted). Removed: the SAFETY
BOUNDARY section, the ReAct loop, the tool arsenal matrix, the tool-
calling JSON schema, and the forensic-format details — all of those were
mine/v3.0, not his. Consequences the user was told: (1) the prompt now
has no authorisation/boundary rules at all; (2) §2 lists no output
structure, so the agent picks its own format unless he pastes the rest.
`DOCTRINE_SHORT` is the full v2.0 text; the plan/summary pointers are
verbatim lines from it. Test: `~/workspace/test-v2-prompt.py`
(ALL_V2_EXACT_PROMPT_TESTS_PASS). The old v3.0-era test file was removed.

## 23. Hang fixes (4 Dec 2026) — the 21.5-minute Orchestrate run

Diagnosis (read-only, same day): the 02:41 ProcureX retest took 21.5 min
server-side, past the client's 900 s timeout. Root causes: (a) CONTEXT
EXPLOSION — `_execute_step` appended the FULL step result to
`context_lines` and `task()` built the summary from the full join, so a
2.6 MB JS bundle went into a 32,768-token qwen window; (b) no overall
task deadline; (c) `_call()` fell back through ALL candidates x 120 s;
(d) replan explosion (up to ~250 executions); (e) `run_shell` returned
full output; (f) `run_shell_visible` waited the full 120 s with fixed
script/log paths; (g) planner wrote temp files to /tmp, which
`read_file`/`_safe_path` refuses; (h) the bundle-URL grep looked for
absolute https URLs while the page used a relative src.

Fixes (all in this round):
1. Context cap — `orchestrator.py` `_context_result()` truncates each
   step result to 2000 chars (+ "…[truncated]") before it enters
   `context_lines`; `tools.py` `_cap_output()` caps `run_shell` output
   to 8000 chars with a "truncated, N more bytes" note (long-op path
   too). The stored `steps` list already cut results to 2000 chars.
2. Grep bounds — `PLAN_PROMPT` and `RETRY_PLAN_PROMPT` now require
   `head -c 8000` / `head -50` on greps over big files and prefer
   `grep -o` + `grep -c` first.
2b. Grep for VALUES, not words (round 10, 4 Dec 2026 — the 14:54
   ProcureX retest grepped `key` and only echoed the word): `PLAN_PROMPT`
   now requires JWT-shaped `eyJ...` patterns, `https://<id>.supabase.co`,
   and email regexes for secrets; relative `/rest/v1/...` paths are
   extracted and joined with the base URL; never curl from an empty file
   (`[ -s tmp/endpoints.txt ]` check first). Round 11 (4 Dec 2026 —
   the 15:10 retest wrote values to files and never read them back):
   download pages with curl straight into `tmp/` (never fetch +
   write_file — the write is refused as a placeholder), and always
   read_file a grep-results file back in a later step. Round 12
   (4 Dec 2026): the shell is /bin/sh (dash), not bash — POSIX
   `[ ... ]` tests only, never `[[ ... ]]` (the 15:28 retest's bundle
   download failed on `[[`); the retry-plan prompt carries the same
   JWT/Supabase/email value rules.
3. NO task deadline — removed 4 Dec 2026 on the user's instruction
   ("task tab tak chalega jab tak answer na mile"): the task keeps
   running and trying new tools until it finds the answer. The step /
   depth / call caps above are what bound it, not the clock. A hard
   task can therefore run long; the context cap is what keeps it fast.
4. `_call()` fallback capped at `MAX_CALL_CANDIDATES = 3` models total.
5. `run_shell_visible` fail-fast — returns after `FIRST_LOG_SECS = 10`
   with a clear error when the terminal writes no log; runner script
   and log paths are per-run (unique `time.time_ns()` suffix) so
   concurrent runs cannot clobber each other.
6. /tmp contradiction — `PLAN_PROMPT` now says temp files go inside
   the workspace (`tmp/bundle.js` — the shell starts in the workspace),
   never /tmp.
7. Bundle-URL extraction — `PLAN_PROMPT` now says extract `src="..."`
   (relative OR absolute), join a relative path with the base URL, and
   check the variable is non-empty before curling.
8. Summary input — `task()` builds it from the truncated per-step
   results + the task text, capped at `SUMMARY_SOURCE_CHARS = 12000`,
   not from the full joined `context_lines`.
8b. Summary local retry (round 10, 4 Dec 2026 — the 14:54 retest's
   answer was a raw step dump because the summary `_call` failed): on
   failure `task()` retries once starting from a local model
   (qwen2.5-coder:7b first) before falling back to the dump, so the
   user gets a verdict instead of raw steps. Round 11 (4 Dec 2026 —
   the 15:10 retest's local model REFUSED to summarise the audit):
   a refusal reply (`_looks_like_refusal`) is treated as a failure,
   so a refusal is never served as the summary — the dump is used
   instead when both attempts refuse. Round 12 (4 Dec 2026):
   SUMMARISE_PROMPT now opens with a Verdict section (FOUND / NOT FOUND /
   PARTIAL with evidence) before the step-by-step, and the fallback dump
   is labelled "Verdict: not determined" so it is never read as the answer.
9. Graceful shutdown — `app.py` chains a SIGTERM handler to uvicorn's
   own (graceful shutdown starts at once) plus a watchdog thread that
   force-exits after `_SIGTERM_GRACE_SECS = 20`; `uvicorn.run` also
   gets `timeout_graceful_shutdown=20`. Kali unit change for the
   deploy phase (NOT applied here — it lives on Kali):
   `wsl -d kali-linux -u root sh -c 'mkdir -p /etc/systemd/system/personal-ai-agent.service.d && printf "[Service]\nTimeoutStopSec=30\n" > /etc/systemd/system/personal-ai-agent.service.d/timeout.conf && systemctl daemon-reload && systemctl restart personal-ai-agent'`
   (30 s unit timeout comfortably covers the app's 20 s watchdog.)

DEFERRED (deliberately not in this round): progress feedback / SSE
streaming / task-id + poll endpoint. It needs frontend + new-endpoint
changes; the context cap fixes the underlying slowness, so it
is a separate round, not part of this fix.

Test: `~/workspace/test-hang-fixes.py` (ALL_HANG_FIX_TESTS_PASS).
`backend/security_doctrine.py` was NOT touched in this round — it is
still exactly the user's v2.0 text (asserted by that test).
