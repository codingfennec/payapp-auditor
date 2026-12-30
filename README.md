# PayApp Auditor

Subcontractor draw review & lien waiver compliance.

## Stack

- **Backend**: FastAPI + SQLAlchemy/SQLite (`backend/`)
- **Frontend**: React + Vite SPA (`frontend/`)
- **One start script**: `./start.sh` boots API on **:8000** and SPA on **:5173** (Vite proxies `/api` to the API).

## Quickstart

```bash
cp .env.example .env   # set SECRET_KEY; DB path comes from DB_PATH (default data/payapp.db)
./start.sh             # boots API (:8000) and SPA (:5173)
```

Open http://localhost:5173 — the dashboard shows API/DB health.

**Stop**: Ctrl-C in the terminal running `./start.sh` (both processes are trapped and terminated).

## API

- `GET /api/health` → `{"status": "ok", "db": "ok", "version": "0.1.0"}`

## Database & migrations

- Schema is managed by reversible SQL migrations in `backend/app/migrations.py`
  (`schema_migrations` table tracks applied ids).
- Money is stored as **integer cents** everywhere (`*_cents` columns) — never floats.
- Foreign keys are enforced per connection (`PRAGMA foreign_keys=ON`).
- `downgrade()` copies the DB file to `data/backups/` before dropping anything,
  so a rollback is never destructive.
- A fresh database is auto-seeded with a demo project: 3 subcontracts, SOV lines,
  pay apps, change orders, and lien waivers — internally consistent by construction.

```bash
PYTHONPATH=backend .venv/bin/python -m app.seed        # seed demo data
PYTHONPATH=backend .venv/bin/python -c "from app.db import engine; from app.migrations import downgrade; print(downgrade(engine, 'data/payapp.db'))"
```

## Configuration (env only — nothing hardcoded)

| Var | Purpose | Default |
| --- | --- | --- |
| `SECRET_KEY` | App secret | generated random (dev) |
| `DB_PATH` | SQLite file path | `data/payapp.db` |
| `API_PORT` | API port | `8000` |
| `UI_PORT` | SPA port | `5173` |
| `APP_VERSION` | Version reported by `/api/health` | `0.1.0` |

`.env` is gitignored; commit changes to `.env.example`.

## Tests

```bash
python3 -m venv .venv && .venv/bin/pip install -r backend/requirements.txt pytest
.venv/bin/python -m pytest backend/tests -q
```

## Layout

```
backend/app/     FastAPI app (config, db, models, main)
backend/tests/   pytest smoke tests
frontend/        Vite React SPA
start.sh         single start script (API + SPA)
logs/            api.log, ui.log
data/            SQLite database (gitignored)
```