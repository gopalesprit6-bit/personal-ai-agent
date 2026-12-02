"""The agent's tools: shell commands and file work inside one workspace folder.

Every tool action is appended to logs/tool-actions.log so the user can see
exactly what the agent did. A blocklist stops obviously destructive commands.
Nothing here ever touches files outside the workspace folder.
"""

import subprocess
from datetime import datetime
from pathlib import Path

PROJECT_DIR = Path(__file__).resolve().parent.parent
WORKSPACE = PROJECT_DIR / "workspace"
LOG_PATH = PROJECT_DIR / "logs" / "tool-actions.log"

# Substrings that mark a shell command as too dangerous to run. Checked
# case-insensitively against the whole command before it runs.
BLOCKED_COMMANDS = (
    "rm -rf", "rm -r /", "rmdir /s", "del /s", "del /f", "format ",
    "mkfs", "dd if=", "dd of=/dev", "shutdown", "reboot", "poweroff",
    "halt", "init 0", "init 6", ":(){", "fork bomb", "> /dev/sda",
    "chmod -r 777 /", "chown -r", "| sh", "| bash", "curl|sh", "wget|sh",
    "sudo rm", "sudo dd", "kill -9 -1", "taskkill /f /im", "reg delete",
    "rm -rf /", "rm -rf ~", "rm -rf *",
)


def _log(action: str, detail: str) -> None:
    LOG_PATH.parent.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    with LOG_PATH.open("a", encoding="utf-8") as handle:
        handle.write(f"[{stamp}] {action}: {detail}\n")


def _safe_path(relative: str) -> Path:
    """Resolve a workspace-relative path, refusing anything that escapes it."""
    target = (WORKSPACE / relative).resolve()
    if target != WORKSPACE and WORKSPACE not in target.parents:
        raise ValueError(f"Path escapes the workspace folder: {relative}")
    return target


def run_shell(command: str, timeout: int = 30) -> str:
    """Run a shell command with the workspace as its working directory."""
    lowered = command.lower()
    for blocked in BLOCKED_COMMANDS:
        if blocked in lowered:
            _log("run_shell BLOCKED", command)
            return f"Blocked: this command looks destructive ({blocked!r})."
    try:
        result = subprocess.run(
            command, shell=True, cwd=WORKSPACE, capture_output=True,
            text=True, timeout=timeout,
        )
        output = (result.stdout + result.stderr).strip()
        _log("run_shell", f"{command} -> exit {result.returncode}")
        return output or f"(command finished, exit code {result.returncode})"
    except subprocess.TimeoutExpired:
        _log("run_shell TIMEOUT", command)
        return f"Timed out after {timeout} seconds."
    except Exception as error:  # noqa: BLE001 - report any launch failure plainly
        return f"Could not run the command: {error}"


def read_file(path: str) -> str:
    """Return a file's contents (workspace only)."""
    try:
        target = _safe_path(path)
        content = target.read_text(encoding="utf-8")
        _log("read_file", path)
        return content
    except FileNotFoundError:
        return f"No such file in the workspace: {path}"
    except ValueError as error:
        return str(error)
    except Exception as error:  # noqa: BLE001 - report any read failure plainly
        return f"Could not read the file: {error}"


def write_file(path: str, content: str) -> str:
    """Write (or overwrite) a file in the workspace, creating folders as needed."""
    try:
        target = _safe_path(path)
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(content, encoding="utf-8")
        _log("write_file", f"{path} ({len(content)} characters)")
        return f"Wrote {len(content)} characters to {path}."
    except ValueError as error:
        return str(error)
    except Exception as error:  # noqa: BLE001 - report any write failure plainly
        return f"Could not write the file: {error}"


def list_dir(path: str = ".") -> str:
    """List a folder inside the workspace (default: the workspace itself)."""
    try:
        target = _safe_path(path)
        if not target.is_dir():
            return f"Not a folder in the workspace: {path}"
        names = sorted(p.name + ("/" if p.is_dir() else "") for p in target.iterdir())
        _log("list_dir", path)
        return "\n".join(names) if names else "(empty folder)"
    except ValueError as error:
        return str(error)
    except Exception as error:  # noqa: BLE001 - report any listing failure plainly
        return f"Could not list the folder: {error}"


# The tools the agent loop may call, keyed by the name the model uses.
TOOLS = {
    "run_shell": run_shell,
    "run_shell_visible": lambda command, timeout=120: _visible(command, timeout),
    "vault_login": lambda site: _vault_login(site),
    "read_file": read_file,
    "write_file": write_file,
    "list_dir": list_dir,
    "browser_open": lambda url: _browser("open_url", url=url),
    "browser_read": lambda: _browser("read_page"),
    "browser_click": lambda selector: _browser("click", selector=selector),
    "browser_type": lambda selector, text: _browser("type_text", selector=selector, text=text),
    "browser_screenshot": lambda name="screenshot.png": _browser("screenshot", name=name),
}


def _visible(command: str, timeout: int = 120) -> str:
    """Run a command in a real visible terminal window (see visible_terminal).
    Imported lazily so tools.py stays importable on its own."""
    import visible_terminal

    return visible_terminal.run_shell_visible(command, timeout=timeout)


def _vault_login(site: str) -> str:
    """Log in with a saved vault credential (see browser_tools.vault_login)."""
    import browser_tools

    return browser_tools.vault_login(site)


def _browser(function: str, **kwargs):
    """Call a browser tool. Imported lazily: browser_tools imports this module,
    so a top-level import here would be circular."""
    import browser_tools

    return getattr(browser_tools, function)(**kwargs)


TOOL_HELP = """You have eleven tools. Reply with exactly one JSON object per step:
{"thought": "one short sentence", "tool": "<name>", "args": {...}}
or, when you are done, {"thought": "...", "tool": "final", "args": {"answer": "your reply"}}.
Tool names and their args:
- run_shell: {"command": "the shell command"} (runs inside the workspace folder, hidden)
- run_shell_visible: {"command": "the shell command"} (runs in a REAL visible terminal window the user can watch, and returns the same output)
- vault_login: {"site": "the saved login name"} (logs in with a credential saved in the vault - the ONLY way to log in)
- read_file: {"path": "relative/path.txt"}
- write_file: {"path": "relative/path.txt", "content": "file contents"}
- list_dir: {"path": "relative/folder"} ("." for the workspace itself)
- browser_open: {"url": "https://example.com"}
- browser_read: {} (returns the text of the current page)
- browser_click: {"selector": "text=Sign in"} (CSS selector or Playwright text= selector)
- browser_type: {"selector": "input[name=q]", "text": "what to type"} (never into password fields)
- browser_screenshot: {"name": "page.png"} (saved into the workspace folder)
Never run destructive commands. Keep files inside the workspace folder.
Logins: to log in to a website, use vault_login with the site name - it only works for logins already saved in the vault. If no login is saved for that site, stop and tell the user to save it in the Saved Logins section. Never ask for, store, or type a password yourself, and never type into a password field.
Visible terminal: use run_shell_visible (not run_shell) when the user asks to see the command run in the terminal, or when the task says "visible", "show me", or "on the terminal"."""
