# Secure vault, memory, and visible terminal

Three features the user asked for directly (2 Dec 2026): the agent should
log in the way Muse does, it should remember things, and when it runs a
task on Kali it should do it in a real terminal window he can watch.

## 1. Secure vault — logins like Muse does

**Files:** `backend/vault.py`, `backend/browser_tools.py` (`vault_login`),
`backend/tools.py` (the `vault_login` tool), `backend/app.py` (`/api/vault*`).

**How the user saves a login:** open the agent page, expand **Saved Logins
(secure vault)**, fill in site name (e.g. `CUIMS`), username/email, password
and the login-page URL, and click **Save login**. The password is encrypted
immediately and never shown again. Never type a password in chat — a
password typed in chat would be written to the history file.

**How it is stored:** the password is encrypted with a 32-byte master key
in `data/vault.key` (created on first use, permissions 0600, never
committed, never logged). The store is `data/vault.json` (also 0600) and
holds site, username and login-page URL in plain text (so logins can be
listed by name) with the password as an encrypted blob. Listing logins
returns names only — never a password value.

**Encryption:** Fernet from the `cryptography` package when installed
(preferred; added to `requirements.txt`). When it is not installed, a
clearly-labelled standard-library fallback is used: PBKDF2-HMAC-SHA256 key
derivation plus an HMAC-SHA256 counter-mode stream cipher with an HMAC tag
(encrypt-then-MAC). The stored blob records which algorithm was used, so
entries decrypt correctly whichever backend wrote them, and new entries
use Fernet as soon as the package is installed.

**How login works:** the agent calls `vault_login` with the site name
(Orchestrate/Agent task, or the **Log in** button next to a saved login).
The browser opens the saved login-page URL, fills the username and
password fields from the vault with Playwright, and submits (submit button,
else Enter). It then reports success or failure from the resulting page
(the password field is gone / the URL moved off the login page) — the
password value is never in the result, the logs, or the history. If no
login is saved for that site, the agent stops and tells the user to save
it first. If the site wants an extra step (captcha / one-time code), the
agent says so and stops.

**Rules that stay:** the generic `browser_type` tool still refuses password
fields. The agent never asks for a password in chat, never types a password
that is not in the vault, and never prints a credential value.

## 2. Persistent memory — memory for everything

**Files:** `backend/memory.py`, `backend/app.py` (remember detector,
`/api/memory*`), `frontend/index.html` (Memory panel).

**How it works:** `data/memory.json` holds a list of facts the user stated,
each with a date. It is read at the start of every chat, agent and
orchestrate call and included as a short bullet list in the model's system
context, so later answers can use remembered facts instead of asking again.

**How a fact gets in:** say `remember that …` (or `remember: …`, `note
that …`) in chat, or type it in the **Memory** panel and click Remember,
or call `POST /api/memory`. Only explicit remember requests are stored —
the agent never guesses a fact from a passing remark and never invents one.
Facts can be removed with the **Forget** button or `DELETE /api/memory`.

## 3. Visible terminal — watch the task run

**Files:** `backend/visible_terminal.py`, `backend/tools.py`
(`run_shell_visible`), `backend/orchestrator.py` (`visible` flag),
`backend/app.py` (`visible` in `/api/chat` and `/api/orchestrate`),
`frontend/index.html` (checkbox).

**How it works:** when the user ticks **Run in visible terminal** (or the
task says "visible", "show me", "on the terminal"), shell steps run
through `run_shell_visible` instead of the hidden `run_shell`. The command
is written to a small runner script in the workspace, a real terminal
window opens to run it, the script tees its output to
`logs/visible-terminal.log`, and the agent reads that same log back — so
the chat's systematic result is exactly what the user saw on screen. The
window stays open after the command finishes so the user can keep reading
the result.

**Kali / WSL2:** `xfce4-terminal --hold` on the xrdp display
(`DISPLAY=:10`, `XAUTHORITY=/home/kali/.Xauthority` by default,
overridable with `VISIBLE_DISPLAY` / `VISIBLE_XAUTHORITY`). Falls back to
xterm, then gnome-terminal. The agent in Kali runs as user `kali`, so no
extra privilege step is needed.

**Windows:** a visible PowerShell window (`Start-Process`, `-NoExit`) that
runs the command and tees it to the same log file. The window stays open.

**What stays the same:** the hidden `run_shell` is unchanged and remains
the default for background work. `run_shell_visible` is an extra tool;
nothing else changes behaviour.

## What was NOT live-tested on the VM

- Real terminal windows (this VM has no xfce4-terminal/xterm and no GUI);
  the test verifies the launch command and the tee/log plumbing only.
- A real browser login (no Playwright browser session here, and no saved
  CUIMS credential exists anywhere in this repo).
- Fernet itself (`cryptography` is not installed on this VM) — the stdlib
  fallback path is the one exercised by the tests; Fernet is used
  automatically once the package is installed.
