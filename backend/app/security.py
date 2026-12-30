"""Password hashing (argon2), signed session tokens, and role permissions.

Passwords are NEVER stored in plaintext — argon2id hashes only. Session
tokens are HMAC-SHA256 signed with the ``SECRET_KEY`` env var; nothing is
hardcoded. Roles: owner, pm, accountant, subcontractor (plus legacy auditor).
"""
from __future__ import annotations

import base64
import hashlib
import hmac
import json
import time

from argon2 import PasswordHasher
from argon2.exceptions import InvalidHashError, VerifyMismatchError

from .config import SECRET_KEY

ROLE_OWNER = "owner"
ROLE_PM = "pm"
ROLE_ACCOUNTANT = "accountant"
ROLE_SUBCONTRACTOR = "subcontractor"
ROLE_AUDITOR = "auditor"

ROLES = (ROLE_OWNER, ROLE_PM, ROLE_ACCOUNTANT, ROLE_SUBCONTRACTOR, ROLE_AUDITOR)

# Roles that may see every company's contracts/draws. Subcontractors see only
# their own (enforced in routes, not here).
FULL_ACCESS_ROLES = frozenset({ROLE_OWNER, ROLE_PM, ROLE_ACCOUNTANT, ROLE_AUDITOR})

_hasher = PasswordHasher()

MIN_PASSWORD_LENGTH = 8
SESSION_TTL_SECONDS = 60 * 60 * 12  # 12h


def hash_password(password: str) -> str:
    """argon2id hash — the stored value always starts with ``$argon2``."""
    return _hasher.hash(password)


def verify_password(password: str, password_hash: str) -> bool:
    try:
        return _hasher.verify(password_hash, password)
    except (VerifyMismatchError, InvalidHashError):
        return False


def _b64(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).decode().rstrip("=")


def _unb64(text: str) -> bytes:
    padding = "=" * (-len(text) % 4)
    return base64.urlsafe_b64decode(text + padding)


def create_token(user_id: int, role: str, ttl: int = SESSION_TTL_SECONDS) -> str:
    """HMAC-signed token: ``base64(payload).base64(signature)``."""
    payload = {
        "sub": user_id,
        "role": role,
        "iat": int(time.time()),
        "exp": int(time.time()) + ttl,
    }
    body = _b64(json.dumps(payload, separators=(",", ":")).encode())
    sig = hmac.new(SECRET_KEY.encode(), body.encode(), hashlib.sha256).digest()
    return f"{body}.{_b64(sig)}"


def decode_token(token: str) -> dict | None:
    """Return the payload if signature and expiry are valid, else None."""
    try:
        body, sig = token.split(".", 1)
        expected = hmac.new(SECRET_KEY.encode(), body.encode(), hashlib.sha256).digest()
        if not hmac.compare_digest(expected, _unb64(sig)):
            return None
        payload = json.loads(_unb64(body))
    except (ValueError, json.JSONDecodeError):
        return None
    if payload.get("exp", 0) < time.time():
        return None
    return payload