"""Browser tool: a real Chromium browser the agent can drive.

The browser keeps a persistent profile in data/browser-profile, so sites
where the user is already signed in stay signed in through the profile.
The agent never asks for, stores, or types passwords: typing into a
password field is refused outright, and typed text is never written to the
log file. Every browser action is logged to logs/tool-actions.log, the same
file as the other tools.

If Playwright or Chromium is not installed, every function here returns a
plain "browser not installed" message instead of crashing - the rest of the
system keeps working.
"""

import os
from pathlib import Path

import vault
from tools import WORKSPACE, _log

PROJECT_DIR = Path(__file__).resolve().parent.parent
PROFILE_DIR = PROJECT_DIR / "data" / "browser-profile"
MAX_TEXT = 8000

# Login-form selectors, tried in order. The password field is always
# input[type=password]; the username field is whichever of these exists.
_USERNAME_SELECTORS = (
    "input[type=email]",
    "input[name*=user i]",
    "input[name*=email i]",
    "input[name*=login i]",
    "input[name*=id i]",
    "input[type=text]",
)
_SUBMIT_SELECTORS = (
    "button[type=submit]",
    "input[type=submit]",
    "button:has-text('Sign in')",
    "button:has-text('Log in')",
    "button:has-text('Login')",
)


class BrowserUnavailable(Exception):
    """Playwright or Chromium is missing on this machine."""


class _Browser:
    """One shared Chromium instance, started lazily on first use."""

    def __init__(self):
        self._playwright = None
        self._context = None
        self._page = None

    def _page_or_raise(self):
        if self._page is not None:
            return self._page
        try:
            from playwright.sync_api import sync_playwright
        except ImportError:
            raise BrowserUnavailable(
                "Browser not installed. Run: pip install playwright "
                "&& playwright install chromium"
            )
        try:
            self._playwright = sync_playwright().start()
            PROFILE_DIR.mkdir(parents=True, exist_ok=True)
            launch_args = {"headless": True, "args": ["--no-sandbox"]}
            # Honour the machine's proxy settings (e.g. a corporate egress
            # proxy) - Chromium does not read proxy env vars on its own.
            proxy = os.environ.get("https_proxy") or os.environ.get("http_proxy")
            if proxy:
                # Bypass the proxy for local addresses (the agent's own backend).
                launch_args["proxy"] = {
                    "server": proxy,
                    "bypass": "localhost,127.0.0.1",
                }
            self._context = self._playwright.chromium.launch_persistent_context(
                str(PROFILE_DIR), **launch_args
            )
            pages = self._context.pages
            self._page = pages[0] if pages else self._context.new_page()
        except BrowserUnavailable:
            raise
        except Exception as error:  # noqa: BLE001 - report launch failures plainly
            raise BrowserUnavailable(f"Could not start Chromium: {error}")
        return self._page

    def open_url(self, url: str) -> str:
        try:
            page = self._page_or_raise()
            page.goto(url, wait_until="domcontentloaded", timeout=30000)
            title = page.title()
            _log("browser_open", url)
            return f"Opened {page.url} - title: {title!r}"
        except BrowserUnavailable as error:
            return str(error)
        except Exception as error:  # noqa: BLE001 - report navigation failures plainly
            return f"Could not open {url}: {error}"

    def read_page(self) -> str:
        try:
            page = self._page_or_raise()
            text = page.locator("body").inner_text(timeout=15000)
            _log("browser_read", page.url)
            return text[:MAX_TEXT]
        except BrowserUnavailable as error:
            return str(error)
        except Exception as error:  # noqa: BLE001 - report read failures plainly
            return f"Could not read the page: {error}"

    def click(self, selector: str) -> str:
        try:
            page = self._page_or_raise()
            page.click(selector, timeout=15000)
            _log("browser_click", selector)
            return f"Clicked {selector!r}. Page title is now: {page.title()!r}"
        except BrowserUnavailable as error:
            return str(error)
        except Exception as error:  # noqa: BLE001 - report click failures plainly
            return f"Could not click {selector!r}: {error}"

    def type_text(self, selector: str, text: str) -> str:
        # Never type into a password field - the agent must not handle logins.
        try:
            page = self._page_or_raise()
            field_type = page.locator(selector).first.get_attribute("type")
            if (field_type or "").lower() == "password" or "password" in selector.lower():
                _log("browser_type BLOCKED", f"password field {selector}")
                return "Blocked: I never type into password fields."
            page.fill(selector, text, timeout=15000)
            # Log the field, never the typed text itself.
            _log("browser_type", f"{selector} ({len(text)} characters)")
            return f"Typed into {selector!r}."
        except BrowserUnavailable as error:
            return str(error)
        except Exception as error:  # noqa: BLE001 - report typing failures plainly
            return f"Could not type into {selector!r}: {error}"

    def screenshot(self, name: str = "screenshot.png") -> str:
        try:
            page = self._page_or_raise()
            filename = name if name.endswith(".png") else f"{name}.png"
            path = (WORKSPACE / filename).resolve()
            if WORKSPACE not in path.parents:
                return "Screenshots must stay inside the workspace folder."
            page.screenshot(path=str(path))
            _log("browser_screenshot", filename)
            return f"Screenshot saved to workspace/{filename}."
        except BrowserUnavailable as error:
            return str(error)
        except Exception as error:  # noqa: BLE001 - report screenshot failures plainly
            return f"Could not take a screenshot: {error}"

    def vault_login(self, site: str) -> str:
        """Log in to a site with a credential saved in the vault.

        This is the ONLY way the agent ever fills a password field: the
        credential comes from the encrypted vault, never from chat, and the
        password value is never logged or printed anywhere. The generic
        type_text tool still refuses password fields.
        Returns a plain report: what page it ended on and whether the
        login looks successful (the password field is gone / the URL moved
        off the login page). The password is never in the result.
        """
        entry = vault.get_login(site)
        if entry is None:
            return (
                f"No login saved for {site!r}. Save it first in the Saved "
                "Logins section (site, username, password, login-page URL) "
                "and then ask me to log in again. I never ask for a "
                "password in chat."
            )
        url = (entry.get("url") or "").strip()
        if not url:
            return (
                f"The saved login for {site!r} has no login-page URL. Add "
                "the URL in the Saved Logins section and try again."
            )
        try:
            page = self._page_or_raise()
            page.goto(url, wait_until="domcontentloaded", timeout=30000)
            # Username field: first selector that matches a visible field.
            user_selector = None
            for selector in _USERNAME_SELECTORS:
                try:
                    if page.locator(selector).first.is_visible(timeout=2000):
                        user_selector = selector
                        break
                except Exception:
                    continue
            if user_selector is None:
                return (
                    f"Opened {url} but could not find a username field. "
                    "The page may already be logged in, or it uses a "
                    "login form this agent cannot fill."
                )
            page.fill(user_selector, entry["username"], timeout=15000)
            # Password field: filled directly from the vault. This bypasses
            # type_text's password refusal on purpose - the vault is the
            # authorised source. The value is never logged.
            try:
                page.fill("input[type=password]", entry["password"],
                          timeout=15000)
            except Exception as error:
                return (
                    f"Filled the username on {url} but could not fill the "
                    f"password field: {error}"
                )
            submitted = False
            for selector in _SUBMIT_SELECTORS:
                try:
                    if page.locator(selector).first.is_visible(timeout=2000):
                        page.click(selector, timeout=15000)
                        submitted = True
                        break
                except Exception:
                    continue
            if not submitted:
                page.keyboard.press("Enter")
            page.wait_for_timeout(3000)
            # Did it work? The password field should be gone, or the URL
            # should have moved off the login page.
            try:
                password_still_there = page.locator(
                    "input[type=password]").first.is_visible(timeout=2000)
            except Exception:
                password_still_there = False
            _log("vault_login", f"{entry['site']} -> {page.url}")
            if password_still_there:
                return (
                    f"Login attempt for {entry['site']} did not finish - "
                    f"the password field is still showing on {page.url}. "
                    "The saved password may be wrong, or the site wants an "
                    "extra step (captcha / one-time code). Check the saved "
                    "login and try again."
                )
            return (
                f"Logged in to {entry['site']}. Now on {page.url} "
                f"(title: {page.title()!r})."
            )
        except BrowserUnavailable as error:
            return str(error)
        except Exception as error:  # noqa: BLE001 - report plainly
            return f"Could not log in to {site!r}: {error}"

    def close(self) -> None:
        if self._context is not None:
            self._context.close()
        if self._playwright is not None:
            self._playwright.stop()
        self._context = self._page = self._playwright = None


# One shared browser for the whole backend process.
_BROWSER = _Browser()


def open_url(url: str) -> str:
    return _BROWSER.open_url(url)


def read_page() -> str:
    return _BROWSER.read_page()


def click(selector: str) -> str:
    return _BROWSER.click(selector)


def type_text(selector: str, text: str) -> str:
    return _BROWSER.type_text(selector, text)


def screenshot(name: str = "screenshot.png") -> str:
    return _BROWSER.screenshot(name)


def vault_login(site: str) -> str:
    """Log in with a saved vault credential (see _Browser.vault_login)."""
    return _BROWSER.vault_login(site)


if __name__ == "__main__":
    # Quick smoke test: open a page and print its title.
    print(open_url("https://example.com"))
    print(read_page()[:300])
