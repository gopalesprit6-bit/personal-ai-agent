"""Visible terminal: run a shell command in a REAL window the user can watch.

The user asked for this directly: when he gives the agent a task on Kali,
it should open HIS Kali terminal, do the task there, and he should be able
to see everything being typed and what result came, on the terminal - and
then the AI chat should also give a systematic result.

How it works: the command is written into a small runner script in the
workspace, and a real terminal window is opened to run that script. The
script tees its output to a log file AND the terminal stays open (hold /
-NoExit) so the user can read the result. The agent polls the same log
file for a "__VISIBLE_DONE__" marker, reads it back, and returns it as
the tool result - so the chat's systematic answer is built from exactly
what the user saw on screen.

Platforms:
- Linux (Kali / WSL2): xfce4-terminal on the xrdp display. The display and
  authority file default to DISPLAY=:10 and XAUTHORITY=/home/kali/.Xauthority
  (the xrdp session) and can be overridden with VISIBLE_DISPLAY and
  VISIBLE_XAUTHORITY. Falls back to xterm, then gnome-terminal, and says
  so plainly when no terminal emulator is installed.
- Windows: a visible PowerShell window (Start-Process, -NoExit) that runs
  the command and tees it to the log file. The window stays open.

The hidden run_shell in tools.py is unchanged and stays the default for
background work. run_shell_visible is an extra tool, used only when the
user asks for the visible terminal (UI toggle, or a task that says so).
"""

import os
import platform
import subprocess
import time
from pathlib import Path

PROJECT_DIR = Path(__file__).resolve().parent.parent
WORKSPACE = PROJECT_DIR / "workspace"

DONE_MARKER = "__VISIBLE_DONE__"

# How long to wait for the command to finish (the window itself stays open
# afterwards, so the user can keep looking at the result).
DEFAULT_TIMEOUT = 120
POLL_SECONDS = 0.5

# Fail-fast window: how long to wait for the terminal to write its FIRST
# log output. On a working display the runner script writes its header
# within a second or two; if nothing appears in 10 s the display is
# unusable and the run ends there instead of burning the full 120 s
# wait (4 Dec 2026: two visible steps each burned the full wait).
FIRST_LOG_SECS = 10


def _script_and_log() -> tuple[Path, Path]:
    """Per-run runner-script and log paths (unique suffix), so two
    concurrent visible runs can never clobber each other's script/log
    (the old fixed paths were overwritten by every visible run)."""
    suffix = "%d" % time.time_ns()
    system = platform.system()
    if system == "Windows":
        script = WORKSPACE / f".visible-run-{suffix}.ps1"
    else:
        script = WORKSPACE / f".visible-run-{suffix}.sh"
    log = PROJECT_DIR / "logs" / f"visible-terminal-{suffix}.log"
    return script, log


def build_launch(command: str) -> dict:
    """Build the visible-terminal launch for this machine.

    Pure function (no side effects) so tests can check the exact launch
    command for Kali and for Windows without opening any window.
    Returns {"system", "argv", "script", "log", "note"}.
    """
    script, log = _script_and_log()
    system = platform.system()
    if system == "Windows":
        # PowerShell script: run the command, tee to the log, mark done.
        script_text = (
            "$ErrorActionPreference = 'Continue'\n"
            f"Set-Location -LiteralPath '{WORKSPACE}'\n"
            f"& {{ {command} }} 2>&1 | Tee-Object -FilePath '{log}'\n"
            f"Add-Content -LiteralPath '{log}' -Value '{DONE_MARKER}'\n"
        )
        argv = [
            "powershell", "-NoExit", "-NoProfile",
            "-ExecutionPolicy", "Bypass",
            "-File", str(script),
        ]
        return {"system": "Windows", "argv": argv, "script": script,
                "log": log, "script_text": script_text,
                "note": "Visible PowerShell window; stays open (-NoExit)."}
    # Linux (Kali / WSL2): xfce4-terminal on the xrdp display.
    display = os.environ.get("VISIBLE_DISPLAY", ":10")
    xauth = os.environ.get("VISIBLE_XAUTHORITY", "/home/kali/.Xauthority")
    script_text = (
        "#!/bin/bash\n"
        f"cd {WORKSPACE}\n"
        "# Tools like cowsay live in /usr/games, which a non-login shell\n"
        "# does not have on PATH — add the tool directories first.\n"
        "export PATH=\"$PATH:/usr/games:/usr/local/games:/usr/sbin:/sbin\"\n"
        "echo \"========== Visible terminal — command output below ==========\"\n"
        f"echo '$ {command.replace(chr(39), chr(39) + chr(92) + chr(39) + chr(39))}'\n"
        f"{{ {command}; }} 2>&1 | tee {log}\n"
        f"echo {DONE_MARKER} >> {log}\n"
        "echo\n"
        "echo \"---------- Done. Press Enter to close this window. ----------\"\n"
        "read -r\n"
    )
    env = {"DISPLAY": display, "XAUTHORITY": xauth}
    # Kali 2026.2's xfce desktop ships qterminal, NOT xfce4-terminal
    # (and no xterm/gnome-terminal). Try each emulator in order and use
    # the first one actually installed on PATH. The runner script itself
    # ends with a `read`, so the window stays open after the command
    # finishes — the launch is just `bash <script>`, with no nested
    # quoting for the terminal to mangle (an earlier `bash -c '...; read
    # -p ...'` form left users staring at a bare "Press Enter to close"
    # prompt with no command output visible).
    import shutil

    for term in ("xfce4-terminal", "xterm", "gnome-terminal",
                 "qterminal", "x-terminal-emulator"):
        if shutil.which(term) is None:
            continue
        if term == "xfce4-terminal":
            argv = [term, "--hold", "-e", f"bash {script}"]
        elif term == "xterm":
            argv = [term, "-hold", "-e", f"bash {script}"]
        elif term == "qterminal":
            argv = [term, "-e", f"bash {script}"]
        elif term == "x-terminal-emulator":
            argv = [term, "-e", f"bash {script}"]
        else:
            argv = [term, "--", "bash", str(script)]
        return {"system": "Linux", "argv": argv, "script": script,
                "log": log, "script_text": script_text, "env": env,
                "note": f"Visible {term} window on DISPLAY={display}; "
                        "stays open after the command finishes."}
    return {"system": "Linux", "argv": [], "script": script, "log": log,
            "script_text": script_text, "env": env,
            "note": "No terminal emulator found (looked for "
                    "xfce4-terminal, xterm, gnome-terminal, qterminal, "
                    "x-terminal-emulator)."}


def _terminal_available(argv: list[str]) -> bool:
    """True when the chosen terminal emulator exists on this machine."""
    if not argv:
        return False
    import shutil

    return shutil.which(argv[0]) is not None


def run_shell_visible(command: str, timeout: int = DEFAULT_TIMEOUT) -> str:
    """Run a command in a visible terminal window and return its output.

    Opens the window, waits (up to `timeout` seconds) for the command to
    finish by watching the log file for the done marker, then returns the
    log contents. The window itself is left open so the user can see the
    result for as long as they like.
    """
    # Same placeholder rule as tools.run_shell: a command with an
    # unfilled {{placeholder}} must never run (see tools.py).
    if "{{" in command and "}}" in command:
        return ("Blocked: this command contains a placeholder like "
                "{{anon_key}} — a value was left unfilled. Use the real "
                "value from an earlier step instead of the placeholder, "
                "then run the command again.")
    launch = build_launch(command)
    script, log = launch["script"], launch["log"]
    WORKSPACE.mkdir(parents=True, exist_ok=True)
    log.parent.mkdir(parents=True, exist_ok=True)
    if log.exists():
        log.unlink()
    script.write_text(launch["script_text"], encoding="utf-8")
    if launch["system"] != "Windows":
        try:
            os.chmod(script, 0o755)
        except OSError:
            pass

    system = launch["system"]
    if system == "Windows":
        try:
            subprocess.Popen(
                launch["argv"],
                cwd=str(WORKSPACE),
                creationflags=subprocess.CREATE_NEW_CONSOLE,
            )
        except Exception as error:  # noqa: BLE001 - report plainly
            return f"Could not open a visible terminal: {error}"
    else:
        if not _terminal_available(launch["argv"]):
            return (
                "No visible terminal is available on this machine "
                "(looked for xfce4-terminal, xterm, gnome-terminal). "
                "On Kali, open the desktop once so xfce4-terminal is "
                "installed, then try again."
            )
        env = dict(os.environ)
        env.update(launch.get("env", {}))
        try:
            subprocess.Popen(
                launch["argv"], cwd=str(WORKSPACE), env=env,
                stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                start_new_session=True,
            )
        except Exception as error:  # noqa: BLE001 - report plainly
            return f"Could not open a visible terminal: {error}"

    # Fail fast: if the terminal never writes its log, the display is
    # unusable — say so after FIRST_LOG_SECS instead of burning the
    # full timeout (4 Dec 2026: two visible steps each burned the full
    # 120 s wait). The runner script always echoes a header first, so
    # a working terminal produces a non-empty log within a second or two.
    first_deadline = time.time() + FIRST_LOG_SECS
    while time.time() < first_deadline:
        if log.exists() and log.stat().st_size > 0:
            break
        time.sleep(POLL_SECONDS)
    else:
        return ("The visible terminal produced no output within "
                f"{FIRST_LOG_SECS} seconds — the terminal window may not "
                "have opened (check the display / terminal emulator), so "
                "no output was captured.")

    # Wait for the done marker in the log file (the window stays open
    # afterwards - only this wait is bounded).
    deadline = time.time() + max(5, timeout)
    while time.time() < deadline:
        if log.exists():
            text = log.read_text(encoding="utf-8", errors="replace")
            if DONE_MARKER in text:
                return text.replace(DONE_MARKER, "").strip() or (
                    "(command finished, no output)")
        time.sleep(POLL_SECONDS)
    if log.exists():
        partial = log.read_text(encoding="utf-8", errors="replace").strip()
        return (partial + "\n(Timed out waiting for the command to finish - "
                "the terminal window is still open; check it there.)") or (
            "(no output yet - the terminal window is still open)")
    return ("The visible terminal opened but no output was captured yet - "
            "the window is still open; check it there.")
