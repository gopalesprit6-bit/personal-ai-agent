"""Team mode: split a task into 2-5 sub-tasks, run them in parallel on
capability-matched models, then have one model merge the parts into a single
final answer. The user sees which model did which part.
"""

import asyncio
import json

from providers import ModelUnavailable, chat_text
from registry import find_model
from router import needed_capability
from style import ANSWER_STYLE, STYLE_SHORT

SPLIT_PROMPT = """Split the task below into 2 to 5 self-contained sub-tasks that can
be worked on independently. Reply with ONLY a JSON array of strings, nothing else.
Example: ["Research X", "Draft the outline", "Write the conclusion"]"""


def _heuristic_split(task: str) -> list[str]:
    """Fallback split when no model is available to do the splitting."""
    lines = [line.strip(" -•\t") for line in task.splitlines() if line.strip()]
    if len(lines) >= 2:
        return lines[:5]
    sentences = [s.strip() for s in task.replace("?", ".").split(".") if s.strip()]
    if len(sentences) >= 2:
        return sentences[:5]
    words = task.split()
    half = max(1, len(words) // 2)
    return [" ".join(words[:half]), " ".join(words[half:])]


def _split_task(task: str, splitter: dict) -> list[str]:
    try:
        reply = chat_text(splitter, f"{SPLIT_PROMPT}\n\nTask: {task}")
        start = reply.find("[")
        end = reply.rfind("]")
        if start != -1 and end != -1:
            parts = json.loads(reply[start:end + 1])
            parts = [str(p).strip() for p in parts if str(p).strip()]
            if 2 <= len(parts) <= 5:
                return parts
    except (ModelUnavailable, ValueError):
        pass
    return _heuristic_split(task)


def _run_part(model: dict, subtask: str) -> str:
    try:
        return chat_text(model, subtask, system=STYLE_SHORT)
    except ModelUnavailable as error:
        return f"(Could not run this part: {error})"


async def _run_parts_async(parts: list[dict]) -> list[str]:
    loop = asyncio.get_running_loop()
    jobs = [
        loop.run_in_executor(None, _run_part, part["model"], part["subtask"])
        for part in parts
    ]
    return await asyncio.gather(*jobs)


def run(task: str) -> dict:
    """Run a team task. Returns the merged answer plus the per-part results."""
    splitter = find_model("chat")
    if splitter is None:
        return {
            "answer": "No chat model is available. Start Ollama and pull a model, "
                      "or add a hosted model in models.json with its key in .env.",
            "model": None,
            "parts": [],
        }

    subtasks = _split_task(task, splitter)

    parts = []
    for subtask in subtasks:
        capability = needed_capability(subtask)
        model = find_model(capability) or splitter
        parts.append({"subtask": subtask, "model": model})

    results = asyncio.run(_run_parts_async(parts))

    done_parts = []
    for part, result in zip(parts, results):
        done_parts.append({
            "subtask": part["subtask"],
            "model": part["model"]["id"],
            "result": result,
        })

    merge_prompt = (
        "Merge these separately produced parts into one complete, coherent "
        "final answer. Do not leave anything out, and do not add new facts. "
        "If the task asked for a brief answer, keep the merged answer short "
        "— do not let the parts inflate it.\n\n"
        + "\n\n".join(
            f"Part ({p['model']}): {p['subtask']}\n{p['result']}"
            for p in done_parts
        )
    )
    try:
        final = chat_text(splitter, merge_prompt, system=ANSWER_STYLE)
    except ModelUnavailable as error:
        final = "\n\n".join(
            f"## {p['subtask']} ({p['model']})\n{p['result']}" for p in done_parts
        ) + f"\n\n(Merge step failed: {error})"

    return {"answer": final, "model": splitter["id"], "parts": done_parts}
