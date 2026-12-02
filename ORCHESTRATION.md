# Multi-model orchestration

Gopal asked for this directly: when he asks a QUESTION, break it into
pieces, ask the RIGHT model for each piece, and give ONE systematic answer.
When he gives a TASK, plan it with the models and execute it with their
help. That is what `backend/orchestrator.py` does. It is a new capability
on top of the existing modes — Chat, Team and Agent are untouched.

## The two flows

### 1. Answer a question — `orchestrator.answer()` / `POST /api/orchestrate`

```
question
  -> decompose (fast hosted model, e.g. Groq) into 2-6 sub-questions
  -> route each piece to the best-suited model
  -> run the pieces one by one (sequential)
  -> synthesise ONE organised answer with clear headings
```

Routing rules (see `_needed_capability` and `_pick`):

| Piece looks like | Goes to (first choice) | Falls back to |
|---|---|---|
| code (python, bug, sql, …) | Groq `gpt-oss-20b` (hosted, code) | `qwen2.5-coder:7b` (local) |
| vision (image, photo, …) | `llava:7b` (local vision) | Gemini 2.5 Flash (hosted) |
| general chat | Groq `gpt-oss-20b` (hosted, fast) | `llama3.2:3b` (local) |

Notes:

- Capability words are matched on **whole words**, not substrings. The old
  router sends "photosynthesis" to the vision model because it contains
  "photo"; the orchestrator does not make that mistake.
- Every piece is answered with a "plain text only, do not call tools"
  instruction. That matters for Groq (below).
- If a model fails on a piece, the next-best model for that piece is tried
  automatically. A failed piece never kills the whole answer; it is marked
  in the result instead.
- The synthesised answer is returned as `answer`, with `parts` listing every
  sub-question, the model that answered it, and its result. The frontend
  shows the parts in the same expandable panel Team mode uses.

### 2. Do a task — `orchestrator.task()` / `POST /api/orchestrate`

```
task
  -> plan with the strongest available model (up to 12 steps, JSON)
  -> execute each step with the existing tools (run_shell, files, browser)
  -> "decide" steps: ask the best-suited model to choose the exact tool call
  -> systematic summary of what was done, per step
```

Differences from the old single-model Agent mode (`backend/agent.py`):

- Agent mode uses ONE model (in practice the weak local `llama3.2:3b`) for
  planning, deciding AND acting, so it guesses badly on hard tasks. The
  orchestrator plans with the strongest model and only consults a model per
  step when a decision is actually needed.
- Steps that need a login, a one-time code, a human decision or a payment
  stop the run with a clear "what is needed" message instead of guessing.
- A step that fails the same way twice is noted and skipped, not retried
  forever. The result uses the same `steps` shape as Agent mode, so the
  frontend renders it the same way.

## The Groq blocker, and how the orchestrator avoids it

Groq's `gpt-oss-20b` is a reasoning model that natively emits tool calls.
The old Agent mode failed against it with
`HTTP 400 "Tool choice is none, but model called a tool"`, because the
agent loop's JSON tool format makes the model answer with a tool call
instead of text.

The orchestrator never triggers that path:

1. It sends **plain chat completions only** — `providers.chat` never sends a
   `tools` field (this was already true; the orchestrator relies on it).
2. Every orchestrator prompt carries a "plain text only, do not call tools"
   instruction, which steers the reasoning model away from tool calls.
3. `providers.py` now treats a reply with a tool call and no text as
   `ModelUnavailable` instead of returning `None` (which used to crash the
   caller). The orchestrator's fallback chain then tries the next-best
   model for that piece.
4. If Groq is down or its key is missing, the orchestrator silently uses
   the local models instead. Nothing here reads or stores API keys; keys
   stay in `.env` exactly as before.

## What this also fixed (found while testing)

`backend/tools.py` had a real bug: `read_file`, `write_file` and `list_dir`
took a parameter named `relative`, but `TOOL_HELP` (the contract the model
sees) and the agent loop both pass `{"path": ...}`. Every file-tool call
from a model therefore failed with "Bad arguments". The parameters are now
named `path`, matching the documented contract. This fixes the old Agent
mode too — it would have failed the same way on any file step. No other
code called these functions with `relative=`, so nothing else changed.

## The half-answer rule: break it down again, for free, until it is complete

Gopal's rule (2 Dec 2026): suppose a question or task is given, and the
agent hands some piece of it to a model that gives a HALF answer — or
cannot answer it at all. That means the cheap model could not do the hard
work, and we need its upgraded form. But the work still has to be done
FOR FREE. So that particular piece is broken down AGAIN and given to
EVERYONE (all models), and this repeats until the free models produce the
complete, god-level result.

### The quality gate — `_is_complete(piece, answer)`

Every piece answer and every task-step result passes through the gate
before it is accepted. An answer is judged INCOMPLETE when any of these
hold (a clear heuristic, deliberately conservative — it only rejects on
a strong signal):

- empty, or just an echo of the question;
- a refusal ("I cannot", "I can't", "unable to help", "as an AI", …);
- an error marker the tools/orchestrator itself wrote ("Bad arguments",
  "Unknown tool", "Timed out", "Blocked:", "All models failed", …);
- "cannot be done" / "not possible" with no explanation (under 40 words);
- a long question (>10 words) answered in a few words (<10) — a half
  answer — or an open-ended "explain / how / why" question answered in a
  few words;
- a long answer (>20 words) that shares NO content word at all with a
  piece that has several content words — off-topic. (A piece with a
  single topic word, e.g. "photosynthesis", is never rejected this way,
  so an answer in its own words still counts.)

A one-word correct answer ("4" to "What is 2+2?") passes. A tool result
like "No such file" passes too — it is a real, informative result, not a
failure. A step the safety blocklist refused ("Blocked:") is never
retried at all.

### Recursive breakdown — `_answer_piece()` and `_execute_step()`

When the gate rejects a piece, the orchestrator does NOT accept it and
does NOT stop. It breaks the piece into 2–4 SMALLER, SIMPLER pieces
(`_decompose_retry` / `_replan_step`), gives each smaller piece to the
models (strongest FREE model first — Groq `gpt-oss-20b` or a bigger local
model — with the full fallback chain behind it), and combines the
sub-answers into a complete answer for the original piece. The same rule
applies to task steps: a failed step is re-planned into smaller steps
and retried with the models' help.

### Depth limit — `MAX_RETRY_DEPTH = 2` (3 levels total)

Depth 0 is the original piece/step; each retry adds one level. After 3
levels the recursion stops. If a piece is still incomplete, the final
answer says so plainly — which models tried, what is missing — instead
of inventing an answer. The parts list carries `complete`, `tried` and
`depth` per piece so the UI can show what was retried.

### Only free models, always

The registry holds free tiers only (Groq free, Gemini free, Venice
unfunded, local Ollama). The remedy for a weak model is a smaller piece
and/or a stronger FREE model — never a purchase, never a suggestion to
buy credits. Nothing here routes to a paid model.

### What was tested

Mocked end-to-end test (`/tmp/test_orchestrator_retry.py`, throwaway
venv, no Ollama/keys): 20/20 passed — (a) a refusal to a piece triggers
a re-breakdown and a second round of sub-answers ending complete; (b) a
piece that fails at every level stops at the depth limit and the final
answer reports the models tried and what is missing; (c) a complete
answer is accepted with no extra rounds (one call); (d) a failed task
step is broken into smaller steps and retried, while a safety-blocked
step is NOT retried. The earlier suites still pass unchanged
(`/tmp/test_orchestrator.py` and `/tmp/test_secure_visible.py`, 41/41).

NOT live-tested (needs his PC/Kali, where Ollama and the keys live):
real Groq/Gemini calls through the retry path, real local-model speed
with multi-level retries, and the retry behaviour in a real browser.

To try it on the PC: copy this repo over
`C:\Users\gopal\Documents\PersonalAIAgent` (same sync as before),
restart the agent (`start-agent.bat`), open http://localhost:8000, pick
Orchestrate, and ask a hard two-part question — for example "Explain
quantum computing in full detail and write a Python program that
simulates a qubit" — then check the parts panel shows any piece that
was retried and one complete organised answer.

## How to use it

Frontend: a fourth mode button, **Orchestrate**, next to Chat / Team /
Agent. Pick **"Answer a question"** or **"Do a task"** in the dropdown that
appears, type, and send. (If you leave the dropdown on "Answer", a message
starting with "run / open / create / …" is treated as a task.)

API:

- `POST /api/orchestrate` with `{"message": "..."}` to answer a question,
  or `{"task": "..."}` to do a task. `"kind": "answer" | "task"` overrides.
- `POST /api/chat` with `"mode": "orchestrate"` and optional
  `"orchestrate_kind": "answer" | "task"`.

## What was tested, and what still needs live testing

Tested on this VM with mocked providers (no Ollama, no API keys here):

- `python3 -m py_compile` passes on all changed files.
- Mocked end-to-end test (`/tmp/test_orchestrator.py`, throwaway venv):
  answer flow (decompose -> route -> synthesise, Groq 400 absorbed by
  fallback), task flow (plan -> list/write/decide steps -> summary file
  actually written), and all three HTTP endpoints (`/api/orchestrate`
  answer + task, `/api/chat` mode=orchestrate with explicit and auto kind).
  All assertions passed.

NOT live-tested (needs his PC, where Ollama and the keys live):

- Real Groq calls through the orchestrator (does the plain-text instruction
  reliably stop the 400? the fallback covers a failure, but the happy path
  with real gpt-oss-20b is unproven).
- Real Gemini calls (the key currently 404s on both endpoints; unrelated to
  this change, still open).
- Local-model speed: with Ollama, pieces run sequentially, so a 6-piece
  answer on llama3.2:3b takes a while. Groq-first routing keeps it fast
  when the Groq key works.
- The Orchestrate button in a real browser (the HTML/JS change is small and
  mirrors the existing mode buttons, but click it once on the PC to confirm).
- The `tools.py` parameter rename against the real Agent mode on the PC
  (it should now succeed on file steps that used to fail with
  "Bad arguments").

To try it on the PC: copy this repo over `C:\Users\gopal\Documents\PersonalAIAgent`
(the same sync used before), restart the agent (`start-agent.bat`), open
http://localhost:8000, pick Orchestrate, and ask a question with two
different parts — for example "Explain photosynthesis and write a Python
function that simulates it" — then check the parts panel shows two
different models and one organised answer.
