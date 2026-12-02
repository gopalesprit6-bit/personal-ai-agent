"""Secure vault: an encrypted local store for website logins.

Why this exists: the user asked why Muse can log in but his agent cannot.
Muse keeps logins in a secure store and fills them only when asked; this
module is the agent's equivalent. A login is saved once (site + username +
password + the login page URL) through the Saved Logins section of the UI,
and the agent can then use it to log in through the browser.

Security rules, enforced here and everywhere that touches the vault:
- The password is NEVER stored in plaintext. It is encrypted with a key
  kept in data/vault.key (0600, generated once, never committed, never
  logged). The store file data/vault.json is also 0600.
- The password value is NEVER printed, logged, or written to history.jsonl
  or logs/tool-actions.log. Listing logins returns site/username only.
- The agent may only fill a password that came from this vault, through
  browser_tools.vault_login. The generic type_text tool still refuses
  password fields, and the agent must never ask for a password in chat
  (a password typed in chat would land in the history file).

Encryption: Fernet from the `cryptography` package when it is installed
(preferred). When it is not installed, a clearly-labelled standard-library
fallback is used instead: PBKDF2-HMAC-SHA256 key derivation plus an
HMAC-SHA256 counter-mode stream cipher with an HMAC tag (encrypt-then-MAC).
The fallback is a sound construction, but it is NOT Fernet - the stored
blob records which algorithm was used, so entries decrypt correctly
whichever backend wrote them, and new entries use Fernet as soon as the
package is installed.
"""

import base64
import hashlib
import hmac
import json
import os
import secrets
from datetime import datetime, timezone
from pathlib import Path

PROJECT_DIR = Path(__file__).resolve().parent.parent
DATA_DIR = PROJECT_DIR / "data"
KEY_PATH = DATA_DIR / "vault.key"
STORE_PATH = DATA_DIR / "vault.json"

try:
    from cryptography.fernet import Fernet, InvalidToken

    _FERNET_AVAILABLE = True
except ImportError:  # cryptography not installed - use the stdlib fallback
    Fernet = None  # type: ignore[assignment]

    class InvalidToken(Exception):
        """Raised when a stored blob fails its integrity check."""

    _FERNET_AVAILABLE = False

# PBKDF2 iterations for the stdlib fallback (same order as common practice).
_PBKDF2_ITERATIONS = 100_000


def _key_bytes() -> bytes:
    """The 32-byte master key, creating it (0600) on first use."""
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    if KEY_PATH.exists():
        raw = KEY_PATH.read_bytes().strip()
        try:
            key = base64.b64decode(raw)
        except Exception:
            key = b""
        if len(key) == 32:
            return key
    key = secrets.token_bytes(32)
    KEY_PATH.write_bytes(base64.b64encode(key) + b"\n")
    try:
        os.chmod(KEY_PATH, 0o600)
    except OSError:
        pass
    return key


def _fernet_key() -> bytes:
    """The master key as a Fernet key (urlsafe base64 of 32 bytes)."""
    return base64.urlsafe_b64encode(_key_bytes())


def _fallback_encrypt(plaintext: str) -> str:
    """Stdlib fallback: PBKDF2 + HMAC-CTR stream cipher + HMAC tag.

    Returns base64(salt || nonce || ciphertext || tag). Labelled fallback:
    use Fernet (install `cryptography`) for the preferred backend.
    """
    master = _key_bytes()
    salt = secrets.token_bytes(16)
    nonce = secrets.token_bytes(16)
    derived = hashlib.pbkdf2_hmac(
        "sha256", master, salt, _PBKDF2_ITERATIONS, dklen=64
    )
    enc_key, mac_key = derived[:32], derived[32:]
    data = plaintext.encode("utf-8")
    keystream = bytearray()
    counter = 0
    while len(keystream) < len(data):
        keystream.extend(
            hmac.new(enc_key, nonce + counter.to_bytes(4, "big"),
                     hashlib.sha256).digest()
        )
        counter += 1
    cipher = bytes(b ^ k for b, k in zip(data, keystream))
    tag = hmac.new(mac_key, salt + nonce + cipher, hashlib.sha256).digest()
    return base64.b64encode(salt + nonce + cipher + tag).decode("ascii")


def _fallback_decrypt(blob: str) -> str:
    """Decrypt a fallback blob, verifying the tag first (constant time)."""
    raw = base64.b64decode(blob.encode("ascii"))
    salt, nonce, rest = raw[:16], raw[16:32], raw[32:]
    cipher, tag = rest[:-32], rest[-32:]
    master = _key_bytes()
    derived = hashlib.pbkdf2_hmac(
        "sha256", master, salt, _PBKDF2_ITERATIONS, dklen=64
    )
    enc_key, mac_key = derived[:32], derived[32:]
    expected = hmac.new(mac_key, salt + nonce + cipher, hashlib.sha256).digest()
    if not hmac.compare_digest(tag, expected):
        raise InvalidToken("vault entry failed its integrity check")
    keystream = bytearray()
    counter = 0
    while len(keystream) < len(cipher):
        keystream.extend(
            hmac.new(enc_key, nonce + counter.to_bytes(4, "big"),
                     hashlib.sha256).digest()
        )
        counter += 1
    return bytes(b ^ k for b, k in zip(cipher, keystream)).decode("utf-8")


def encrypt_secret(plaintext: str) -> dict:
    """Encrypt one secret. Returns {"alg": ..., "data": ...} for storage."""
    if _FERNET_AVAILABLE:
        token = Fernet(_fernet_key()).encrypt(plaintext.encode("utf-8"))
        return {"alg": "fernet", "data": token.decode("ascii")}
    return {"alg": "hmac-ctr", "data": _fallback_encrypt(plaintext)}


def decrypt_secret(blob: dict) -> str:
    """Decrypt a stored blob. Raises InvalidToken when it was tampered with."""
    alg = blob.get("alg")
    data = blob.get("data", "")
    if alg == "fernet":
        if not _FERNET_AVAILABLE:
            raise InvalidToken(
                "This entry was encrypted with Fernet but the "
                "`cryptography` package is not installed. Run "
                "`pip install cryptography` and try again."
            )
        return Fernet(_fernet_key()).decrypt(data.encode("ascii")).decode("utf-8")
    if alg == "hmac-ctr":
        return _fallback_decrypt(data)
    raise InvalidToken(f"Unknown vault algorithm: {alg!r}")


def backend_name() -> str:
    """Which encryption backend new entries will use."""
    return "fernet" if _FERNET_AVAILABLE else "hmac-ctr (stdlib fallback)"


def _load_store() -> dict:
    if not STORE_PATH.exists():
        return {"entries": []}
    try:
        data = json.loads(STORE_PATH.read_text(encoding="utf-8"))
        if isinstance(data, dict) and isinstance(data.get("entries"), list):
            return data
    except (OSError, ValueError):
        pass
    return {"entries": []}


def _save_store(store: dict) -> None:
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    STORE_PATH.write_text(json.dumps(store, ensure_ascii=False, indent=2),
                          encoding="utf-8")
    try:
        os.chmod(STORE_PATH, 0o600)
    except OSError:
        pass


def save_login(site: str, username: str, password: str, url: str = "") -> dict:
    """Save (or replace) a login. Returns the public part only - never the
    password. Raises ValueError on a blank site, username or password."""
    site = (site or "").strip()
    username = (username or "").strip()
    url = (url or "").strip()
    if not site or not username or not password:
        raise ValueError("site, username and password are all required")
    store = _load_store()
    entries = [e for e in store["entries"]
               if str(e.get("site", "")).lower() != site.lower()]
    entries.append({
        "site": site,
        "username": username,
        "url": url,
        "password": encrypt_secret(password),
        "created": datetime.now(timezone.utc).isoformat(),
    })
    store["entries"] = entries
    _save_store(store)
    # Public part only: the password value never leaves this module.
    return {"site": site, "username": username, "url": url,
            "backend": backend_name()}


def list_logins() -> list[dict]:
    """Saved logins, names only: site, username, url, created. No password."""
    return [{
        "site": e.get("site", ""),
        "username": e.get("username", ""),
        "url": e.get("url", ""),
        "created": e.get("created", ""),
    } for e in _load_store()["entries"]]


def get_login(site: str) -> dict | None:
    """Decrypt one login. Internal use only (the browser login flow).

    Returns {"site", "username", "password", "url"} or None. The caller
    must never log or print the password, and must never put it in history.
    """
    site = (site or "").strip().lower()
    for entry in _load_store()["entries"]:
        if str(entry.get("site", "")).lower() == site:
            return {
                "site": entry.get("site", ""),
                "username": entry.get("username", ""),
                "password": decrypt_secret(entry["password"]),
                "url": entry.get("url", ""),
            }
    return None


def has_login(site: str) -> bool:
    site = (site or "").strip().lower()
    return any(str(e.get("site", "")).lower() == site
               for e in _load_store()["entries"])


def delete_login(site: str) -> bool:
    """Remove a login. Returns True when one was removed."""
    site = (site or "").strip().lower()
    store = _load_store()
    kept = [e for e in store["entries"]
            if str(e.get("site", "")).lower() != site]
    if len(kept) == len(store["entries"]):
        return False
    store["entries"] = kept
    _save_store(store)
    return True
