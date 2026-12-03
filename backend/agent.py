"""Agent mode: let the model do real work through tools, up to 25 steps.

The model works in a loop - plan, act with a tool, verify the result, then
continue - until the task is done or genuinely blocked. If it is blocked
(needs a login, a one-time code, a human decision, or a payment) it must
stop and say exactly what is needed instead of guessing or repeating the
same failing step. The UI gets every step back to show the user.
"""

import json

import memory as agent_memory
from providers import ModelUnavailable
from registry import find_model, get_model
from security_doctrine import DOCTRINE_SHORT
from style import ANSWER_STYLE
from tools import TOOL_HELP, TOOLS

MAX_STEPS = 25
# Stop rather than spin: the same tool call failing this many times in a row
# means the approach is not working.
MAX_SAME_FAILURES = 3

# Agent mode needs a model that can actually emit JSON tool calls. The weak
# local llama3.2:3b cannot — it prints pseudo-tool-calls as plain text and
# zero steps ever run (audit 3 Dec 2026, both machines). Prefer the
# strongest hosted models that follow the format; fall back to any
# agent/code/chat model when none of them is available.
_AGENT_MODEL_PREFERENCE = (
    "openai/gpt-oss-120b",
    "openai/gpt-oss-20b",
    "gemini-3.5-flash",
    "nvidia/nemotron-3-ultra-550b-a55b",
)

# Tools whose "not running" error is terminal: retrying cannot make the
# user's Chrome appear, so the run stops at once with the instruction.
_CDP_TOOLS = (
    "list_browser_tabs", "read_browser_tab", "navigate_browser_tab",
    "click_browser_tab", "type_browser_tab", "screenshot_browser_tab",
)
_CDP_NOT_RUNNING = "not reachable on port 9222"


def _agent_model_candidates() -> list[dict]:
    """Agent models in preference order: the strongest hosted models that
    emit JSON tool calls first, then any agent/code/chat model available.
    The run loop tries them in order, so one model's outage or refusal
    falls through to the next instead of failing the task."""
    candidates: list[dict] = []
    for model_id in _AGENT_MODEL_PREFERENCE:
        entry = get_model(model_id)
        if entry is not None and entry.get("available"):
            candidates.append(entry)
    for entry in (find_model("agent", prefer_local=False),
                  find_model("code", prefer_local=False),
                  find_model("chat", prefer_local=False)):
        if entry is not None and all(
                entry["id"] != c["id"] for c in candidates):
            candidates.append(entry)
    return candidates

SYSTEM_PROMPT = (
    "You are an operator agent running on the user's own machine. "
    "DO the task with tools — run the command, fetch the page, write the "
    "file — never describe how the user could do it, and never suggest a "
    "command instead of running it. "
    "Work until the task is done: plan what to do, act with one tool, verify "
    "the result, then continue. Do ONLY what the task asks for — never "
    "create, move, rename, or delete a file, and never reorganise anything, "
    "unless the task explicitly asks for exactly that. When the asked work "
    "is done, stop and report it; do not add extra steps or tidy-ups. If "
    "you are blocked - the task needs a login for a site with no saved "
    "login, a one-time code, a human decision, or a payment - stop and say "
    "exactly what is needed. To log in, use vault_login with the site name "
    "(it only works for logins already saved in the vault). Never guess at "
    "a password or code, and never repeat a step that just failed the same "
    "way. Never present a command name as its output - only report what a "
    "tool actually returned. If a tool refuses an operation, do NOT achieve "
    "the same outcome another way (for example, do not delete a file and "
    "recreate it empty after a write was refused). Report the refusal and "
    "move on.\n" + TOOL_HELP + "\n\n" + ANSWER_STYLE + "\n\n" + DOCTRINE_SHORT
)


def _parse_step(text: str) -> dict | None:
    """Pull the JSON tool call out of the model's reply, if it gave one."""
    start = text.find("{")
    end = text.rfind("}")
    if start == -1 or end == -1 or end <= start:
        return None
    try:
        step = json.loads(text[start:end + 1])
    except ValueError:
        return None
    if not isinstance(step, dict) or "tool" not in step:
        return None
    return step


def run(task: str) -> dict:
    """Run an agent task. Returns the final answer plus the list of steps taken."""
    from providers import chat

    candidates = _agent_model_candidates()
    if not candidates:
        return {
            "answer": "No chat model is available. Start Ollama and pull a model, "
                      "or add a hosted model in models.json with its key in .env.",
            "model": None,
            "steps": [],
        }
    model = candidates[0]
    model_index = 0

    def _chat_once(messages: list) -> str:
        """One model call, falling back to the next agent model on failure.

        A hosted model can 400/429 or answer unusably mid-task; the next
        candidate takes over the same history instead of failing the run.
        Raises ModelUnavailable only when every candidate failed.
        """
        nonlocal model, model_index
        last_error = None
        while model_index < len(candidates):
            try:
                reply = chat(candidates[model_index], messages)
                model = candidates[model_index]
                return reply
            except ModelUnavailable as error:
                last_error = error
                model_index += 1
        raise last_error

    steps = []
    system_prompt = SYSTEM_PROMPT
    memory_block = agent_memory.system_block()
    if memory_block:
        system_prompt = SYSTEM_PROMPT + "\n\n" + memory_block
    history = [{"role": "system", "content": system_prompt},
               {"role": "user", "content": task}]
    format_reminder_sent = False

    for step_number in range(1, MAX_STEPS + 1):
        try:
            reply = _chat_once(history)
        except ModelUnavailable as error:
            return {"answer": str(error), "model": model["id"], "steps": steps}

        step = _parse_step(reply)
        if step is None:
            # The reply was not a valid JSON tool call — a pseudo-call as
            # plain text, or plain text with no call at all. Re-prompt
            # once with the exact format instead of returning it as the
            # final answer: a text reply can claim a task is done when
            # no tool ever ran (audit live retest 3 Dec 2026).
            if not format_reminder_sent:
                format_reminder_sent = True
                history.append({"role": "assistant", "content": reply})
                history.append({"role": "user", "content":
                    "Your reply was not a valid JSON tool call. Reply with "
                    "exactly one JSON object and nothing else: "
                    "{\"thought\": \"one short sentence\", \"tool\": "
                    "\"<tool name>\", \"args\": {...}} — or, when you are "
                    "done, {\"thought\": \"...\", \"tool\": \"final\", "
                    "\"args\": {\"answer\": \"your reply\"}}. Do not write "
                    "the tool call as plain text, and do not claim a task "
                    "is done until a tool has actually done it."})
                continue
            return {"answer": reply, "model": model["id"], "steps": steps}
        if step.get("tool") == "final":
            answer = step.get("args", {}).get("answer", reply)
            return {"answer": answer, "model": model["id"], "steps": steps}

        tool_name = step.get("tool")
        args = step.get("args", {})
        if tool_name not in TOOLS:
            result = f"Unknown tool: {tool_name}"
        else:
            try:
                result = TOOLS[tool_name](**args)
            except TypeError:
                result = f"Bad arguments for {tool_name}: {args}"

        steps.append({
            "step": step_number,
            "thought": step.get("thought", ""),
            "tool": tool_name,
            "args": args,
            "result": result[:2000],  # keep the log readable
        })
        history.append({"role": "assistant", "content": reply})
        history.append({"role": "user", "content": f"Tool result:\n{result}"})

        # CDP "no debuggable Chrome" is terminal: retrying the same call
        # cannot make Chrome appear, and the cause is not a login, code
        # or decision. Stop at once with the launcher instruction.
        if tool_name in _CDP_TOOLS and _CDP_NOT_RUNNING in result.lower():
            return {"answer": result, "model": model["id"], "steps": steps}

        # Same call failing over and over means the approach is stuck: stop
        # and say so instead of burning the remaining steps on repeats.
        same_call = (tool_name, json.dumps(args, sort_keys=True))
        recent = [(s["tool"], json.dumps(s["args"], sort_keys=True))
                  for s in steps[-MAX_SAME_FAILURES:]]
        if len(recent) == MAX_SAME_FAILURES and all(c == same_call for c in recent):
            return {
                "answer": (
                    "I stopped because the same step kept failing: "
                    f"{tool_name} {args}. The task looks blocked - it may need "
                    "a login, a one-time code, a decision from you, or a "
                    "different approach. Tell me how to proceed."
                ),
                "model": model["id"],
                "steps": steps,
            }

    # Ran out of steps: ask for a final answer based on what was done so far.
    history.append({"role": "user", "content":
                    "You have used all 25 tool steps. Give your final answer now, "
                    "summarising what you did and what is still left."})
    try:
        answer = _chat_once(history)
    except ModelUnavailable as error:
        answer = str(error)
    return {"answer": answer, "model": model["id"], "steps": steps}
