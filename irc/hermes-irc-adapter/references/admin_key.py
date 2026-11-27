"""Single-use admin key validation for the Zeppo IRC adapter.

Unforgeable, self-contained key validation shared by the Discord issuer and the
IRC verifier. Key format (URL-safe base64, three dot fields):

    <nonce_b64>.<expiry_epoch>.<signature_b64>

where signature = HMAC_SHA256(secret, "<nonce_b64>.<expiry_epoch>").

The verifier (IRC side) checks:
  * signature matches (HMAC with the SHARED secret -> unforgeable without it)
  * expiry not passed (5-min TTL by default)
  * key not already used (persisted used-key hash store -> single use,
    survives gateway restarts)

The issuer (Discord side) calls issue() only; nothing else must know the secret
beyond the two agents' .env. The used-key store lives under HERMES_HOME so a
gateway restart does not let a key be replayed.
"""
from __future__ import annotations

import base64
import hashlib
import hmac
import json
import os
import time

KEY_TTL_SECONDS = 300  # 5 minutes
_ENV_SECRET = "IRC_ADMIN_HMAC_SECRET"


def _read_env() -> dict:
    """Read .env under the current HERMES_HOME (or default ~/.hermes)."""
    root = os.environ.get("HERMES_HOME") or os.path.join(os.path.expanduser("~"), ".hermes")
    env_path = os.path.join(root, ".env")
    out = {}
    if os.path.isfile(env_path):
        with open(env_path, encoding="utf-8", errors="ignore") as fh:
            for line in fh:
                line = line.strip()
                if "=" in line and not line.startswith("#"):
                    k, v = line.split("=", 1)
                    out[k.strip()] = v.strip()
    return out


def _b64e(b: bytes) -> str:
    return base64.urlsafe_b64encode(b).rstrip(b"=").decode("ascii")


def _b64d(s: str) -> bytes:
    return base64.urlsafe_b64decode(s + "=" * (-len(s) % 4))


def get_secret() -> str:
    return _read_env().get(_ENV_SECRET, "")


def issue(secret: str | None = None, ttl: int = KEY_TTL_SECONDS) -> str:
    """Issue a single-use admin key. Secret from .env unless provided."""
    secret = secret if secret is not None else get_secret()
    if not secret:
        raise RuntimeError(f"{_ENV_SECRET} not set in .env")
    nonce = os.urandom(16)
    exp = int(time.time()) + ttl
    payload = f"{_b64e(nonce)}.{exp}"
    sig = _b64e(hmac.new(secret.encode("utf-8"), payload.encode("utf-8"), hashlib.sha256).digest())
    return f"{payload}.{sig}"


def _used_store_path() -> str:
    root = os.environ.get("HERMES_HOME") or os.path.join(os.path.expanduser("~"), ".hermes")
    return os.path.join(root, "irc_admin_used_keys.json")


def _load_used(path: str | None = None) -> dict:
    path = path or _used_store_path()
    if not os.path.isfile(path):
        return {}
    try:
        with open(path, encoding="utf-8") as fh:
            data = json.load(fh)
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError):
        return {}


def _save_used(data: dict, path: str | None = None) -> None:
    path = path or _used_store_path()
    os.makedirs(os.path.dirname(path), exist_ok=True)
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as fh:
        json.dump(data, fh, sort_keys=True)
    os.replace(tmp, path)


def validate(key: str, secret: str | None = None, now: int | None = None) -> tuple[bool, str]:
    """Validate a key. Returns (ok, reason_or_nickstore).

    On success the key is marked used (single-use). `now` overrides clock for tests.
    """
    secret = secret if secret is not None else get_secret()
    now = int(time.time()) if now is None else int(now)
    key = (key or "").strip()
    if not secret:
        return (False, "missing_secret")
    parts = key.split(".")
    if len(parts) != 3:
        return (False, "malformed")
    nonce_b64, exp_s, sig_b64 = parts
    try:
        exp = int(exp_s)
    except ValueError:
        return (False, "malformed_expiry")
    payload = f"{nonce_b64}.{exp_s}"
    expected = _b64e(hmac.new(secret.encode("utf-8"), payload.encode("utf-8"), hashlib.sha256).digest())
    if not hmac.compare_digest(expected, sig_b64):
        return (False, "bad_signature")
    if now > exp:
        return (False, "expired")
    # single-use: mark hash now, persist so restart doesn't allow replay
    digest = hashlib.sha256(key.encode("utf-8")).hexdigest()
    used = _load_used()
    if digest in used:
        return (False, "already_used")
    used[digest] = now
    _save_used(used)
    return (True, "ok")


if __name__ == "__main__":
    import sys
    if len(sys.argv) > 1 and sys.argv[1] == "issue":
        try:
            print(issue())
        except RuntimeError as e:
            print("ERROR:", e, file=sys.stderr)
            sys.exit(1)
    else:
        # self-test
        secret = os.urandom(32).hex()
        k = issue(secret)
        ok, why = validate(k, secret)
        assert ok == True, why
        ok2, why2 = validate(k, secret)  # replay -> reject
        assert ok2 is False and why2 == "already_used", why2
        # tamper
        parts = k.split(".")
        parts[0] = _b64e(os.urandom(16))
        ok3, why3 = validate(".".join(parts), secret)
        assert ok3 is False and why3 == "bad_signature", why3
        # expired
        old = issue(secret, ttl=-10)
        ok4, why4 = validate(old, secret, now=int(time.time()) + 30)
        assert ok4 is False and why4 == "expired", why4
        print("SELFTEST_OK")
