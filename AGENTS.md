# PayApp Auditor — workspace conventions

## Stack
- Backend: FastAPI + SQLAlchemy/SQLite (`backend/app`), argon2 auth, HMAC session tokens.
- Frontend: React 18 + Vite SPA (`frontend/src`), plain CSS (`styles.css`).
- **Single server**: `./start.sh` builds the SPA and runs one uvicorn on `$PORT`
  serving `/api/*` and `frontend/dist` from the same origin. Never split API and
  UI onto different ports in the shipped configuration.

## Conventions
- Money is stored in integer cents; all API payloads expose dollars.
- Secrets only from env vars (`.env` gitignored; commit `.env.example`).
- Migrations live in `backend/app/migrations.py`, numbered, reversible.
- Audit/forecast/waiver logic is pure functions in `backend/app/*.py` with unit tests.
- Tests: `.venv/bin/python -m pytest backend/tests -q` (must stay green).
- UI must work at 375–390px and desktop with zero horizontal overflow and no console errors.

## Design language
See `DESIGN.md`. Palette, typography, and tone are construction-finance specific;
do not introduce generic template styling.