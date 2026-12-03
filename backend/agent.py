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
from registry import find_model
from style import ANSWER_STYLE
from tools import TOOL_HELP, TOOLS

MAX_STEPS = 25
# Stop rather than spin: the same tool call failing this many times in a row
# means the approach is not working.
MAX_SAME_FAILURES = 3

SYSTEM_PROMPT = (
    "You are a helpful personal agent running on the user's own machine. "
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
    "way.\n" + TOOL_HELP + "\n\n" + ANSWER_STYLE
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
    model = find_model("agent", prefer_local=False) or find_model("chat")
    if model is None:
        return {
            "answer": "No chat model is available. Start Ollama and pull a model, "
                      "or add a hosted model in models.json with its key in .env.",
            "model": None,
            "steps": [],
        }

    steps = []
    system_prompt = SYSTEM_PROMPT
    memory_block = agent_memory.system_block()
    if memory_block:
        system_prompt = SYSTEM_PROMPT + "\n\n" + memory_block
    history = [{"role": "system", "content": system_prompt},
               {"role": "user", "content": task}]

    for step_number in range(1, MAX_STEPS + 1):
        try:
            from providers import chat
            reply = chat(model, history)
        except ModelUnavailable as error:
            return {"answer": str(error), "model": model["id"], "steps": steps}

        step = _parse_step(reply)
        if step is None or step.get("tool") == "final":
            answer = step.get("args", {}).get("answer", reply) if step else reply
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
        from providers import chat
        answer = chat(model, history)
    except ModelUnavailable as error:
        answer = str(error)
    return {"answer": answer, "model": model["id"], "steps": steps}
