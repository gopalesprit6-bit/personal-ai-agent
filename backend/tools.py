"""The agent's tools: shell commands and file work inside one workspace folder.

Every tool action is appended to logs/tool-actions.log so the user can see
exactly what the agent did. A blocklist stops obviously destructive commands.
Nothing here ever touches files outside the workspace folder.
"""

import os
import re
import subprocess
import urllib.error
import urllib.request
from datetime import datetime
from pathlib import Path

PROJECT_DIR = Path(__file__).resolve().parent.parent
WORKSPACE = PROJECT_DIR / "workspace"
LOG_PATH = PROJECT_DIR / "logs" / "tool-actions.log"

# Extra directories that hold real tools but are not in a non-login
# shell's default PATH (e.g. cowsay lives in /usr/games on Kali/Debian).
# Every shell command the agent runs gets these on its PATH so an
# installed tool is actually found afterwards.
EXTRA_PATH_DIRS = ("/usr/games", "/usr/local/games", "/usr/sbin", "/sbin")


def _shell_env() -> dict:
    """Environment for shell commands: PATH extended with tool dirs."""
    env = dict(os.environ)
    path = env.get("PATH", "")
    for extra in EXTRA_PATH_DIRS:
        if extra not in path.split(os.pathsep):
            path = path + os.pathsep + extra if path else extra
    env["PATH"] = path
    return env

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
    """Resolve a workspace-relative path, refusing anything that escapes it.

    WORKSPACE itself is resolved first: on Kali it is a symlink
    (/home/kali/PersonalAIAgent/workspace -> /mnt/e/kali), so comparing
    the unresolved link against a resolved target always (wrongly)
    reported "escapes the workspace" and broke every file tool there.
    """
    base = WORKSPACE.resolve()
    target = (base / relative).resolve()
    if target != base and base not in target.parents:
        raise ValueError(f"Path escapes the workspace folder: {relative}")
    return target


# Commands that can legitimately take minutes (installs and downloads).
# These run detached (nohup) with output to a log file, then run_shell
# polls the log until the command finishes (up to 10 minutes) instead of
# killing it after 30 seconds. This is how the agent installs a missing
# tool and waits for it: the download is never cut off mid-way.
LONG_OP_MARKERS = (
    "apt-get install", "apt-get update", "apt-get upgrade",
    "apt-get dist-upgrade", "apt-get full-upgrade",
    "apt install", "apt update", "apt upgrade",
    "apt dist-upgrade", "apt full-upgrade",
    "pip install", "pip3 install", "pip download",
    "curl -o", "curl -O", "curl --output", "wget ",
    "git clone", "git pull", "git fetch",
    "ollama pull", "ollama run",
    "npm install", "npm ci", "npx ",
    "dpkg -i", "snap install", "flatpak install",
    "make ", "cmake ", "go install", "cargo install",
    "gem install", "composer install",
)
LONG_OP_TIMEOUT = 600  # 10 minutes: the longest a download/install may take
LONG_OP_POLL = 5       # seconds between log checks

# A shell command's output is capped before it reaches a model prompt:
# a 2.6 MB bundle grep once went straight into a 32k-token context
# window and drowned the findings (4 Dec 2026). The note tells the model
# how much was cut, so it can rerun with head/grep -o to see the rest.
RUN_SHELL_OUTPUT_CHARS = 8000


def _cap_output(output: str) -> str:
    """Cap tool output; say how much was cut so the model can ask for more."""
    if len(output) <= RUN_SHELL_OUTPUT_CHARS:
        return output
    return (output[:RUN_SHELL_OUTPUT_CHARS]
            + "\n…[truncated, %d more bytes — rerun with head/grep -o to see the rest]"
            % (len(output) - RUN_SHELL_OUTPUT_CHARS))


def _run_long(command: str) -> str:
    """Run a long install/download detached, poll its log until it ends.

    The process is detached with nohup, so even if the chat request is
    cancelled the download keeps going and the tool still gets installed.
    """
    import time

    stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
    log = PROJECT_DIR / "logs" / f"long-run-{stamp}.log"
    log.parent.mkdir(parents=True, exist_ok=True)
    # nohup + & detaches the command; the trailing marker tells us it ended.
    detached = (
        f"nohup bash -c {command!r} > {str(log)!r} 2>&1; "
        f"echo \"__LONG_DONE__:$?\" >> {str(log)!r} &"
    )
    try:
        subprocess.run(
            detached, shell=True, cwd=WORKSPACE, capture_output=True,
            text=True, timeout=15, env=_shell_env(),
        )
    except Exception as error:  # noqa: BLE001 - report any launch failure plainly
        return f"Could not start the long command: {error}"
    _log("run_shell LONG START", f"{command} -> log {log.name}")
    waited = 0
    while waited < LONG_OP_TIMEOUT:
        time.sleep(LONG_OP_POLL)
        waited += LONG_OP_POLL
        try:
            text = log.read_text(encoding="utf-8", errors="replace")
        except FileNotFoundError:
            continue
        if "__LONG_DONE__:" in text:
            output = _cap_output(text.replace("__LONG_DONE__:", "").strip())
            _log("run_shell LONG DONE", f"{command} -> {waited}s")
            return output or "(long command finished, no output)"
    _log("run_shell LONG TIMEOUT", f"{command} -> {waited}s")
    return (
        f"Still running after {LONG_OP_TIMEOUT} seconds. "
        f"The download/install continues in the background; "
        f"its output is in logs/{log.name} — check it and continue."
    )


def _ensure_sudo(command: str) -> str:
    """On Linux, package-manager commands need root; add sudo if missing.

    The agent runs as an unprivileged user, and sudo is passwordless for
    it (kali-trusted group), so `apt install x` becomes
    `sudo apt install x`. Commands that already have sudo are untouched.
    """
    import platform
    import re

    if platform.system() != "Linux":
        return command
    # Prepend sudo to apt/apt-get/dpkg/snap/flatpak unless already sudo'd.
    # The negative lookbehind skips occurrences already preceded by "sudo ".
    pattern = re.compile(r"(?<!sudo )(\b(?:apt-get|apt|dpkg|snap|flatpak)\b)")
    return pattern.sub(r"sudo \1", command)


def run_shell(command: str, timeout: int = 30) -> str:
    """Run a shell command with the workspace as its working directory.

    Install/download commands run detached and are polled for up to
    10 minutes, so a missing tool is fetched and the agent waits for it
    instead of timing out. Anything else keeps the 30-second limit.
    On Linux, package-manager commands get sudo added automatically.
    """
    lowered = command.lower()
    for blocked in BLOCKED_COMMANDS:
        if blocked in lowered:
            _log("run_shell BLOCKED", command)
            return f"Blocked: this command looks destructive ({blocked!r})."
    # A command with an unfilled {{placeholder}} must never run: the
    # shell receives the literal braces and the call silently does the
    # wrong thing (ProcureX live demo, 4 Dec 2026: curl ran with a
    # literal {{anon_key}} and {{supabase_url}}, so the Supabase queries
    # returned nothing and the agent reported them as checked). Refuse
    # and tell the model to substitute the real value from an earlier
    # step; the retry rule then re-runs the step with the real value.
    if "{{" in command and "}}" in command:
        _log("run_shell PLACEHOLDER", command)
        return ("Blocked: this command contains a placeholder like "
                "{{anon_key}} — a value was left unfilled. Use the real "
                "value from an earlier step instead of the placeholder, "
                "then run the command again.")
    command = _ensure_sudo(command)
    lowered = command.lower()
    if any(marker in lowered for marker in LONG_OP_MARKERS):
        return _run_long(command)
    try:
        result = subprocess.run(
            command, shell=True, cwd=WORKSPACE, capture_output=True,
            text=True, timeout=timeout, env=_shell_env(),
        )
        output = _cap_output((result.stdout + result.stderr).strip())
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


def _is_placeholder(content: str) -> bool:
    """Is this content a placeholder instead of real text?

    A model that lost the report in its context writes a template marker
    ({{report}}, <Report content...>, "content will be generated...").
    That is not a report. Refusing it makes the orchestrator retry with
    the real content instead of leaving a 10-char file behind.
    """
    stripped = content.strip()
    if not stripped:
        return False  # empty is handled by the empty-write guard
    if re.fullmatch(r"\{\{[^}]*\}\}", stripped):
        return True
    if re.fullmatch(r"<[^>]{0,120}>", stripped):
        return True
    # A bare variable reference ($report, ${content}) is a placeholder:
    # the model wrote the variable NAME instead of its value.
    if re.fullmatch(r"\$[A-Za-z_][A-Za-z0-9_]*", stripped):
        return True
    if re.fullmatch(r"\$\{[A-Za-z_][A-Za-z0-9_]*\}", stripped):
        return True
    lowered = stripped.lower()
    for phrase in (
        "will be generated",
        "generated from previous steps",
        "generated after analysis",
        "content to be added",
        "to be filled",
        "placeholder",
        "[todo]",
        "[insert",
    ):
        if phrase in lowered:
            return True
    return False


def write_file(path: str, content: str) -> str:
    """Write (or overwrite) a file in the workspace, creating folders as needed.

    Guards: (1) an empty write never destroys existing content; (2) a
    tiny write never overwrites a much larger file; (3) a placeholder
    ({{report}}, <...>, "will be generated...") is never written at all.
    All three are how a report got wiped or left as a 10-char marker: a
    retry step that lost the content wrote an empty file, a later step
    wrote a 61-char placeholder over a 1916-char report, and a plan step
    wrote the literal text {{report}}. A write that would destroy or fake
    the content must fail loudly instead. The error message names the
    failure so the orchestrator's quality gate treats it as incomplete
    and retries with real content. Use append_file to ADD to a file;
    write_file replaces the whole file.
    """
    try:
        target = _safe_path(path)
        target.parent.mkdir(parents=True, exist_ok=True)
        if _is_placeholder(content):
            return (
                f"Could not write the file: the content for {path} is a "
                f"placeholder, not the real content. Write the actual "
                f"text you gathered, not a template marker. Do NOT try "
                f"to achieve this another way (deleting the file first, "
                f"redirecting output into it, or recreating it empty). "
                f"Report the refusal and move on."
            )
        if target.exists() and target.stat().st_size > 0:
            existing = target.stat().st_size
            if not content.strip():
                return (
                    f"Could not write the file: refusing to overwrite "
                    f"{path} ({existing} characters) with empty "
                    f"content. Write the full content again. Do NOT try "
                    f"to achieve this another way (deleting the file "
                    f"first, redirecting output into it, or recreating "
                    f"it empty). Report the refusal and move on."
                )
            if existing > 500 and len(content) < existing // 4:
                return (
                    f"Could not write the file: refusing to overwrite "
                    f"{path} ({existing} characters) with only "
                    f"{len(content)} characters - that looks like a "
                    f"placeholder, not the full content. Write the full "
                    f"content again, or use append_file to add to it. Do "
                    f"NOT try to achieve this another way (deleting the "
                    f"file first, or redirecting output into it). "
                    f"Report the refusal and move on."
                )
        target.write_text(content, encoding="utf-8")
        _log("write_file", f"{path} ({len(content)} characters)")
        return f"Wrote {len(content)} characters to {path}."
    except ValueError as error:
        return str(error)
    except Exception as error:  # noqa: BLE001 - report any write failure plainly
        return f"Could not write the file: {error}"


def append_file(path: str, content: str) -> str:
    """Append content to a file in the workspace (creates it if missing).

    Use this to ADD a section to a report instead of calling write_file
    again: write_file replaces the whole file, so a second write_file
    would destroy the first section.
    """
    try:
        target = _safe_path(path)
        target.parent.mkdir(parents=True, exist_ok=True)
        if target.exists() and target.stat().st_size > 0:
            with target.open("rb") as handle:
                handle.seek(-1, 2)
                last = handle.read(1)
            if last not in (b"\n", b"\r"):
                content = "\n" + content
        with target.open("a", encoding="utf-8") as handle:
            handle.write(content)
        size = target.stat().st_size
        _log("append_file", f"{path} (+{len(content)} characters, now {size})")
        return f"Appended {len(content)} characters to {path} (now {size} total)."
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


def fetch_url(url: str, max_chars: int = 20000) -> str:
    """Fetch a URL over HTTP(S) and return its status, content type and
    body text (truncated to max_chars). Use this to inspect a live site's
    HTML, a JavaScript bundle, or a public API response — the agent's own
    browser only returns a page title, and the user's browser tabs need
    the debugging flag, so this is the reliable way to read what a site
    actually serves. Only http(s) URLs are allowed."""
    if not isinstance(url, str) or not url.lower().startswith(("http://", "https://")):
        return f"Could not fetch {url}: only http:// and https:// URLs are allowed."
    try:
        request = urllib.request.Request(
            url, headers={"User-Agent": "Mozilla/5.0 (PersonalAIAgent)"})
        with urllib.request.urlopen(request, timeout=20) as response:
            content_type = response.headers.get("Content-Type", "")
            if "text" not in content_type and "json" not in content_type \
                    and "javascript" not in content_type:
                return (f"HTTP {response.status}\nContent-Type: {content_type}\n\n"
                        "(binary content, not shown)")
            body = response.read().decode("utf-8", errors="replace")
            note = ""
            if len(body) > max_chars:
                body = body[:max_chars]
                note = f"\n...(truncated, showing first {max_chars} chars)"
            _log("fetch_url", f"{url} -> HTTP {response.status}, {len(body)} chars")
            return f"HTTP {response.status}\nContent-Type: {content_type}\n\n{body}{note}"
    except urllib.error.HTTPError as error:
        return f"Could not fetch {url}: HTTP {error.code}"
    except Exception as error:  # noqa: BLE001 - report any fetch failure plainly
        return f"Could not fetch {url}: {error}"


# The tools the agent loop may call, keyed by the name the model uses.
TOOLS = {
    "run_shell": run_shell,
    "fetch_url": fetch_url,
    "run_shell_visible": lambda command, timeout=120: _visible(command, timeout),
    "vault_login": lambda site: _vault_login(site),
    "read_file": read_file,
    "write_file": write_file,
    "append_file": append_file,
    "list_dir": list_dir,
    "browser_open": lambda url: _browser("open_url", url=url),
    "browser_read": lambda: _browser("read_page"),
    "browser_click": lambda selector: _browser("click", selector=selector),
    "browser_type": lambda selector, text: _browser("type_text", selector=selector, text=text),
    "browser_screenshot": lambda name="screenshot.png": _browser("screenshot", name=name),
    "web_search": lambda query, max_results=5: _research("web_search", query=query, max_results=max_results),
    "read_github_repo": lambda repo: _research("read_github_repo", repo=repo),
    "find_github_link": lambda page_url: _research("find_github_link", page_url=page_url),
    "list_github_repos": lambda username: _research("list_github_repos", username=username),
    "search_github_repos": lambda query, max_results=5: _research("search_github_repos", query=query, max_results=max_results),
    "search_docker_hub": lambda query, max_results=5: _research("search_docker_hub", query=query, max_results=max_results),
    "search_pypi": lambda package: _research("search_pypi", package=package),
    "search_npm": lambda package: _research("search_npm", package=package),
    "search_huggingface": lambda query, max_results=5: _research("search_huggingface", query=query, max_results=max_results),
    "search_stackoverflow": lambda query, max_results=5: _research("search_stackoverflow", query=query, max_results=max_results),
    "latest_github_release": lambda repo: _research("latest_github_release", repo=repo),
    "research_all": lambda query: _research("research_all", query=query),
    "list_browser_tabs": lambda: _cdp("list_browser_tabs"),
    "read_browser_tab": lambda tab: _cdp("read_browser_tab", tab=tab),
    "navigate_browser_tab": lambda tab, url: _cdp(
        "navigate_browser_tab", tab=tab, url=url),
    "click_browser_tab": lambda tab, selector: _cdp(
        "click_browser_tab", tab=tab, selector=selector),
    "type_browser_tab": lambda tab, selector, text: _cdp(
        "type_browser_tab", tab=tab, selector=selector, text=text),
    "screenshot_browser_tab": lambda tab, name="browser-tab.png": _cdp(
        "screenshot_browser_tab", tab=tab, name=name),
    "setup_api_key": lambda key, provider="auto": _api_setup(
        "setup_api_key", key=key, provider_hint=provider),
    "check_api_health": lambda: _api_health("check_all"),
    "discover_free_models": lambda: _discovery("discover"),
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


def _research(function: str, **kwargs):
    """Call a research tool (web search, GitHub, Docker, packages, models).
    Imported lazily: research imports this module, so a top-level import
    here would be circular."""
    import research

    return getattr(research, function)(**kwargs)


def _cdp(function: str, **kwargs):
    """Call a user-browser tool (see cdp.py: the user's own Chrome tabs).
    Imported lazily to keep tools.py importable on its own."""
    import cdp

    return getattr(cdp, function)(**kwargs)


def _api_setup(function: str, **kwargs):
    """Call an API-key setup function (see api_setup.py)."""
    import api_setup

    return getattr(api_setup, function)(**kwargs)


def _api_health(function: str, **kwargs):
    """Call an API health function (see api_health.py)."""
    import api_health

    return getattr(api_health, function)(**kwargs)


def _discovery(function: str, **kwargs):
    """Call a free-model discovery function (see model_discovery.py)."""
    import model_discovery

    return getattr(model_discovery, function)(**kwargs)


TOOL_HELP = """You have thirty-four tools. Reply with exactly one JSON object per step:
{"thought": "one short sentence", "tool": "<name>", "args": {...}}
or, when you are done, {"thought": "...", "tool": "final", "args": {"answer": "your reply"}}.
Tool names and their args:
- run_shell: {"command": "the shell command"} (runs inside the workspace folder, hidden)
- fetch_url: {"url": "https://example.com"} (fetches a live page, JS file or API response as TEXT — use this to inspect what a site actually serves: its HTML, its JavaScript bundles, or a public API's JSON. The agent's own browser only returns a page title, and the user's browser tabs need the debugging flag, so fetch_url (or run_shell with curl) is the reliable way to read a live site. To search inside a fetched page or bundle, fetch it and look for the exact string you need.)
- run_shell_visible: {"command": "the shell command"} (runs in a REAL visible terminal window the user can watch, and returns the same output)
- vault_login: {"site": "the saved login name"} (logs in with a credential saved in the vault - the ONLY way to log in)
- read_file: {"path": "relative/path.txt"}
- write_file: {"path": "relative/path.txt", "content": "file contents"} (REPLACES the whole file - write the FULL content in one call)
- append_file: {"path": "relative/path.txt", "content": "more contents"} (ADDS to the end of a file - use this to add a section to a report you already wrote, never write_file again for that)
- list_dir: {"path": "relative/folder"} ("." for the workspace itself)
- browser_open: {"url": "https://example.com"}
- browser_read: {} (returns the text of the current page)
- browser_click: {"selector": "text=Sign in"} (CSS selector or Playwright text= selector)
- browser_type: {"selector": "input[name=q]", "text": "what to type"} (never into password fields)
- browser_screenshot: {"name": "page.png"} (saved into the workspace folder)
- web_search: {"query": "what to search for"} (searches the web, no key needed)
- read_github_repo: {"repo": "owner/repo or a GitHub URL"} (reads a PUBLIC repo: README + file list)
- find_github_link: {"page_url": "https://example.com"} (finds the GitHub repo linked from a website; if the site links only to a GitHub profile, it lists that user's public repos so you can pick the project repo)
- list_github_repos: {"username": "github-username"} (lists a GitHub user's public repos with descriptions and homepages — use it when a site links to a profile, not a repo)
- search_github_repos: {"query": "project keywords"} (searches GitHub for public repos matching keywords — use it when a site has no GitHub link at all)
- search_docker_hub: {"query": "image name"} (searches Docker Hub images)
- search_pypi: {"package": "package name"} (looks up a Python package on PyPI)
- search_npm: {"package": "package name"} (looks up a Node package on npm)
- search_huggingface: {"query": "model name"} (searches Hugging Face models)
- search_stackoverflow: {"query": "error or question"} (searches Stack Overflow)
- latest_github_release: {"repo": "owner/repo or a GitHub URL"} (returns the EXACT latest release tag + date of a PUBLIC GitHub repo — use it when a task asks for the latest version of a tool or project, e.g. "latest Ollama version" → ollama/ollama; never guess a version from web search snippets)
- research_all: {"query": "the topic"} (searches web + GitHub + Docker + Hugging Face + Stack Overflow at once)
- list_browser_tabs: {} (lists the user's open Chrome tabs with numbers — use this first when the user is stuck on a page in his own browser)
- read_browser_tab: {"tab": "1 or a URL/title fragment"} (reads a tab's page text — what the user sees)
- navigate_browser_tab: {"tab": "1", "url": "https://example.com"} (opens a URL in the user's tab)
- click_browser_tab: {"tab": "1", "selector": "button.submit"} (clicks an element in the user's tab)
- type_browser_tab: {"tab": "1", "selector": "input[name=q]", "text": "what to type"} (types into a field in the user's tab; never into password fields)
- screenshot_browser_tab: {"tab": "1", "name": "page.png"} (screenshots the user's tab into the workspace folder)
- setup_api_key: {"key": "the API key", "provider": "auto or a provider name"} (detects the provider, saves the key to .env, registers its free models; prefer the "Add API key" panel in the UI — a key pasted in chat is saved in the history log)
- check_api_health: {} (checks every API key in .env: still working, retired models, remaining credits where the provider exposes them)
- discover_free_models: {} (searches for free models not yet registered, with where to get the key)
Never run destructive commands. Keep files inside the workspace folder.
Writing files: write_file REPLACES the whole file, so write the FULL report in ONE write_file call. To add another section later, use append_file - a second write_file would destroy what you already wrote. Never write a placeholder (like "content will be generated" or "<Report content...>") - always write the real content you gathered. If a write is refused because it would destroy a larger file, read the file first, then write the full content again. A refused write is final for that step: do NOT work around it by deleting the file first, redirecting shell output into it, or recreating it empty - report the refusal and move on.
Research first: before answering a question or doing a task that mentions a website, project, repo, package, image, model, or error, search for it (web_search, read_github_repo, find_github_link, list_github_repos, search_github_repos, search_docker_hub, search_pypi, search_npm, search_huggingface, search_stackoverflow, latest_github_release, or research_all) and use what you find. Do not guess when a real source exists. When the task asks for the latest version of a tool or project, call latest_github_release on its GitHub repo for the exact tag — never guess a version from web search snippets. If a website link is given, trace it to its GitHub repo with find_github_link and read that repo too - the website may be wrong or outdated. If the site links only to a GitHub profile, use list_github_repos on that username and pick the repo whose name, description or homepage matches the site. If the site has no GitHub link at all, use search_github_repos with the project/site name and distinctive words from the site. Your own workspace folder is NEVER the project repo: if you cannot find the repo, say so plainly and list what you tried, instead of reading your own workspace files as if they were the project.
Logins: to log in to a website, use vault_login with the site name - it only works for logins already saved in the vault. If no login is saved for that site, stop and tell the user to save it in the Saved Logins section. Never ask for, store, or type a password yourself, and never type into a password field.
Visible terminal: use run_shell_visible (not run_shell) when the user asks to see the command run in the terminal, or when the task says "visible", "show me", or "on the terminal"."""
