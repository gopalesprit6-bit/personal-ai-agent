"""Control the user's own Chrome via the DevTools Protocol (CDP).

Why this exists: the user works in his real browser (TryHackMe, GitHub,
any site) and gets stuck. The agent's own Playwright browser cannot see
those tabs. CDP lets the agent attach to the Chrome he already has open,
read the tab he is stuck on, do the steps there while he watches, and then
explain in chat how it was solved so he learns it.

Chrome must run with the remote-debugging flag:
    google-chrome --remote-debugging-port=9222
(there is a launcher for this — "Chrome (AI Agent)"). Without the flag,
Chrome does not listen on port 9222 and every call here says so plainly
instead of guessing. This is the user's own browser on his own machine;
the agent only touches a tab when the user asks it to help on that tab.

Needs the `websocket-client` package (pure Python, installed in the venv).
"""

import base64
import json
import urllib.error
import urllib.request
from pathlib import Path

PROJECT_DIR = Path(__file__).resolve().parent.parent
WORKSPACE = PROJECT_DIR / "workspace"

CDP_HOST = "127.0.0.1"
CDP_PORT = 9222

_NOT_RUNNING = (
    "Chrome is not reachable on port 9222. Start Chrome with the "
    "remote-debugging flag first: run the 'Chrome (AI Agent)' launcher, "
    "or start Chrome with --remote-debugging-port=9222, then try again. "
    "A normally-opened Chrome does not allow the agent to see its tabs."
)


def _http_get(path: str):
    """GET one CDP HTTP endpoint; returns parsed JSON or None."""
    url = f"http://{CDP_HOST}:{CDP_PORT}{path}"
    request = urllib.request.Request(url, headers={"Accept": "application/json"})
    try:
        with urllib.request.urlopen(request, timeout=10) as response:
            return json.loads(response.read().decode("utf-8", errors="replace"))
    except Exception:
        return None


def _ws_call(ws_url: str, method: str, params: dict | None = None,
             timeout: int = 30) -> dict:
    """Send one CDP command over the tab's WebSocket and return its result.

    Replies arrive in order but events can interleave, so read until the
    message with our id shows up. Raises RuntimeError on error/timeout.
    """
    import websocket

    ws = websocket.create_connection(ws_url, timeout=timeout)
    try:
        msg_id = 1
        ws.send(json.dumps({"id": msg_id, "method": method,
                            "params": params or {}}))
        while True:
            reply = json.loads(ws.recv())
            if reply.get("id") == msg_id:
                if "error" in reply:
                    raise RuntimeError(
                        f"CDP {method} failed: {reply['error'].get('message')}")
                return reply.get("result", {})
    finally:
        try:
            ws.close()
        except Exception:
            pass


def _list_targets() -> list[dict] | None:
    """All CDP targets, or None when Chrome is not reachable."""
    data = _http_get("/json/list")
    if not isinstance(data, list):
        return None
    return data


def _resolve_tab(tab: str) -> dict | None:
    """Find a page target by number (1-based, as list_browser_tabs shows),
    by target id, or by a URL/title fragment. Returns None when not found.
    """
    targets = _list_targets()
    if targets is None:
        return None
    pages = [t for t in targets if t.get("type") == "page"]
    key = str(tab).strip()
    if key.isdigit():
        index = int(key) - 1
        if 0 <= index < len(pages):
            return pages[index]
        return None
    for target in pages:
        if target.get("id") == key:
            return target
    lowered = key.lower()
    for target in pages:
        if lowered in (target.get("url") or "").lower():
            return target
    for target in pages:
        if lowered in (target.get("title") or "").lower():
            return target
    return None


def list_browser_tabs() -> str:
    """List the user's open Chrome tabs (number, title, URL).

    The agent uses the number to pick a tab for the other tools. Returns
    a plain error when Chrome is not running with the debugging flag.
    """
    targets = _list_targets()
    if targets is None:
        return _NOT_RUNNING
    pages = [t for t in targets if t.get("type") == "page"]
    if not pages:
        return "Chrome is running but has no open tabs."
    lines = ["Open Chrome tabs:"]
    for i, target in enumerate(pages, start=1):
        lines.append(f"{i}. {target.get('title') or '(no title)'}")
        lines.append(f"   {target.get('url') or ''}")
    return "\n".join(lines)


def _eval(target: dict, expression: str, timeout: int = 30):
    """Run a JS expression in the tab; returns the plain value (or None)."""
    ws_url = target.get("webSocketDebuggerUrl")
    if not ws_url:
        raise RuntimeError("This tab has no debugger URL.")
    _ws_call(ws_url, "Runtime.enable", timeout=timeout)
    result = _ws_call(
        ws_url, "Runtime.evaluate",
        {"expression": expression, "returnByValue": True,
         "awaitPromise": True},
        timeout=timeout)
    return result.get("result", {}).get("value")


def read_browser_tab(tab: str) -> str:
    """Read a tab's page: its URL, title, and visible text.

    Use this first when the user is stuck on a page — it shows what he
    sees, so the agent can work out what the page asks for.
    """
    targets = _list_targets()
    if targets is None:
        return _NOT_RUNNING
    target = _resolve_tab(tab)
    if target is None:
        return f"No Chrome tab matches {tab!r}. Run list_browser_tabs first."
    try:
        text = _eval(
            target,
            "(document.body ? document.body.innerText : '').slice(0, 8000)")
    except Exception as error:  # noqa: BLE001 - report the failure plainly
        return f"Could not read the tab: {error}"
    return (
        f"Tab: {target.get('title') or ''}\n"
        f"URL: {target.get('url') or ''}\n\n"
        f"{text or '(the page has no visible text)'}"
    )


def navigate_browser_tab(tab: str, url: str) -> str:
    """Open a URL in a tab (the user watches it load in his own browser)."""
    targets = _list_targets()
    if targets is None:
        return _NOT_RUNNING
    target = _resolve_tab(tab)
    if target is None:
        return f"No Chrome tab matches {tab!r}. Run list_browser_tabs first."
    try:
        ws_url = target.get("webSocketDebuggerUrl")
        if not ws_url:
            return "This tab has no debugger URL."
        _ws_call(ws_url, "Page.enable")
        _ws_call(ws_url, "Page.navigate", {"url": url})
    except Exception as error:  # noqa: BLE001 - report the failure plainly
        return f"Could not navigate the tab: {error}"
    return f"Navigated the tab to {url}."


def click_browser_tab(tab: str, selector: str) -> str:
    """Click an element in a tab (CSS selector, e.g. 'button.submit').

    Returns a plain message when the element is not on the page, so the
    agent retries with a different selector instead of assuming it worked.
    """
    targets = _list_targets()
    if targets is None:
        return _NOT_RUNNING
    target = _resolve_tab(tab)
    if target is None:
        return f"No Chrome tab matches {tab!r}. Run list_browser_tabs first."
    expr = (
        "(function(){var el=document.querySelector(%s);"
        "if(!el) return 'NOT FOUND'; el.click(); return 'CLICKED';})()"
        % json.dumps(selector))
    try:
        result = _eval(target, expr)
    except Exception as error:  # noqa: BLE001 - report the failure plainly
        return f"Could not click in the tab: {error}"
    if result == "NOT FOUND":
        return f"No element matches {selector!r} on this page."
    return f"Clicked {selector!r} in the tab."


def type_browser_tab(tab: str, selector: str, text: str) -> str:
    """Type text into a field in a tab (CSS selector, e.g. 'input[name=q]').

    Sets the value and fires input/change events so the page reacts as if
    the user typed it. Never use it for a password field — logins go
    through the vault only.
    """
    targets = _list_targets()
    if targets is None:
        return _NOT_RUNNING
    target = _resolve_tab(tab)
    if target is None:
        return f"No Chrome tab matches {tab!r}. Run list_browser_tabs first."
    lowered = selector.lower()
    if "password" in lowered or "passwd" in lowered:
        return (
            "Refusing to type into a password field. Logins go through "
            "the vault only — save the login in Saved Logins first.")
    expr = (
        "(function(){var el=document.querySelector(%s);"
        "if(!el) return 'NOT FOUND';"
        "var setter=Object.getOwnPropertyDescriptor("
        "window.HTMLInputElement.prototype,'value').set;"
        "setter.call(el,%s);"
        "el.dispatchEvent(new Event('input',{bubbles:true}));"
        "el.dispatchEvent(new Event('change',{bubbles:true}));"
        "return 'TYPED';})()"
        % (json.dumps(selector), json.dumps(text)))
    try:
        result = _eval(target, expr)
    except Exception as error:  # noqa: BLE001 - report the failure plainly
        return f"Could not type in the tab: {error}"
    if result == "NOT FOUND":
        return f"No element matches {selector!r} on this page."
    return f"Typed into {selector!r} in the tab."


def screenshot_browser_tab(tab: str, name: str = "browser-tab.png") -> str:
    """Screenshot a tab and save it into the workspace folder.

    Use it to SEE the page the user is stuck on (layout, buttons, errors)
    when the text alone does not show what is wrong.
    """
    targets = _list_targets()
    if targets is None:
        return _NOT_RUNNING
    target = _resolve_tab(tab)
    if target is None:
        return f"No Chrome tab matches {tab!r}. Run list_browser_tabs first."
    try:
        ws_url = target.get("webSocketDebuggerUrl")
        if not ws_url:
            return "This tab has no debugger URL."
        _ws_call(ws_url, "Page.enable")
        result = _ws_call(ws_url, "Page.captureScreenshot",
                          {"format": "png"})
        data = result.get("data", "")
        if not data:
            return "The screenshot came back empty."
        WORKSPACE.mkdir(parents=True, exist_ok=True)
        safe = "".join(c if c.isalnum() or c in "._-" else "_" for c in name)
        path = WORKSPACE / (safe or "browser-tab.png")
        path.write_bytes(base64.b64decode(data))
        return f"Screenshot saved to {path.name}."
    except Exception as error:  # noqa: BLE001 - report the failure plainly
        return f"Could not screenshot the tab: {error}"
