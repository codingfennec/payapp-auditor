"""Application configuration sourced exclusively from environment variables."""
import os
import secrets
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent.parent  # backend/


def _env(name: str, default: str | None = None) -> str:
    value = os.environ.get(name)
    if value is None:
        if default is None:
            raise RuntimeError(f"{name} environment variable is required")
        return default
    return value


SECRET_KEY: str = os.environ.get("SECRET_KEY") or secrets.token_urlsafe(32)
DB_PATH: str = os.environ.get("DB_PATH", str(BASE_DIR.parent / "data" / "payapp.db"))
DATABASE_URL: str = os.environ.get("DATABASE_URL") or f"sqlite:///{DB_PATH}"
API_PORT: int = int(os.environ.get("API_PORT", "8000"))
VERSION: str = os.environ.get("APP_VERSION", "0.8.0")

# Read-only share links expire after this many hours (env-tunable).
SHARE_TTL_HOURS: float = float(os.environ.get("SHARE_TTL_HOURS", "24"))
# Sliding-window API rate limit: requests per minute per client IP.
RATE_LIMIT_PER_MIN: int = int(os.environ.get("RATE_LIMIT_PER_MIN", "600"))
# Any outbound HTTP client in this app must pass an explicit timeout; this is
# the shared default so no call can hang forever.
HTTP_TIMEOUT_SECONDS: float = float(os.environ.get("HTTP_TIMEOUT_SECONDS", "10"))