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
VERSION: str = os.environ.get("APP_VERSION", "0.7.0")