"""Multi-model orchestration: let ALL registered models work together.

The user asked for this directly: when he asks a QUESTION, break it into
pieces, ask the RIGHT model for each piece, and give ONE systematic answer.
When he gives a TASK, plan it with the models and execute it with their help.

Two flows live here:

1. answer(question)  - the "question" flow.
   Decompose -> route each sub-question to the best-suited model ->
   run them -> synthesize ONE organised answer with clear headings.
   This is what the old Team mode only approximated: Team splits a task and
   merges parts, but every part is answered by whichever model the router
   happened to pick, and the merge is a plain concatenation. The orchestrator
   routes each piece deliberately (code -> coder model, general -> fast
   hosted model, vision -> vision model) and synthesises a structured answer.

2. task(task)  - the "do it" flow.
   Plan with the strongest available model -> execute the plan step by step
   with the existing tools (run_shell, files, browser) -> decide each step
   with the best-suited model where a decision is needed -> return a
   systematic summary of what was done.
   The old single-model Agent mode uses one weak local model (llama3.2:3b)
   for everything - planning, deciding AND acting - which is why it guesses
   badly on hard tasks. The orchestrator plans with the strongest model and
   only consults a model per step when a decision is actually needed.

Groq note: the hosted Groq model (gpt-oss-20b) is a reasoning model that
natively emits tool calls. The old Agent mode failed against it with
HTTP 400 "Tool choice is none, but model called a tool". The orchestrator
never sends a tools field - it uses providers.chat, which sends plain chat
completions only - and every sub-answer carries a "plain text only, do not
call tools" instruction. If a hosted model still refuses (400/404/etc.),
the call falls back to the next-best model for that piece instead of
failing the whole run. No API keys are read or stored here; keys stay in
.env exactly as before.

Gopal's half-answer rule (2 Dec 2026): if a model gives a HALF answer to
a piece - or cannot answer it at all - that means the cheap model could
not do the hard work. The answer is NOT accepted and the run does NOT
stop. Instead the piece is broken down AGAIN into smaller pieces and
given to ALL the models, and this repeats until a complete, god-level
result comes out - always FOR FREE. The remedy for a weak model is a
smaller piece and/or a stronger FREE model (Groq gpt-oss-20b, a bigger
local model), never a purchase and never giving up. _is_complete() is the
quality gate; _answer_piece() and _execute_step() do the recursive
breakdown, at most MAX_RETRY_DEPTH extra levels (3 levels total). If a
piece is still incomplete after that, the final answer says so plainly -
which models tried, what is missing - instead of inventing an answer.
Only free models are ever used: the registry holds free tiers only
(Groq free, Gemini free, Venice unfunded, local Ollama).

Router-Executor-Critic-Refiner (3 Dec 2026): a pasted design asked for
Router (GPT-4o-mini) -> Executor (Claude 3.5 Sonnet) -> Critic (GPT-4o)
-> Refiner (Claude 3.5 Sonnet). Those exact models are NOT available:
GPT-4o / GPT-4o-mini need a paid OpenAI key and Claude 3.5 Sonnet needs
a paid Anthropic key, and neither key is in .env (free-only rule). The
architecture IS implemented, with the free equivalents we already have,
by ROLE not by brand: Router = fastest hosted chat model (Groq
gpt-oss-20b) extracting domain/constraints/security focus/complexity as
JSON; Executor = strongest free code model (Groq gpt-oss-120b) via the
existing decompose -> pieces -> synthesise flow; Critic = a DIFFERENT
strong model (Gemini 3.5 Flash first, then Nemotron 3 Ultra) reviewing
the final answer for security gaps, verbosity and code errors as a JSON
list of issues; Refiner = the executor model rewriting the answer
addressing the issues. The critic runs once, only on answers long
enough to be worth checking; any critic/refiner failure never breaks
the answer - the draft stands. Adding an OpenAI or Anthropic key via
"Add API key" makes GPT-4o / Claude eligible for these roles
automatically through the normal capability router.
"""

import json
import platform
import re
import time

import memory as agent_memory
from providers import ModelUnavailable, chat
from registry import available_models
from security_doctrine import DOCTRINE_PLAN_LINE, DOCTRINE_SUMMARY_LINE
from style import ANSWER_STYLE, STYLE_SHORT
from router import CODE_WORDS, VISION_WORDS
from team import _heuristic_split
from tools import TOOLS

# The OS this agent runs on, so the model generates commands in the right
# syntax. Without it the model guesses Linux-style flags on Windows
# (e.g. "ping -c 4" which Windows rejects - Windows ping uses -n).
def _os_note() -> str:
    system = platform.system()
    if system == "Windows":
        return ("You are running on Windows. Use Windows commands "
                "(cmd / PowerShell syntax): ping uses -n for count "
                "(e.g. ping -n 4 google.com), never -c; list files with "
                "dir; paths use backslashes.")
    if system == "Darwin":
        return ("You are running on macOS. Use macOS / bash commands.")
    return ("You are running on Linux (Kali). Use bash commands: "
            "ping uses -c for count (e.g. ping -c 4 google.com); "
            "list files with ls; paths use forward slashes. "
            "To install a missing tool, use sudo (it needs no password "
            "here), e.g. sudo apt-get install -y <tool>; plain apt "
            "without sudo will fail with a permission error.")

# Research first: before answering or doing a task that mentions a website,
# project, repo, package, image, model, or error, search real sources
# (web, GitHub, Docker Hub, PyPI, npm, Hugging Face, Stack Overflow)
# instead of guessing. A website link is traced to its GitHub repo and
# that repo is read too - the website may be wrong or outdated.
RESEARCH_NOTE = (
    "Research first: if the task or question mentions a website, project, "
    "repo, package, Docker image, AI model, or an error, search real "
    "sources before answering or acting - do not guess when a real source "
    "exists. Use research_all for a broad search, or the specific tool: "
    "web_search for the web, read_github_repo for a public repo, "
    "find_github_link to trace a website link to its GitHub repo (and "
    "then read that repo - the website may be wrong or outdated; if the "
    "site links only to a GitHub profile, use list_github_repos on that "
    "username and pick the repo matching the site), search_github_repos "
    "to search GitHub when a site has no GitHub link at all, "
    "search_docker_hub for Docker images, search_pypi for a Python "
    "package, search_npm for a Node package, search_huggingface for an "
    "AI model, search_stackoverflow for an error or how-to question, "
    "latest_github_release for the exact latest release tag of a public "
    "GitHub repo (use it whenever the task asks for the latest version "
    "of a tool or project — never guess a version from web search "
    "snippets). "
    "Pass what you found into the answer or the plan. Your own workspace "
    "folder is NEVER the project repo: if you cannot find the repo, say "
    "so plainly and list what you tried, instead of reading your own "
    "workspace files as if they were the project."
)

# How many pieces a question is split into (2-6), and how many plan steps
# a task is broken into at most.
MAX_PIECES = 6
MAX_PLAN_STEPS = 12
MAX_DECIDE_TRIES = 2

# Hang fixes (4 Dec 2026): a 2.6 MB JS bundle went into a 32,768-token
# summary prompt and an Orchestrate task ran 21.5 minutes. These bounds
# stop that happening again.
MAX_CALL_CANDIDATES = 3  # at most 3 models tried per logical _call()
CONTEXT_RESULT_CHARS = 2000  # per-step result kept in context_lines
SUMMARY_SOURCE_CHARS = 12000  # cap on the joined summary input

# How many extra breakdown levels a half-answered piece (or a failed task
# step) may be split into again. Depth 0 is the original piece/step, so the
# total is 3 levels. This bounds the recursion: a piece that is still
# incomplete after 3 levels is reported as incomplete, not retried forever.
MAX_RETRY_DEPTH = 2

# Steers reasoning/hosted models away from native tool calls. Groq's
# gpt-oss models will otherwise try to emit a tool call and get a 400.
PLAIN_TEXT_ONLY = (
    "Answer directly and completely. Reply in plain text only. "
    "Do not call any tools and do not output JSON."
)

DECOMPOSE_PROMPT = """Split the question below into 2 to 6 smaller sub-questions
that together cover the whole question. Each sub-question must be
self-contained (someone answering only that sub-question should not need
the others). First extract the constraints from the question (what is
asked, what is off-limits, what environment) and keep every sub-question
tied to them. View each piece through a security lens: threat model, what
can go wrong, safe handling. Reply with ONLY a JSON array of strings, nothing else.
Example: ["What is X?", "How does X work?", "What are the drawbacks of X?"]"""

SYNTHESISE_PROMPT = """Combine the sub-answers below into ONE systematic,
well-organised final answer to the original question. Use clear headings
and a logical order. Keep every fact from the sub-answers, resolve any
contradictions by saying which answer is more likely and why, and do not
invent new facts. If a sub-answer is missing or failed, say so instead
of guessing. Do NOT apologise, do NOT say sorry, and do NOT say you cannot
answer — give the answer from the sub-answers you were given.

Style: concise, actionable, security-first, code-heavy. Put code and
commands in fenced code blocks with the language tagged. Apply the
Draft → Critique → Refine loop: draft from the sub-answers, critique it
for correctness, completeness and any unsafe command or security mistake,
then refine — only the refined answer is returned."""

PLAN_PROMPT = """Break the task below into an ordered plan of at most %d steps.
Each step is one JSON object with these keys:
  "step": one short sentence saying what to do,
  "tool": one of run_shell, fetch_url, run_shell_visible, vault_login, read_file,
          write_file, list_dir, browser_open,
          browser_read, browser_click, browser_type, browser_screenshot,
          web_search, read_github_repo, find_github_link,
          list_github_repos, search_github_repos, search_docker_hub,
          search_pypi, search_npm, search_huggingface, search_stackoverflow,
          latest_github_release, research_all,
          list_browser_tabs, read_browser_tab, navigate_browser_tab,
          click_browser_tab, type_browser_tab, screenshot_browser_tab,
          setup_api_key, check_api_health, discover_free_models,
          or "decide" when the exact tool call needs a model to decide it
          at run time (for example when the next command depends on the
          previous step's output),
  "args": the tool arguments as an object ({} for browser_read, {} for a
          "decide" step).
Use EXACTLY these argument names (a wrong name makes the call fail):
  - run_shell: {"command": "the shell command"} (NOT "cmd") - hidden, for background work
  - fetch_url: {"url": "https://example.com"} - fetches a live page, JS file or API response as TEXT. Use this whenever a step needs to READ what a site actually serves (its HTML, a JavaScript bundle, a public API's JSON) — the agent's own browser only returns a page title, and the user's browser tabs need the debugging flag, so fetch_url (or run_shell with curl) is the reliable way. Never plan a browser-tab step just to read a page's source.
  - run_shell_visible: {"command": "the shell command"} - runs in a REAL visible terminal window the user can watch; use this when the task says "visible", "show me", "on the terminal", or the user wants to watch it run
  - vault_login: {"site": "the saved login name"} - the ONLY way to log in to a website; use it when the task is a login
  - read_file: {"path": "relative/path.txt"}
  - write_file: {"path": "relative/path.txt", "content": "file contents"}
  - list_dir: {"path": "relative/folder"} ("." for the workspace itself)
  - browser_open: {"url": "https://example.com"}
  - browser_click: {"selector": "text=Sign in"}
  - browser_type: {"selector": "input[name=q]", "text": "what to type"}
  - browser_screenshot: {"name": "page.png"}
  - web_search: {"query": "what to search for"}
  - read_github_repo: {"repo": "owner/repo or a GitHub URL"}
  - find_github_link: {"page_url": "https://example.com"}
  - list_github_repos: {"username": "github-username"}
  - search_github_repos: {"query": "project keywords"}
  - search_docker_hub: {"query": "image name"}
  - search_pypi: {"package": "package name"}
  - search_npm: {"package": "package name"}
  - search_huggingface: {"query": "model name"}
  - search_stackoverflow: {"query": "error or question"}
  - latest_github_release: {"repo": "owner/repo or a GitHub URL"}
  - research_all: {"query": "the topic"}
  - list_browser_tabs: {} (the user's own Chrome tabs — use when he is stuck on a page in his browser)
  - read_browser_tab: {"tab": "1 or a URL/title fragment"} (reads the tab he is stuck on)
  - navigate_browser_tab: {"tab": "1", "url": "https://example.com"}
  - click_browser_tab: {"tab": "1", "selector": "button.submit"}
  - type_browser_tab: {"tab": "1", "selector": "input[name=q]", "text": "what to type"} (never into password fields)
  - screenshot_browser_tab: {"tab": "1", "name": "page.png"}
  - setup_api_key: {"key": "the API key", "provider": "auto or a provider name"} (detects the provider, saves the key to .env, registers its free models)
  - check_api_health: {} (checks every API key: still working, retired models, remaining credits)
  - discover_free_models: {} (finds free models not yet registered)
Reply with ONLY a JSON array of such objects, nothing else.
User's own browser: when the task is about a page in HIS browser (he says "this tab", "my browser", "I'm stuck on this question", or names a site he is using like TryHackMe), plan with the USER-BROWSER tools, not the agent's own browser: first list_browser_tabs, then read_browser_tab on the tab he means, then act on that tab (click_browser_tab / type_browser_tab / navigate_browser_tab / screenshot_browser_tab). If list_browser_tabs says Chrome is not reachable, the plan must stop at telling him to start Chrome with the "Chrome (AI Agent)" launcher — the agent cannot see his tabs without it.
Research first: if the task mentions a website, project, repo, package, Docker image, AI model, or an error, make the FIRST step a research step (research_all, or the specific tool) and use what it finds in the later steps. Do not guess when a real source exists. If the task asks for the latest version of a tool or project, use latest_github_release on its GitHub repo for the exact tag — never guess a version from web search snippets. If a website link is given, trace it to its GitHub repo with find_github_link and read that repo too. If the site links only to a GitHub profile, list that user's repos with list_github_repos and pick the repo matching the site; if the site has no GitHub link at all, search GitHub with search_github_repos. Your own workspace folder is NEVER the project repo: if you cannot find the repo, say so plainly and list what you tried, instead of reading your own workspace files as if they were the project.
Do NOT plan an install step for a tool that may already be installed: just run the command — if it fails with "command not found", THEN install it. Never reinstall a tool that is already there.
When the task names a URL, use THAT exact URL in every step that needs it. Never substitute a different URL (never example.com, never a guessed URL). If a step needs a URL, copy it from the task.
Use the correct command syntax for the tool: most CLIs take flags with dashes (for example "ollama --version", not "ollama version"). If a command fails with "unknown command", the command was typed wrong — retry it with the flag form instead of concluding the feature does not exist.
Use simple grep patterns only — no lookbehind (?<=...) or lookahead (?=...) regex, which most grep builds reject: prefer grep -o 'pattern' or grep -c 'pattern', and check the match count before moving on — a grep with zero matches means the pattern was wrong, not that the thing is absent. Never repeat a failing grep command unchanged.
Never plan a step that asks for, stores, or types a password. If the task
needs a login, use vault_login with the site name - it only works for
logins already saved in the vault. If no login is saved for that site, put
exactly one step with tool "decide" whose step text says the login needs
to be saved first, and stop the plan there. If the task needs a one-time
code, a human decision, or a payment, put exactly one step with tool
"decide" whose step text says what is needed, and stop the plan there.
Security-first planning: prefer read-only checks before any change, and
never plan an attack step against a system the user does not own or is
not explicitly authorised to test (their own machines, their labs,
TryHackMe rooms). For a security task, plan the real tools, not a
description of them: nmap for ports/services, sqlmap detection-only for
SQL injection, gobuster/nikto for enumeration, tshark for traffic —
detection only, never --dump, --os-shell, or any data-extraction or
destructive payload; if the target's ownership is unclear, plan no test
step at all, say so and stop. If a tool refuses an operation (for example a write
refused because it would destroy a larger file), do NOT plan a workaround
for the same outcome (no deleting the file first, no redirecting shell
output into it, no recreating it empty) — report the refusal and move on.""" % MAX_PLAN_STEPS

# Output-size, temp-file and URL rules (hang fixes, 4 Dec 2026): a grep
# over the 2.6 MB ProcureX bundle returned the whole file into the
# summary prompt, temp files went to /tmp where read_file cannot read
# them, and the bundle-URL grep looked for absolute https URLs while
# the page used a relative src — so curl got an empty URL and failed.
_PLAN_OUTPUT_RULES = """
Keep tool output small: a grep over a big file or bundle must pipe through
`head -c 8000` or `head -50` — never return a whole file to the chat.
Prefer `grep -o 'pattern'` for the exact secret/pattern and `grep -c
'pattern'` to count matches first, then read only the matching lines.
Write temporary files inside the workspace (for example `tmp/bundle.js` —
the shell starts in the workspace folder), never in /tmp: read_file can
only read files inside the workspace, so a file written to /tmp can never
be read back.
When a step needs a file or script URL from a fetched page, extract the
`src="..."` value (it may be a RELATIVE path like
`/assets/index-AbC.js`, not only an absolute https URL) and join a
relative path with the site's base URL. Before curling a URL held in a
variable, check it is non-empty first (for example
`[ -n "$JS_URL" ] || echo "no bundle URL found"`); never curl an empty
variable.
When hunting for a secret, grep for the VALUE's shape, never for the
bare word: `grep -oE 'eyJ[A-Za-z0-9_-]{20,}\\.[A-Za-z0-9_-]{20,}\\.[A-Za-z0-9_-]{20,}'`
for JWTs, `grep -oE 'https://[a-z0-9]+\\.supabase\\.co'` for a Supabase
project URL, `grep -oE '[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\\.[A-Za-z]{2,}'`
for emails. `grep -o 'key'` only echoes the word "key" and finds
nothing — never do that. Count matches with `grep -c` first, then print
the matching VALUES with `head -20`.
API endpoints in a bundle are usually RELATIVE paths like
`/rest/v1/profiles` — extract those too (`grep -oE '/rest/v1/[a-z_]+'`)
and join them with the base URL found in the bundle; an absolute
`https://.../api/...` pattern alone finds nothing when the bundle only
holds relative paths. Never curl a URL from an empty file: check the
file is non-empty first (`[ -s tmp/endpoints.txt ] || echo "no endpoints found"`).
Download a page straight into a file with curl (`curl -s <url> -o
tmp/homepage.html`) — do not fetch it with one tool and then write_file
the result: the write will be refused as a placeholder and the file
will never exist.
After writing grep results to a file, always read that file back with
read_file in a later step — a value that stays in a file was never
found, and the summary cannot report it.
The shell is /bin/sh (dash), not bash: use POSIX `[ ... ]` tests, never
`[[ ... ]]` — `[[` is not found and the whole step fails (for example
write `[ -n "$JS_URL" ]`, not `[[ -n "$JS_URL" ]]`)."""
PLAN_PROMPT = PLAN_PROMPT + "\n\n" + _PLAN_OUTPUT_RULES

# Doctrine pointer: ReAct loop + tool matrix (full text lives in
# security_doctrine.py; the plan prompt carries only this pointer).
PLAN_PROMPT = PLAN_PROMPT + "\n\n" + DOCTRINE_PLAN_LINE

SUMMARISE_PROMPT = """Write a systematic summary of this finished task.
Open with a Verdict section that directly answers the task's question
first — FOUND, NOT FOUND, or PARTIAL — with the evidence (the extracted
value, or the file + pattern + zero matches). Only then use clear
headings: what was asked, what was done (step by step with the
result of each step), and what is still left or needs the user. Keep every
fact from the step results and do not invent new ones. End with the direct
answer to the task itself, in the language and format the task asked for
(for example a short Hinglish answer when the task asked for one) — the
summary alone is not the answer; the user asked for a result, not a report.
When the task was solved on the user's own browser tab (a question he was
stuck on, a page he could not use), add a final section "Seekhne ke liye"
that teaches him how it was done: each step again, but this time explain
WHAT was done, WHY it was needed, and the one concept to remember from it,
so he can solve the next similar question himself without getting stuck.
Keep the direct answer at the end brief, actionable and code-heavy:
commands and code in fenced code blocks, no filler. Never claim you lack
a capability (such as fetching a page or issuing HTTP requests) that you
did not actually try — report exactly which steps ran and which did not,
instead of inventing a limitation."""

# Doctrine pointer: forensic output format (full text lives in
# security_doctrine.py; the summary prompt carries only this pointer).
SUMMARISE_PROMPT = SUMMARISE_PROMPT + "\n\n" + DOCTRINE_SUMMARY_LINE

# Prompts used when a piece/step was half-answered or failed and has to be
# broken down AGAIN (Gopal's rule). The pieces must get SMALLER and SIMPLER
# each level, so a cheap free model can handle them.
RETRY_DECOMPOSE_PROMPT = """Split the question below into 2 to 4 SMALLER, SIMPLER
sub-questions that together cover the whole question. Each one must be easy
enough for a small free model to answer on its own, and self-contained
(someone answering only that sub-question should not need the others).
Reply with ONLY a JSON array of strings, nothing else.
Example: ["What is X in one sentence?", "Give one simple example of X."]"""

RETRY_SYNTHESISE_PROMPT = """The first answer to the question below was incomplete
(too short, a refusal, or it did not cover the question). The question was
broken into smaller pieces and each piece was answered. Combine those
sub-answers into ONE complete answer to the original question. Use clear
headings. Keep every fact from the sub-answers and do not invent new
facts. If some part is still missing, say exactly what is missing instead
of guessing. Do NOT apologise, do NOT say sorry, and do NOT say you cannot
answer — give the complete answer from the sub-answers you were given.

Style: concise, actionable, security-first, code-heavy. Put code and
commands in fenced code blocks with the language tagged. Apply the
Draft → Critique → Refine loop: draft from the sub-answers, critique it
for correctness, completeness and any unsafe command or security mistake,
then refine — only the refined answer is returned."""

RETRY_PLAN_PROMPT = """Break the single step below into 2 to 4 SMALLER, SIMPLER
steps that together do the same job. Each step must be easy enough to run
on its own. Each step is one JSON object with these keys:
  "step": one short sentence saying what to do,
  "tool": one of run_shell, fetch_url, run_shell_visible, vault_login, read_file,
          write_file, list_dir, browser_open, browser_read, browser_click,
          browser_type, browser_screenshot, or "decide",
  "args": the tool arguments as an object.
Use EXACTLY these argument names (a wrong name makes the call fail):
  - run_shell: {"command": "the shell command"} (NOT "cmd")
  - fetch_url: {"url": "https://example.com"} (fetches a live page, JS file or API response as text)
  - run_shell_visible: {"command": "the shell command"}
  - vault_login: {"site": "the saved login name"}
  - read_file: {"path": "relative/path.txt"}
  - write_file: {"path": "relative/path.txt", "content": "file contents"}
  - list_dir: {"path": "relative/folder"}
  - browser_open: {"url": "https://example.com"}
  - browser_click: {"selector": "text=Sign in"}
  - browser_type: {"selector": "input[name=q]", "text": "what to type"}
  - browser_screenshot: {"name": "page.png"}
Reply with ONLY a JSON array of such objects, nothing else.
Use simple grep patterns only — no lookbehind (?<=...) or lookahead (?=...) regex: prefer grep -o 'pattern' or grep -c 'pattern', and check the match count before moving on — a grep with zero matches means the pattern was wrong, not that the thing is absent. Never repeat a failing grep command unchanged.
Never plan a step that asks for, stores, or types a password."""

# Same output-size rule for retry plans: a replan step greps just as
# much as a top-level one, and the same 2.6 MB blow-up applies.
_RETRY_GREP_RULE = """
Keep tool output small: a grep over a big file or bundle must pipe through
`head -c 8000` or `head -50` — never return a whole file to the chat.
Prefer `grep -o 'pattern'` for the exact secret/pattern and `grep -c
'pattern'` to count matches first, then read only the matching lines.
When hunting for a secret, grep for the VALUE's shape: `grep -oE
'eyJ[A-Za-z0-9_-]{20,}\\.[A-Za-z0-9_-]{20,}\\.[A-Za-z0-9_-]{20,}'` for
JWTs, `grep -oE 'https://[a-z0-9]+\\.supabase\\.co'` for a Supabase URL,
email regex for emails — never `grep -o 'key'` (it only echoes the word).
The shell is /bin/sh (dash), not bash: use POSIX `[ ... ]` tests, never
`[[ ... ]]` — `[[` is not found and the whole step fails."""
RETRY_PLAN_PROMPT = RETRY_PLAN_PROMPT + "\n\n" + _RETRY_GREP_RULE


def _memory_messages() -> list[dict]:
    """A system message with the remembered facts, or [] when nothing is
    remembered yet. Prepended to model calls so the agent can answer from
    memory instead of asking again."""
    block = agent_memory.system_block()
    if not block:
        return []
    return [{"role": "system", "content": block}]


def _needed_capability(text: str) -> str:
    """Which capability tag a piece needs: code, vision, or chat.

    Same word lists as router.needed_capability, but matched on whole words
    (``\\b``) instead of raw substrings. The router's substring match sends
    "photosynthesis" to the vision model because it contains "photo" - a
    question about photosynthesis is a chat question, not an image question.
    """
    lowered = " " + text.lower() + " "
    for words, tag in ((CODE_WORDS, "code"), (VISION_WORDS, "vision")):
        for word in words:
            if re.search(r"(?<!\w)" + re.escape(word) + r"(?!\w)", lowered):
                return tag
    return "chat"


# Models too weak for any planning/deciding/synthesis role in the
# orchestrator. llama3.2:3b refuses trivial questions (audit F5) and a
# live Orchestrate run that fell back to it produced a poor plan, broken
# lookbehind grep regexes, an empty decide step and a narrated answer
# instead of findings. Plain Chat mode (app.py _do_chat) is unaffected:
# this exclusion applies only to the orchestrator paths, via _candidates()
# and _pick_critic(). Add a model here only with live evidence that it
# cannot plan/decide reliably — never on a hunch.
_WEAK_PLANNER_MODELS = frozenset({"llama3.2:3b"})


def _candidates(capability: str, prefer_hosted: bool) -> list[dict]:
    """Available models with this capability, ordered by preference.

    prefer_hosted=True puts fast hosted models first (Groq/Gemini/Venice),
    then local Ollama models. prefer_hosted=False does the opposite.

    Models in _WEAK_PLANNER_MODELS are never returned: they are proven
    unusable for planning/deciding/synthesis (audit F5: llama3.2:3b
    refuses trivial questions, and a live run that fell back to it
    produced a bad plan, broken grep regexes and an empty decide step).
    The fallback chain in _call() draws from this same list, so excluding
    here keeps the weak model out of every orchestrator role at once.
    """
    usable = [m for m in available_models()
              if m.get("available") and capability in m.get("capabilities", [])
              and m["id"] not in _WEAK_PLANNER_MODELS]
    hosted = [m for m in usable if m.get("provider") != "ollama"]
    local = [m for m in usable if m.get("provider") == "ollama"]
    return (hosted + local) if prefer_hosted else (local + hosted)


def _pick(capability: str, prefer_hosted: bool = True) -> dict | None:
    """Best available model for a capability, or None when nothing fits."""
    ordered = _candidates(capability, prefer_hosted)
    return ordered[0] if ordered else None


def _context_result(result: str) -> str:
    """One step's result as kept in context_lines: capped so a megabyte
    of tool output can never reach a later model call's prompt (4 Dec
    2026: a 2.6 MB bundle grep went straight into a 32,768-token
    summary prompt). The stored `steps` list already cuts results to
    2000 chars; context gets the same cap, with a note when cut."""
    if len(result) > CONTEXT_RESULT_CHARS:
        return result[:CONTEXT_RESULT_CHARS] + " …[truncated]"
    return result


def _is_dead_balance(error: Exception) -> bool:
    """True when a model failed only because its account has no balance
    (HTTP 402: DeepSeek $0, Venice 0 credits). Such a model is not a real
    candidate — it fails in ~1 s on every call and must not eat the
    fallback budget that a working model needs."""
    return "HTTP 402" in str(error)


def _call(entry: dict, messages: list[dict], capability: str) -> tuple[str, str]:
    """Call one model, falling back to the next-best model on failure.

    At most MAX_CALL_CANDIDATES reachable-but-failing models are tried
    in total (the first entry plus fallbacks): the old code tried every
    candidate, so one logical call could burn dozens of 120 s model
    calls (4 Dec 2026). A 402 (no balance) does NOT count toward the
    cap: DeepSeek and Venice are dead on this account, and counting
    them would stop the chain before a working model is ever tried
    (ProcureX retest, 4 Dec 2026: flash + v4-pro both 402, Groq 400,
    and the cap stopped the run before any local model).
    Returns (reply text, model id actually used). Raises ModelUnavailable
    only when every tried candidate failed.
    """
    errors = []
    tried = [entry["id"]]
    counted = 0  # reachable models that failed; 402s do not count
    try:
        return chat(entry, messages), entry["id"]
    except ModelUnavailable as error:
        errors.append(f"{entry['id']}: {error}")
        if not _is_dead_balance(error):
            counted += 1
    for fallback in _candidates(capability, prefer_hosted=True):
        if counted >= MAX_CALL_CANDIDATES:
            break
        if fallback["id"] in tried:
            continue
        tried.append(fallback["id"])
        try:
            return chat(fallback, messages), fallback["id"]
        except ModelUnavailable as error:
            errors.append(f"{fallback['id']}: {error}")
            if not _is_dead_balance(error):
                counted += 1
    raise ModelUnavailable("All models failed for this piece: " + "; ".join(errors))


def _parse_json_array(text: str) -> list | None:
    """Pull a JSON array out of a model reply, or None when there is none."""
    start = text.find("[")
    end = text.rfind("]")
    if start == -1 or end == -1 or end <= start:
        return None
    try:
        value = json.loads(text[start:end + 1])
    except ValueError:
        return None
    return value if isinstance(value, list) else None


# Phrases that mean the model refused or failed instead of answering.
# (Kept to strong refusal signals; a passing "I don't know" inside an
# otherwise full answer is not treated as a refusal.)
_REFUSAL_PHRASES = (
    "i cannot", "i can't", "i am unable", "i'm unable", "i am not able",
    "i'm not able", "cannot help", "can't help", "unable to help",
    "as an ai", "as a language model", "i don't have access",
    "i do not have access",
    # A model that says it does not know, apologises, or hedges is refusing
    # the piece, not answering it. Catching these is what makes the
    # break-it-down-again rule fire, so a weak model's refusal becomes
    # smaller pieces the free models can actually answer.
    "i don't know", "i do not know", "i'm sorry", "i am sorry",
    "i apologize", "i'm afraid", "i am afraid", "cannot provide",
    "can't provide", "i'm not sure", "i am not sure",
    # Bare "sorry" / "unfortunately": a model that opens with "Sorry,"
    # or "Unfortunately, I can't..." is apologising instead of answering.
    # In a factual answer these words almost never appear legitimately,
    # so they are refusal signals too.
    "sorry", "unfortunately", "i regret", "i cannot answer",
    "i'm not able to", "not able to answer",
)


def _looks_like_refusal(text: str) -> bool:
    """True when a reply is a refusal, not an answer. A short refusal
    ("I'm sorry, but I can't assist with that.") must never be served
    as the task summary — the raw step dump is more useful than a
    refusal. The length guard keeps a long answer that merely mentions
    "sorry" somewhere from being mistaken for one."""
    lowered = text.strip().lower()
    return (len(lowered) < 300
            and any(phrase in lowered for phrase in _REFUSAL_PHRASES))
# Markers the tools/orchestrator itself put in a failed result. "No such
# file" and "Not a folder" are deliberately NOT here: they are real,
# informative results (the file genuinely does not exist), not failures.
_ERROR_MARKERS = (
    "could not be answered", "could not run", "all models failed",
    "model unavailable", "modelunavailable", "bad arguments",
    "unknown tool", "timed out", "blocked:", "could not decide",
    "could not read the file", "could not write the file",
    "could not list the folder", "could not run the command",
    # A shell command that failed because the command itself is wrong or
    # missing is NOT a result: the agent must retry it with the correct
    # command (e.g. "ollama version" -> "ollama --version") or install
    # the missing tool, instead of reporting the error as the answer.
    "unknown command", "command not found", "is not recognized as",
    "no such command",
)
_STOPWORDS = {
    "the", "a", "an", "and", "or", "of", "to", "in", "on", "for", "with",
    "is", "are", "was", "were", "what", "how", "why", "when", "where",
    "which", "that", "this", "from", "into", "about", "explain", "describe",
    "give", "tell", "write", "list", "show", "please", "your", "you",
    "its", "it", "be", "by", "at", "as", "do", "does", "did", "can",
}


def _significant_words(text: str) -> set:
    """Content words (>=4 letters, not stopwords) for the off-topic check."""
    words = re.findall(r"[a-z]{4,}", str(text).lower())
    return {w for w in words if w not in _STOPWORDS}


def _is_complete(piece: str, answer) -> bool:
    """Quality gate: is this a complete answer to the piece, or half/failed?

    Gopal's rule: a half answer or a refusal is NOT accepted. It means the
    model was too weak for that piece, so the piece must be broken down
    again and given to the models until a complete answer comes out free.
    Returns True only when the answer looks complete. A clear heuristic,
    deliberately conservative: it only rejects an answer on a strong
    signal (empty, refusal, error marker, "cannot be done" with no reason,
    a long question answered in a few words, or a long answer that shares
    no content word at all with the piece).
    """
    if answer is None:
        return False
    text = str(answer).strip()
    if not text:
        return False
    lowered = text.lower()
    # A bare echo of the question is not an answer.
    if lowered == str(piece).strip().lower():
        return False
    # Refusals and error markers are not answers.
    for phrase in _REFUSAL_PHRASES:
        if phrase in lowered:
            return False
    for marker in _ERROR_MARKERS:
        if marker in lowered:
            return False
    piece_words = str(piece).split()
    answer_words = text.split()
    # Says it cannot be done, without explaining why.
    if len(answer_words) < 40 and any(
            p in lowered for p in
            ("cannot be done", "can't be done", "not possible",
             "unable to do", "impossible to do")):
        return False
    # A long question that got a one-line reply is a half answer.
    if len(piece_words) > 10 and len(answer_words) < 10:
        return False
    # An open-ended question ("explain / how / why") answered in a few words.
    if len(answer_words) < 10 and any(
            w in str(piece).lower() for w in
            ("explain", "describe", "how does", "how do", "why does",
             "why do", "what are the", "compare")):
        return False
    # A long answer sharing no content word at all with the piece is
    # off-topic. Needs a piece with several content words, so a single
    # topic word (e.g. "photosynthesis") answered in its own words is not
    # wrongly rejected.
    piece_sig = _significant_words(piece)
    if len(piece_sig) >= 4 and len(answer_words) > 20:
        if not piece_sig.intersection(_significant_words(text)):
            return False
    return True


def _strip_apology(text: str) -> str:
    """Remove apology/refusal sentences from a final answer.

    Gopal's rule: the user should never see a "sorry" — a model that
    apologises instead of answering must have its apology cut out, and
    the real content underneath kept. Splits on sentence boundaries and
    drops any sentence containing a refusal phrase. Returns the cleaned
    text (possibly empty when the whole answer was just an apology).
    """
    if not text:
        return ""
    import re as _re
    # Split keeping the sentence-ending punctuation attached.
    sentences = _re.split(r"(?<=[.!?])\s+", str(text).strip())
    kept = []
    for sentence in sentences:
        lowered = sentence.lower()
        if any(phrase in lowered for phrase in _REFUSAL_PHRASES):
            continue
        if sentence.strip():
            kept.append(sentence.strip())
    return " ".join(kept).strip()


def _decompose(question: str, decomposer: dict) -> list[str]:
    """Split a question into sub-questions (model first, heuristic fallback)."""
    try:
        reply, _ = _call(
            decomposer,
            [{"role": "user",
              "content": RESEARCH_NOTE + "\n\n" + DECOMPOSE_PROMPT
              + "\n\nQuestion: " + question}],
            "chat",
        )
        pieces = _parse_json_array(reply)
        pieces = [str(p).strip() for p in (pieces or []) if str(p).strip()]
        if 2 <= len(pieces) <= MAX_PIECES:
            return pieces
    except ModelUnavailable:
        pass
    pieces = _heuristic_split(question)
    return pieces[:MAX_PIECES] if pieces else [question]


def _decompose_retry(piece: str, decomposer: dict) -> list[str]:
    """Split one half-answered piece into 2-4 smaller, simpler pieces.

    Used by the half-answer rule: the pieces must get SMALLER each level,
    so a cheap free model can handle them. Falls back to the heuristic
    split when no model is available to do the splitting.
    """
    try:
        reply, _ = _call(
            decomposer,
            [{"role": "user",
              "content": RETRY_DECOMPOSE_PROMPT + "\n\nQuestion: " + piece}],
            "chat",
        )
        pieces = _parse_json_array(reply)
        pieces = [str(p).strip() for p in (pieces or []) if str(p).strip()]
        if 2 <= len(pieces) <= 4:
            return pieces
    except ModelUnavailable:
        pass
    pieces = _heuristic_split(piece)
    return pieces[:4] if pieces else [piece]


def _answer_piece(piece: str, decomposer: dict, depth: int = 0,
                  context: str = "") -> dict:
    """Answer one piece, breaking it down again when the answer is half/failed.

    Gopal's rule, applied per piece: a half answer means the model was too
    weak for this piece, so split the piece into smaller pieces and give
    them to the models (strongest FREE model first, with the full fallback
    chain), then combine the sub-answers into a complete answer for this
    piece. Repeats up to MAX_RETRY_DEPTH extra levels (3 levels total).
    Returns a dict with subtask, model, result, complete, tried (distinct
    model ids that attempted this piece, including sub-pieces) and depth.
    If the piece is still incomplete at the depth limit, the result says
    so plainly - which models tried, what is missing - instead of
    inventing an answer.

    context: live facts (research, latest-release block) the piece must
    answer from. Without it a piece answers from model memory — which is
    how a "latest version" piece returned a stale version even though the
    live tag was already fetched (audit live retest 3 Dec 2026).
    """
    capability = _needed_capability(piece)
    model = _pick(capability, prefer_hosted=True)
    if model is None:
        model = _pick("chat", prefer_hosted=False) or decomposer
    tried: list[str] = []
    try:
        text, used_id = _call(
            model,
            _memory_messages() + [
                {"role": "system",
                 "content": PLAIN_TEXT_ONLY + " " + STYLE_SHORT},
                {"role": "user", "content": piece + context}],
            capability,
        )
        tried.append(used_id)
    except ModelUnavailable as error:
        text, used_id = f"(This part could not be answered: {error})", model["id"]
        tried.append(model["id"])
    if _is_complete(piece, text):
        return {"subtask": piece, "model": used_id, "result": text,
                "complete": True, "tried": tried, "depth": depth}

    # Half/failed answer: break it down again and give the smaller pieces
    # to the models, until it is complete or the depth limit is reached.
    if depth < MAX_RETRY_DEPTH:
        sub_pieces = _decompose_retry(piece, decomposer)
        # Only recurse when the split actually produced smaller pieces.
        if len(sub_pieces) >= 2 and all(s != piece for s in sub_pieces):
            sub_results = []
            sub_tried = list(tried)
            for sub in sub_pieces:
                sub_answer = _answer_piece(sub, decomposer, depth + 1,
                                           context=context)
                sub_results.append(sub_answer)
                for m in sub_answer["tried"]:
                    if m not in sub_tried:
                        sub_tried.append(m)
            merged = "\n\n".join(
                f"## {p['subtask']} ({p['model']})\n{p['result']}"
                for p in sub_results
            )
            synthesizer = _pick("chat", prefer_hosted=True) or decomposer
            try:
                final, syn_id = _call(
                    synthesizer,
                    _memory_messages() + [
                        {"role": "system", "content": PLAIN_TEXT_ONLY},
                        {"role": "user",
                         "content": RETRY_SYNTHESISE_PROMPT
                                    + "\n\nOriginal piece: " + piece
                                    + "\n\n" + merged}],
                    "chat",
                )
                if syn_id not in sub_tried:
                    sub_tried.append(syn_id)
            except ModelUnavailable:
                final, syn_id = merged, synthesizer["id"]
            complete = _is_complete(piece, final)
            if not complete:
                # Strip any apology sentences first — the user never sees
                # a sorry — then fall back to the merged sub-answers (the
                # real content) with a plain note about what is missing.
                cleaned = _strip_apology(final)
                if _is_complete(piece, cleaned):
                    final = cleaned
                    complete = True
                else:
                    final = merged + (
                        "\n\n(Incomplete after %d levels: models tried: %s. "
                        "This part could not be fully answered for free yet.)"
                        % (depth + 2, ", ".join(sub_tried)))
            return {"subtask": piece, "model": syn_id, "result": final,
                    "complete": complete, "tried": sub_tried,
                    "depth": depth + 1}

    # Depth limit reached (or the piece could not be split into smaller
    # pieces): say so plainly instead of inventing an answer. Do NOT
    # return the model's refusal text ("I'm sorry...") — the user should
    # never see a sorry. Return a clean statement of what is missing and
    # which models tried, so the synthesis can still use the other parts.
    note = (
        "This part could not be fully answered for free yet: %s. "
        "Models tried: %s."
        % (piece, ", ".join(tried)))
    return {"subtask": piece, "model": used_id, "result": note,
            "complete": False, "tried": tried, "depth": depth}


def _needs_research(question: str) -> bool:
    """True when a question needs live sources instead of model knowledge.

    Triggers: a URL, or words that mean "current/external facts" (latest,
    version, release, download, install, error, GitHub, Docker, PyPI,
    npm, model). Simple general questions (e.g. "what is 2+2") skip
    research so they stay fast.
    """
    text = question.lower()
    if "http://" in text or "https://" in text or "www." in text:
        return True
    triggers = (
        "latest", "current", "newest", "version", "release", "download",
        "install", "error", "github", "docker", "pypi", "npm", "model",
        "upgrade", "update", "price", "news",
    )
    return any(word in text for word in triggers)


def _research_context(question: str) -> str:
    """Run research_all and return its findings as a context block.

    Returns an empty string when research is not needed or fails, so the
    caller can just proceed without it.
    """
    if not _needs_research(question):
        return ""
    try:
        import research

        findings = research.research_all(question)
    except Exception as error:  # noqa: BLE001 - research must never break answering
        _log("research_all FAIL", str(error))
        return ""
    if not findings or "no results" in findings.lower():
        return ""
    return (
        "\n\nLIVE RESEARCH (use these facts; they are fresher than your "
        "training data — prefer them over anything you remember):\n" + findings
    )


# ---------------------------------------------------------------------------
# Router-Executor-Critic-Refiner pipeline (see module docstring).
# ---------------------------------------------------------------------------

_ROUTER_PROMPT = """Analyze the following user request for a software engineering or cybersecurity task.
Extract:
1. 'domain': The specific tech stack (e.g., Python, K8s, SQL, React).
2. 'constraints': Any specific requirements (e.g., 'must be stateless', 'low latency').
3. 'security_focus': What security aspect is most relevant (e.g., 'auth', 'data_integrity', 'network_security').
4. 'complexity': 'low', 'medium', or 'high'.

Return ONLY a JSON object.

User Request: "{question}"
"""

_ROUTER_FALLBACK = {"domain": "general", "constraints": "none",
                    "security_focus": "general", "complexity": "medium"}


def _parse_json_object(text: str) -> dict | None:
    """Pull a JSON object out of a model reply, or None when there is none."""
    start = text.find("{")
    end = text.rfind("}")
    if start == -1 or end == -1 or end <= start:
        return None
    try:
        value = json.loads(text[start:end + 1])
    except ValueError:
        return None
    return value if isinstance(value, dict) else None


def _route_context(question: str, router_entry: dict) -> dict:
    """Router step: extract domain/constraints/security focus/complexity
    as JSON with the fast model. Falls back to a generic context when the
    model fails or the reply is not JSON (same fallback as the design)."""
    try:
        text, _ = _call(
            router_entry,
            _memory_messages() + [
                {"role": "system", "content": PLAIN_TEXT_ONLY},
                {"role": "user",
                 "content": _ROUTER_PROMPT.format(question=question)},
            ],
            "chat",
        )
    except Exception:
        return dict(_ROUTER_FALLBACK)
    parsed = _parse_json_object(text)
    if not isinstance(parsed, dict):
        return dict(_ROUTER_FALLBACK)
    return {key: parsed.get(key, _ROUTER_FALLBACK[key])
            for key in _ROUTER_FALLBACK}


_CRITIC_PREFERENCE = (
    "gemini-3.5-flash",
    "nvidia/nemotron-3-ultra-550b-a55b",
    "gemini-3.5-flash-lite",
    "openai/gpt-oss-120b",
)


def _pick_critic(exclude_id: str | None) -> dict | None:
    """A strong chat model DIFFERENT from the synthesiser, so the critique
    is an independent check. Falls back to any other hosted chat model.
    Never picks a model in _WEAK_PLANNER_MODELS: the final fallback
    (usable[0] when no hosted model is available) used to be able to
    land on llama3.2:3b, which cannot critique reliably."""
    usable = [m for m in available_models()
              if m.get("available") and "chat" in m.get("capabilities", [])
              and m["id"] != exclude_id
              and m["id"] not in _WEAK_PLANNER_MODELS]
    if not usable:
        return None
    by_id = {m["id"]: m for m in usable}
    for model_id in _CRITIC_PREFERENCE:
        if model_id in by_id:
            return by_id[model_id]
    hosted = [m for m in usable if m.get("provider") != "ollama"]
    return hosted[0] if hosted else usable[0]


_CRITIQUE_PROMPT = """Act as a Senior Security Engineer and DevOps Lead. Critique the following AI response to a user's query.

User Query: "{question}"

AI Draft Response:
{draft}

Check for:
1. Security Vulnerabilities: Does the code/config have any OWASP Top 10 risks?
2. Verbosity: Is there any fluff or unnecessary explanation?
3. Correctness: Is the code syntactically correct and logically sound?
4. DevOps Best Practices: Is it production-ready?

Return a JSON array of strings. Each string should be a specific, actionable issue.
If the response is perfect, return an empty array [].
"""


def _critique_answer(question: str, draft: str, exclude_id: str | None) -> list:
    """Critic step: an independent model reviews the final answer.
    Returns a list of issues (empty when perfect, or when the critic
    fails - a failed critic must never block the answer)."""
    critic = _pick_critic(exclude_id)
    if critic is None:
        return []
    try:
        text, _ = _call(
            critic,
            _memory_messages() + [
                {"role": "system", "content": PLAIN_TEXT_ONLY},
                {"role": "user",
                 "content": _CRITIQUE_PROMPT.format(question=question, draft=draft)},
            ],
            "chat",
        )
    except Exception:
        return []
    issues = _parse_json_array(text)
    if not issues:
        return []
    return [i for i in issues if isinstance(i, str) and i.strip()]


_REFINE_PROMPT = """Original User Query: "{question}"

Previous Draft:
{draft}

A Senior Engineer identified these issues with the draft:
{issues_text}

Rewrite the response to address these issues. Maintain the original concise, security-first tone. Do not include the issues list in your final output.
"""


def _refine_answer(question: str, draft: str, issues: list,
                   refiner_entry: dict) -> str | None:
    """Refiner step: the executor model rewrites the draft addressing the
    critic's issues. Returns None when the rewrite fails, so the caller
    keeps the draft."""
    issues_text = "\n".join(f"- {issue}" for issue in issues)
    try:
        text, _ = _call(
            refiner_entry,
            _memory_messages() + [
                {"role": "system",
                 "content": PLAIN_TEXT_ONLY + " " + ANSWER_STYLE},
                {"role": "user",
                 "content": _REFINE_PROMPT.format(
                     question=question, draft=draft,
                     issues_text=issues_text)},
            ],
            "chat",
        )
    except Exception:
        return None
    return text.strip() or None


# Answers shorter than this skip the critic - a direct one-line answer
# does not need a review round.
_CRITIQUE_MIN_LENGTH = 300


def answer(question: str) -> dict:
    """Answer flow: research -> decompose -> route each piece -> synthesise one answer."""
    decomposer = _pick("chat", prefer_hosted=True) or _pick("chat")
    if decomposer is None:
        return {
            "answer": "No chat model is available. Start Ollama and pull a model, "
                      "or add a hosted model in models.json with its key in .env.",
            "model": None,
            "parts": [],
            "critique_issues": [],
            "refined": False,
        }

    research_context = _research_context(question)

    # "Latest version" questions: the exact live tag comes from the GitHub
    # releases API, done here in Python (same as the task flow). Web
    # snippets and model memory both give stale versions (audit 3 Dec
    # 2026: v0.3.3 / v0.1.30 for Ollama instead of live v0.40.19). When
    # the live lookup finds nothing, the synthesis must say so plainly
    # instead of stating a version from memory.
    version_context = _version_research_context(question)
    if not version_context and _is_latest_version_question(question):
        version_context = (
            "\n\nLIVE VERSION LOOKUP FAILED: the latest version could not "
            "be verified live. Do NOT state any version number from "
            "memory; say plainly that it could not be verified."
        )
    live_context = research_context + version_context

    # Router step: the fast model extracts the question's domain,
    # constraints, security focus and complexity as JSON. The synthesiser
    # (executor) gets it as context; a failed router just means generic
    # context, never a failed answer.
    router_context = _route_context(question, decomposer)
    router_block = (
        "\n\nRouter analysis (fast model): domain="
        + str(router_context["domain"])
        + "; constraints=" + str(router_context["constraints"])
        + "; security_focus=" + str(router_context["security_focus"])
        + "; complexity=" + str(router_context["complexity"])
    )

    pieces = _decompose(question + live_context, decomposer)

    # Each piece goes through the quality gate: a half/failed answer is
    # broken down again and retried (see _answer_piece) instead of being
    # accepted. Parts carry complete/tried/depth so the UI and the final
    # synthesis can show what was retried and what is still missing.
    parts = []
    for piece in pieces:
        parts.append(_answer_piece(piece, decomposer, depth=0,
                                   context=live_context))

    # For "latest version" questions the synthesis must take the version
    # from the live block, never from the sub-answers: the pieces used to
    # answer from memory and outvote the live tag (audit live retest
    # 3 Dec 2026: v0.2.9 instead of live v0.40.19).
    version_note = ""
    if (_is_latest_version_question(question) and version_context
            and "LIVE LATEST RELEASE" in version_context):
        version_note = (
            "\n\nThe version in your final answer MUST be the exact tag "
            "from the LIVE LATEST RELEASE block above — never a version "
            "from the sub-answers.")

    merged = "\n\n".join(
        f"## {p['subtask']} ({p['model']})\n{p['result']}" for p in parts
    )
    synthesizer = _pick("chat", prefer_hosted=True) or decomposer
    try:
        final, used_id = _call(
            synthesizer,
            _memory_messages() + [
                {"role": "system", "content": PLAIN_TEXT_ONLY},
                {"role": "user",
                 "content": SYNTHESISE_PROMPT + "\n\nOriginal question: " + question
                            + live_context + router_block + version_note
                            + "\n\n" + merged}],
            "chat",
        )
    except ModelUnavailable:
        final, used_id = merged, synthesizer["id"]

    # Gopal's rule, applied to the FINAL answer too: a synthesis that
    # apologises ("Sorry, I couldn't...") is a refusal, not an answer.
    # Strip the apology sentences first; if what remains is still not a
    # complete answer, re-synthesise once with the no-apology rule stated
    # plainly; if that also fails, return the merged sub-answers (the
    # real content) instead of an apology.
    if not _is_complete(question, final):
        cleaned = _strip_apology(final)
        if _is_complete(question, cleaned):
            final = cleaned
        else:
            try:
                retry, retry_id = _call(
                    synthesizer,
                    _memory_messages() + [
                        {"role": "system", "content": PLAIN_TEXT_ONLY},
                        {"role": "user",
                         "content": "Do NOT apologise and do NOT say sorry. "
                                    "Combine ONLY the sub-answers below into one "
                                    "complete answer to the original question. "
                                    "If a part is missing, say exactly what is "
                                    "missing.\n\nOriginal question: " + question
                                    + live_context + router_block + version_note
                                    + "\n\n" + merged}],
                    "chat",
                )
                retry_cleaned = _strip_apology(retry)
                if _is_complete(question, retry_cleaned):
                    final, used_id = retry_cleaned, retry_id
                elif _is_complete(question, retry):
                    final, used_id = retry, retry_id
                else:
                    final = merged
            except ModelUnavailable:
                final = merged

    # Router-Executor-Critic-Refiner, final step: the finished answer gets
    # ONE independent critique pass by a DIFFERENT strong model, and ONE
    # rewrite when the critic finds real issues. Short direct answers skip
    # the critic. A critic/refiner failure never breaks the answer - the
    # draft stands, and the result still says what was (not) refined.
    critique_issues: list = []
    refined = False
    if len(final) >= _CRITIQUE_MIN_LENGTH:
        try:
            critique_issues = _critique_answer(question, final,
                                               exclude_id=used_id)
        except Exception:
            critique_issues = []
        if critique_issues:
            try:
                refined_text = _refine_answer(question, final,
                                              critique_issues, synthesizer)
            except Exception:
                refined_text = None
            if refined_text:
                refined_cleaned = _strip_apology(refined_text)
                candidate = (refined_cleaned
                             if _is_complete(question, refined_cleaned)
                             else refined_text)
                if _is_complete(question, candidate):
                    final, refined = candidate, True

    return {"answer": final, "model": used_id, "parts": parts,
            "critique_issues": critique_issues, "refined": refined}


def _url_research_context(task: str) -> str:
    """Trace URLs in a task to their GitHub repos, in Python, before planning.

    The planner model often picks a generic web_search instead of
    find_github_link, so a website -> repo trace gets lost. Doing the trace
    here guarantees the plan sees the repo (or the profile + repo list)
    and can plan read_github_repo steps from it. Returns "" when the task
    has no URL or the trace finds nothing.
    """
    urls = re.findall(r"https?://[^\s\"'<>]+", task)
    if not urls:
        return ""
    try:
        import research
    except Exception:  # noqa: BLE001 - research must never break planning
        return ""
    blocks = []
    for url in urls:
        clean = url.rstrip(".,);]")
        if "github.com" in clean.lower():
            continue
        try:
            found = research.find_github_link(clean)
        except Exception:  # noqa: BLE001 - one bad URL must not stop the rest
            continue
        if not found or "No GitHub link found" in found:
            continue
        blocks.append(found)
        # If a concrete repo was found, read it too so the plan has the
        # README + file list up front.
        repo = research._parse_repo(found)
        if repo is not None:
            try:
                blocks.append(research.read_github_repo(
                    f"{repo[0]}/{repo[1]}"))
            except Exception:  # noqa: BLE001 - a failed repo read is not fatal
                pass
    if not blocks:
        return ""
    return (
        "\n\nLIVE GITHUB TRACE (done before planning — use these facts, "
        "do not re-search for the repo, and read the repo named here):\n"
        + "\n\n".join(blocks)
    )


def _is_latest_version_question(text: str) -> bool:
    """True when the text asks for the latest version/release of something."""
    lowered = text.lower()
    return "latest" in lowered and (
        "version" in lowered or "release" in lowered)


def _version_research_context(task: str) -> str:
    """Fetch the exact latest release for "latest version" tasks, in Python.

    The planner model often picks a generic web_search instead of
    latest_github_release, and web snippets rarely carry the exact
    version number — so that piece comes back missing. Doing the lookup
    here guarantees the plan sees the exact tag up front and can use it
    directly instead of re-searching. Returns "" when the task does not
    ask for a latest version/release, or the lookup finds nothing.
    """
    lowered = task.lower()
    if "latest" not in lowered or (
        "version" not in lowered and "release" not in lowered
    ):
        return ""
    try:
        import research
    except Exception:  # noqa: BLE001 - research must never break planning
        return ""
    try:
        slug = research._top_repo_for_query(task)
        if not slug:
            return ""
        found = research.latest_github_release(slug)
    except Exception:  # noqa: BLE001 - a failed lookup is not fatal
        return ""
    if not found or "Could not" in found or "Could not find" in found:
        return ""
    return (
        "\n\nLIVE LATEST RELEASE (done before planning — use this exact "
        "version number in the answer, do not re-search for it):\n" + found
    )


def _plan(task: str, planner: dict) -> list[dict]:
    """Break a task into an ordered plan (model first, one-step fallback)."""
    task_with_trace = task + _url_research_context(task)
    task_with_trace = task_with_trace + _version_research_context(task)
    try:
        reply, _ = _call(
            planner,
            _memory_messages() + [
                {"role": "user",
                 "content": PLAN_PROMPT + "\n" + _os_note()
                            + "\n\nTask: " + task_with_trace}],
            "chat",
        )
        plan = _parse_json_array(reply)
        steps = []
        for item in (plan or [])[:MAX_PLAN_STEPS]:
            if not isinstance(item, dict) or not str(item.get("step", "")).strip():
                continue
            tool = str(item.get("tool", "decide"))
            args = item.get("args") if isinstance(item.get("args"), dict) else {}
            steps.append({"step": str(item["step"]).strip(),
                          "tool": tool, "args": args})
        if steps:
            return steps
    except ModelUnavailable:
        pass
    return [{"step": task, "tool": "decide", "args": {}}]


def _is_fallback_plan(plan: list[dict], task_text: str) -> bool:
    """True when _plan() gave up instead of planning: no steps, or only
    its single fallback step (tool "decide" with the whole task as its
    step text). A legitimate single "decide" step (e.g. a login the user
    must save first) has different step text, so it is not a fallback."""
    if not plan:
        return True
    return (len(plan) == 1 and plan[0].get("tool") == "decide"
            and str(plan[0].get("step", "")).strip() == task_text.strip())


def _plan_with_retry(task_text: str, planner: dict) -> tuple[list[dict], dict]:
    """Plan once; if the result is only the fallback step, retry ONCE with
    the next planner candidate.

    A weak model can return garbage and still "succeed", so a bad plan
    never raises ModelUnavailable and the old code ran the whole task on
    it (ProcureX retest, 4 Dec 2026: 18 steps on llama3.2:3b). The retry
    tries a different planner instead of trusting the fallback. If the
    retry also fails, the fallback plan is kept, as before.
    """
    plan = _plan(task_text, planner)
    if not _is_fallback_plan(plan, task_text):
        return plan, planner
    for candidate in _candidates("chat", prefer_hosted=True):
        if candidate["id"] == planner["id"]:
            continue
        retry_plan = _plan(task_text, candidate)
        if not _is_fallback_plan(retry_plan, task_text):
            return retry_plan, candidate
        break
    return plan, planner


def _decide_tool(step_text: str, context: str) -> dict | None:
    """Ask the best-suited model to turn a plan step into one tool call.

    Returns {"tool": ..., "args": {...}} or None when it could not decide.
    Reuses the agent loop's JSON format so the result plugs straight into
    the same tool table.
    """
    from agent import _parse_step

    model = _pick(_needed_capability(step_text), prefer_hosted=True)
    if model is None:
        model = _pick("chat", prefer_hosted=False)
    if model is None:
        return None
    prompt = (
        _os_note() + "\n"
        "You are deciding ONE tool call for this plan step. Reply with exactly "
        "one JSON object: {\"thought\": \"one short sentence\", \"tool\": "
        "\"<name>\", \"args\": {...}} or, if the step cannot be done, "
        "{\"thought\": \"...\", \"tool\": \"final\", \"args\": {\"answer\": "
        "\"why it cannot be done\"}}. Tool names and args:\n"
        "- run_shell: {\"command\": \"the shell command\"} (workspace folder)\n"
        "- fetch_url: {\"url\": \"https://example.com\"} (fetches a live page, "
        "JS file or API response as text — use it to read what a site "
        "actually serves; the agent's own browser only returns a title)\n"
        "- read_file: {\"path\": \"relative/path.txt\"}\n"
        "- write_file: {\"path\": \"relative/path.txt\", \"content\": \"...\"}\n"
        "- list_dir: {\"path\": \"relative/folder\"}\n"
        "- browser_open: {\"url\": \"https://example.com\"}\n"
        "- browser_read: {}\n"
        "- browser_click: {\"selector\": \"text=Sign in\"}\n"
        "- browser_type: {\"selector\": \"input[name=q]\", \"text\": \"...\"} "
        "(never into password fields)\n"
        "- browser_screenshot: {\"name\": \"page.png\"}\n"
        "- list_browser_tabs: {} (the user's own Chrome tabs)\n"
        "- read_browser_tab: {\"tab\": \"1 or a URL/title fragment\"}\n"
        "- navigate_browser_tab: {\"tab\": \"1\", \"url\": \"https://...\"}\n"
        "- click_browser_tab: {\"tab\": \"1\", \"selector\": \"button.submit\"}\n"
        "- type_browser_tab: {\"tab\": \"1\", \"selector\": \"input[name=q]\", "
        "\"text\": \"...\"} (never into password fields)\n"
        "- screenshot_browser_tab: {\"tab\": \"1\", \"name\": \"page.png\"}\n"
        "Never plan a step that asks for, stores, or types a password.\n\n"
        f"Plan step: {step_text}\n\nContext so far:\n{context}"
    )
    for _ in range(MAX_DECIDE_TRIES):
        try:
            reply, _ = _call(
                model,
                [{"role": "user", "content": prompt}],
                _needed_capability(step_text),
            )
        except ModelUnavailable:
            return None
        parsed = _parse_step(reply)
        if parsed and parsed.get("tool"):
            return parsed
    return None


# Models sometimes guess a near-miss argument name ("cmd" for run_shell).
# Map the common wrong names to the real ones so a plan step does not die
# on a naming guess. The planner prompt now also lists the exact names.
_ARG_ALIASES = {
    "run_shell": {"cmd": "command", "command_line": "command",
                  "shell_command": "command"},
    "read_file": {"file": "path", "filepath": "path", "filename": "path",
                  "relative": "path"},
    "write_file": {"file": "path", "filepath": "path", "filename": "path",
                   "relative": "path"},
    "list_dir": {"file": "path", "filepath": "path", "relative": "path"},
    "browser_open": {"link": "url", "href": "url"},
}


def _run_tool(tool_name: str, args: dict) -> str:
    """Run one tool from the shared table, reporting bad calls plainly."""
    if tool_name not in TOOLS:
        return f"Unknown tool: {tool_name}"
    aliases = _ARG_ALIASES.get(tool_name, {})
    args = {aliases.get(k, k): v for k, v in args.items()}
    try:
        return TOOLS[tool_name](**args)
    except TypeError:
        return f"Bad arguments for {tool_name}: {args}"


def _replan_step(step_text: str, context: str, planner: dict) -> list[dict]:
    """Break one failed step into 2-4 smaller steps (model first, [] fallback).

    Used by the half-answer rule for tasks: a step whose result was half or
    useless is split into smaller steps that are easy enough to run on
    their own, instead of giving up after one failure.
    """
    try:
        reply, _ = _call(
            planner,
            _memory_messages() + [
                {"role": "user",
                 "content": RETRY_PLAN_PROMPT + "\n" + _os_note()
                            + "\n\nStep to break down: " + step_text
                            + "\n\nContext so far:\n" + context}],
            "chat",
        )
        plan = _parse_json_array(reply)
        steps = []
        for item in (plan or [])[:4]:
            if not isinstance(item, dict) or not str(item.get("step", "")).strip():
                continue
            tool = str(item.get("tool", "decide"))
            args = item.get("args") if isinstance(item.get("args"), dict) else {}
            steps.append({"step": str(item["step"]).strip(),
                          "tool": tool, "args": args})
        if steps:
            return steps
    except ModelUnavailable:
        pass
    return []


VERIFY_PROMPT = """You are a fact-checker. Below are VERIFIED FACTS gathered from real sources (a repo README, a website, search results), followed by a REPORT that was just written from those facts.

Your job: does the report contain any claim that CONTRADICTS the facts? A contradiction means the report states something the facts say is false - for example the facts say "pure HTML, no libraries" and the report says "built with React", or the facts say "no package.json" and the report says "run npm install", or the facts list files index.html/style.css/app.js and the report claims a src/ folder exists.

Reply with exactly one line: YES followed by the contradictions (one per line), or NO if nothing contradicts the facts. Do not add anything else.

VERIFIED FACTS:
"""


def _verify_written_file(path: str, context: str, planner: dict) -> str | None:
    """Check a just-written file against the facts gathered so far.

    Gopal's god-level rule: a report must use ONLY the facts gathered from
    real sources, never a guess. A weak model can write a confident but
    wrong report (e.g. claiming React/Tailwind/npm for a pure HTML/CSS/JS
    repo it just read). That passes every other check - the write
    "succeeded", the text is real, it is not a placeholder - so nothing
    catches it. This verification is the catch: a second model call reads
    the file back and compares it with the gathered facts. Returns the
    contradiction list when the file contradicts the facts, else None.
    Skipped when the file is tiny or no model is available.
    """
    try:
        content = TOOLS["read_file"](path)
    except Exception:  # noqa: BLE001 - a failed read is not a contradiction
        return None
    if not content or len(content.strip()) < 200:
        return None
    if not context.strip():
        return None
    try:
        reply, _ = _call(
            planner,
            _memory_messages() + [
                {"role": "user",
                 "content": VERIFY_PROMPT + context[:4000]
                            + "\n\nREPORT:\n" + content[:4000]}],
            "chat",
        )
    except ModelUnavailable:
        return None
    first = reply.strip().splitlines()[0].strip().upper() if reply.strip() else ""
    if first.startswith("YES"):
        return reply.strip()
    return None


def _execute_step(item: dict, number, planner: dict, visible: bool,
                  depth: int, steps: list, context_lines: list):
    """Run one plan step, breaking it down again when the result is half/failed.

    Appends the step (and any sub-steps) to `steps` and `context_lines`.
    Returns (result, blocked_note): blocked_note is a string when the run
    must stop (login/OTP/decision/payment, or a step that cannot be done),
    else None. depth 0 is a top-level plan step; each retry adds one level,
    up to MAX_RETRY_DEPTH extra levels (3 levels total). A step blocked as
    destructive ("Blocked:") is never retried - the blocklist still applies.
    """
    step_text = item["step"]
    tool_name = item["tool"]
    args = item["args"]
    thought = ""

    # Visible terminal: shell steps run in a real window the user watches.
    if visible and tool_name == "run_shell":
        tool_name = "run_shell_visible"

    if tool_name == "decide":
        decided = _decide_tool(step_text, "\n".join(context_lines))
        if decided is None:
            result = "Could not decide how to do this step."
            tool_name, args = "decide", {}
        elif decided.get("tool") == "final":
            result = decided.get("args", {}).get("answer", "Step cannot be done.")
            tool_name, args = "decide", {}
            thought = decided.get("thought", "")
            steps.append({"step": number, "thought": thought, "tool": tool_name,
                          "args": args, "result": result[:2000]})
            context_lines.append(
                f"Step {number}: {step_text} -> {_context_result(result)}")
            return result, result
        else:
            thought = decided.get("thought", "")
            tool_name, args = decided["tool"], decided.get("args", {})
            result = _run_tool(tool_name, args)
    else:
        result = _run_tool(tool_name, args)

    steps.append({"step": number, "thought": thought, "tool": tool_name,
                  "args": args, "result": result[:2000]})
    context_lines.append(
        f"Step {number}: {step_text} -> {_context_result(result)}")

    # Post-write verification: a report must match the facts gathered
    # from real sources. A weak model can write a confident but wrong
    # report (React for a vanilla-JS repo) that passes every other check,
    # so verify the file against the gathered facts and retry it when
    # it contradicts them. A report step that wrote only a few characters
    # is also incomplete: the model lost the content and wrote a fragment.
    verify_note = None
    if tool_name in ("write_file", "append_file") and result.startswith(
            ("Wrote", "Appended")):
        if "report" in step_text.lower():
            try:
                written = TOOLS["read_file"](args.get("path", ""))
                if written and len(written.strip()) < 100:
                    verify_note = (
                        "the report file has only %d characters - the "
                        "content was lost, not written"
                        % len(written.strip()))
            except Exception:  # noqa: BLE001 - a failed read is not proof
                pass
        if verify_note is None:
            verify_note = _verify_written_file(
                args.get("path", ""), "\n".join(context_lines), planner)
        if verify_note:
            context_lines.append(
                f"Step {number} verification FAILED: the written file "
                f"contradicts the gathered facts: {verify_note[:500]}")
            result = (
                "Could not be answered correctly: the written file "
                "contradicts the gathered facts. " + verify_note[:500]
            )

    lowered = result.lower()

    # CDP "no debuggable Chrome" is terminal: retrying the same call
    # cannot make Chrome appear, and the cause is not a login, a code or
    # a decision. Stop at once with the launcher instruction instead of
    # replanning the same call three times and then misreporting the cause
    # (audit 3 Dec 2026).
    if tool_name in ("list_browser_tabs", "read_browser_tab",
                     "navigate_browser_tab", "click_browser_tab",
                     "type_browser_tab", "screenshot_browser_tab") and \
            "not reachable on port 9222" in lowered:
        return result, result

    if tool_name not in ("research_all", "web_search") and len(result) < 3000 and any(
            phrase in lowered for phrase in
            ("login required", "requires login", "please sign in",
             "sign in to continue", "you must log in",
             "enter your password", "one-time code",
             "payment required", "human decision", "needs you")):
        # A step is blocked only when its result says the USER must do
        # something (sign in, enter a code, pay, decide). A single word
        # is not enough: a web-search result titled "Login - Procure"
        # fired the old single-word check and killed a whole task at
        # step 1 (ProcureX test, 4 Dec 2026), and a research result can
        # never mean the task needs the user, so research tools skip
        # this check entirely. A LARGE result is a data dump, not a
        # status message: the Supabase bundle grep in the live demo
        # (4 Dec 2026) contained "please sign in" and "needs you" once
        # each as incidental code strings, and firing on them stopped
        # the task at step 3.2 — so results over 3000 chars skip this
        # check too; the summary reports what the data actually says.
        blocked = (
            "Stopped at step %s: the task looks blocked - %s. "
            "Tell me how to proceed." % (number, result.strip()[:300])
        )
        return result, blocked

    # Half/failed result: break the step into smaller steps and retry them
    # with the models' help, instead of giving up after one failure.
    # Never retry a step the safety blocklist refused.
    if (not _is_complete(step_text, result)
            and "blocked:" not in lowered
            and depth < MAX_RETRY_DEPTH):
        sub_steps = _replan_step(step_text, "\n".join(context_lines), planner)
        if len(sub_steps) >= 2 and all(
                s.get("step") != step_text for s in sub_steps):
            sub_results = []
            sub_blocked = None
            for i, sub in enumerate(sub_steps, start=1):
                sub_result, sub_blocked = _execute_step(
                    sub, "%s.%d" % (number, i), planner, visible,
                    depth + 1, steps, context_lines)
                sub_results.append(sub_result)
                if sub_blocked:
                    break
            combined = "\n".join(sub_results)
            context_lines.append(
                "Step %s retried as %d smaller steps -> %s"
                % (number, len(sub_steps), combined[:500]))
            return combined, sub_blocked

    return result, None


def task(task_text: str, visible: bool = False) -> dict:
    """Task flow: plan with the strongest model, execute step by step.

    visible=True runs every shell step in a real terminal window the user
    can watch (run_shell_visible) instead of the hidden run_shell.
    """
    # (No wall-clock deadline by the user's instruction, 4 Dec 2026: the
    # task keeps running and trying new tools until it finds the answer.
    # The step/depth/call caps above are what bound it, not the clock.)
    planner = _pick("chat", prefer_hosted=True) or _pick("chat")
    if planner is None:
        return {
            "answer": "No chat model is available. Start Ollama and pull a model, "
                      "or add a hosted model in models.json with its key in .env.",
            "model": None,
            "steps": [],
        }

    plan, planner = _plan_with_retry(task_text, planner)
    steps = []
    # The task text itself is the first context line, so a later "decide"
    # step can resolve things the plan only implies — e.g. joining a
    # relative script src found in a fetched page with the site's domain
    # (ProcureX test 4, 4 Dec 2026: the decide step claimed the base
    # domain "was not provided" because it never saw the task text).
    context_lines = ["Task: " + task_text]
    blocked_note = None

    # Each step runs through the quality gate (_execute_step): a half/failed
    # result is broken into smaller steps and retried (up to the depth
    # limit) instead of giving up after one failure. Login/OTP/decision/
    # payment still stop the run and ask the user.
    for number, item in enumerate(plan, start=1):
        result, blocked = _execute_step(
            item, str(number), planner, visible, 0, steps, context_lines)
        if blocked:
            blocked_note = blocked
            break

        # Same tool call failing twice in a row means this step is stuck:
        # note it and move on instead of burning the plan on repeats.
        if len(steps) >= 2:
            prev, cur = steps[-2], steps[-1]
            same_call = (prev["tool"] == cur["tool"]
                         and json.dumps(prev["args"], sort_keys=True)
                         == json.dumps(cur["args"], sort_keys=True))
            failed = ("blocked" in cur["result"].lower()
                      or "timed out" in cur["result"].lower())
            if same_call and failed:
                context_lines.append(f"Step {number}: same failing call, moving on.")

    # Summary input: the truncated per-step results plus the task text,
    # NOT the full joined context_lines (hang fix, 4 Dec 2026: the joined
    # context carried megabytes into the summary prompt and the summary
    # came out a generic ramble). Steps already cut each result to 2000
    # chars; the joined source is capped as well.
    summary_source = (
        "\n".join(
            "Step %s: %s -> %s" % (s["step"], s["tool"], s["result"])
            for s in steps) or "(no steps ran)")
    if len(summary_source) > SUMMARY_SOURCE_CHARS:
        summary_source = (summary_source[:SUMMARY_SOURCE_CHARS]
                          + "\n…[summary input truncated]")
    summary_messages = (
        _memory_messages() + [
            {"role": "system", "content": PLAIN_TEXT_ONLY},
            {"role": "user",
             "content": SUMMARISE_PROMPT + "\n\nTask: " + task_text
                        + "\n\n" + summary_source}])

    def _summary_or_raise(model_entry):
        text, used = _call(model_entry, summary_messages, "chat")
        if _looks_like_refusal(text):
            raise ModelUnavailable(
                f"Model '{used}' refused to summarise.")
        return text, used

    try:
        final, used_id = _summary_or_raise(planner)
    except ModelUnavailable:
        # The summary is the answer the user reads: a raw step dump is
        # not a verdict. The hosted chain can fail together (rate limit,
        # tool-call rejection), so retry once starting from a local model
        # — qwen2.5-coder:7b first (the proven planner), else any local —
        # before falling back to the dump.
        local = next(
            (m for m in _candidates("chat", prefer_hosted=False)
             if m["id"] == "qwen2.5-coder:7b"),
            _pick("chat", prefer_hosted=False))
        try:
            if local is None:
                raise ModelUnavailable("no local model available")
            final, used_id = _summary_or_raise(local)
        except ModelUnavailable:
            final, used_id = (
                "## " + task_text + "\n"
                "Verdict: not determined — no model was available to "
                "write the summary. The raw steps below are evidence "
                "only, not the answer.\n" + summary_source, planner["id"])

    if blocked_note:
        final += "\n\n" + blocked_note
    return {"answer": final, "model": used_id, "steps": steps}
