# PayApp Auditor

Subcontractor draw review & lien waiver compliance.

## Stack

- **Backend**: FastAPI + SQLAlchemy/SQLite (`backend/`)
- **Frontend**: React + Vite SPA (`frontend/`)
- **One start script**: `./start.sh` boots a single FastAPI server on **`$PORT`** (default :8000) that serves both the JSON API (`/api/*`) and the built SPA from `frontend/dist` — one origin, so `/api/health` and the UI always live on the same port (required for preview ship probes).

## Quickstart

```bash
cp .env.example .env   # set SECRET_KEY; DB path comes from DB_PATH (default data/payapp.db)
./start.sh             # builds the SPA and serves API + UI on :8000 (or $PORT)
```

Open http://localhost:8000 — the dashboard shows API/DB health.

**Stop**: Ctrl-C in the terminal running `./start.sh`.

## API

- `GET /api/health` → `{"status": "ok", "db": "ok", "version": "0.8.0"}` (public, exempt from rate limiting)
- `POST /api/auth/register`, `POST /api/auth/login`, `GET /api/auth/me`
- Protected (`Authorization: Bearer <token>`): `GET /api/projects`,
  `GET /api/projects/{id}/contracts`, `GET /api/contracts/{id}`,
  `GET /api/pay-apps`, `GET /api/pay-apps/{id}`
- CRUD (office roles only): `POST/PUT/DELETE /api/projects[/{id}]`,
  `POST /api/projects/{id}/contracts`, `PUT/DELETE /api/contracts/{id}`,
  `GET/POST /api/contracts/{id}/sov`, `PUT/DELETE /api/sov-lines/{id}`
- `GET /api/contracts/{id}/totals` → SOV total, contract value (original +
  approved change orders), retainage in cents, difference, and
  `within_tolerance` (1% of contract value, minimum $1). Money is integer
  cents everywhere; SOV line budgets must be ≥ 0.
- Pay app intake: `POST /api/contracts/{id}/pay-apps/import/preview`
  (CSV/XLSX, no writes) and `POST /api/contracts/{id}/pay-apps/import`
  (idempotent on contract + app number + period; malformed rows reported
  with row numbers, batch continues). Manual entry:
  `POST /api/contracts/{id}/pay-apps` with the same idempotency key.
  Expected CSV columns: `pay_app_number, period_start, period_end, line,
  description, scheduled_value, completed_to_date, stored_materials`
  (money as dollars; `change_order` optional).
- Audit engine v1 (pure rules, `backend/app/audit.py`):
  `POST /api/pay-apps/{id}/audit` runs the rules and persists findings
  (replaced on each run); `GET /api/pay-apps/{id}/findings` lists them.
  Rules — each with a documented rationale in the module docstring:
  `NEGATIVE_AMOUNT` (error), `LINE_OVER_BILLED` (error),
  `TOTAL_MISMATCH` (error), `RETAINAGE_MISMATCH` (error),
  `NET_DUE_MISMATCH` (error), `CO_DOUBLE_COUNT` (error),
  `MATERIAL_DOUBLE_BILL` (warn). A clean pay app yields zero findings.
  Every finding carries a `suggestion` — the actionable correction to show
  the reviewer.
- Project financial dashboard: `GET /api/projects/{id}/dashboard` →
  contract value, billed to date (per-SOV-line max across pay apps),
  retainage held (engine's half-up cents rounding), cost to complete,
  percent billed, per-contract breakdown (each row carries `eac_cents`,
  `variance_cents`, `over_budget`), and a cash-flow series
  (per-draw cumulative billed, ordered by period). Role-isolated.
- Change orders & forecasting (`backend/app/forecast.py`):
  - `GET/POST /api/contracts/{id}/change-orders` (list with committed/
    unapproved totals; create with `approved` flag — negative amounts are
    legal credits), `PUT/DELETE /api/change-orders/{id}`,
    `POST /api/change-orders/{id}/approve?approved=` (approval moves the CO
    into committed value, updating contract value and forecast live).
  - `GET /api/contracts/{id}/forecast` → **EAC = billed to date +
    committed (approved COs) + remaining estimate**, contract value,
    variance, and `over_budget` (variance > 0). `remaining_estimate_cents`
    is set on the contract (`PUT /api/contracts/{id}`).
- Lien waiver tracker (`backend/app/waivers.py`): configurable per-state
  rules (CA, TX, NV, FL, AZ encoded; conservative default otherwise) over
  conditional/unconditional and partial/final waivers linked to pay apps.
  - `GET/POST /api/contracts/{id}/lien-waivers`,
    `PUT/DELETE /api/lien-waivers/{id}` (idempotent upsert per
    pay app + type + scope; office roles write).
  - `POST /api/contracts/{id}/lien-waivers/import` — CSV
    (`pay_app_number, waiver_type, scope, amount, received, executed_date`),
    idempotent, per-row errors, linked to pay apps by number.
  - `GET /api/waiver-rules`, `PUT /api/waiver-rules/{state}` (overrides
    persisted in `app_meta`).
  - `GET /api/contracts/{id}/waiver-status` → per-payment conditional/
    unconditional status + findings; `POST /api/contracts/{id}/waiver-audit`
    persists findings onto the affected pay apps. A final payment lacking a
    received unconditional waiver is an **error**-severity finding.
- Export & share (0.8.0):
  - `GET /api/pay-apps/{id}/report.csv` and `GET /api/pay-apps/{id}/report.pdf`
    render the persisted findings — the same rows the UI shows — with
    contract/pay-app context, severity, and suggested fixes. Role-isolated
    (subcontractors get 403 on other companies' draws).
  - `POST /api/pay-apps/{id}/share` mints a read-only token link
    (`SHARE_TTL_HOURS`, default 24h); `GET /api/share/{token}` is public,
    unauthenticated, and returns **410** once expired. The SPA renders
    `/share/<token>` as a standalone report page.
- Rate limiting: sliding-window middleware over `/api/*` —
  `RATE_LIMIT_PER_MIN` (default 600) requests per 60s per client IP.
  Over the limit → **429** with a `Retry-After` header. `/api/health` exempt.
- No outbound HTTP calls anywhere in the app (all I/O is local SQLite +
  static files), so there is no external-timeout surface.

## Backup & restore

```bash
.venv/bin/python scripts/backup_db.py                    # → data/backups/payapp-<ts>.db (integrity-checked)
.venv/bin/python scripts/restore_db.py data/backups/payapp-<ts>.db [target.db]
```

Restore moves any existing target aside to `<target>.pre-restore` first and
runs `PRAGMA integrity_check` on the result, so a restore is never a
one-way door and always lands on a consistent DB.

## Auth & roles

- Passwords are hashed with **argon2id** — never stored in plaintext.
- Session tokens are HMAC-SHA256 signed with `SECRET_KEY` (env only), 12h
  expiry; invalid/expired/tampered tokens are rejected with **401**.
- Roles: `owner`, `pm`, `accountant`, `subcontractor`. Subcontractors see only
  their own contracts and draws; touching another company's pay app returns
  **403**. owner/pm/accountant see everything.

Demo logins (password `demo-password-not-a-secret`):
`owner@payapp.demo`, `pm@payapp.demo`, `accountant@payapp.demo`,
`acme@payapp.demo`, `delta@payapp.demo`, `summit@payapp.demo`.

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
| `SECRET_KEY` | Signs session tokens (HMAC) | generated random (dev) |
| `DB_PATH` | SQLite file path | `data/payapp.db` |
| `API_PORT` | API port | `8000` |
| `UI_PORT` | SPA port | `5173` |
| `APP_VERSION` | Version reported by `/api/health` | `0.8.0` |
| `SHARE_TTL_HOURS` | Share-link lifetime | `24` |
| `RATE_LIMIT_PER_MIN` | API requests/min/IP (429 + Retry-After when exceeded) | `600` |
| `BACKUP_DIR` | Where `backup_db.py` writes | `data/backups/` |

`.env` is gitignored; commit changes to `.env.example`.

## Tests

```bash
python3 -m venv .venv && .venv/bin/pip install -r backend/requirements.txt pytest
.venv/bin/python -m pytest backend/tests -q
```

## Layout

```
backend/app/     FastAPI app (config, db, models, main)
backend/tests/   pytest suite (93 tests, all green)
frontend/        Vite React SPA
scripts/         backup_db.py, restore_db.py (integrity-checked)
start.sh         single start script (API + SPA, binds 0.0.0.0:$PORT)
logs/            api.log, ui.log
data/            SQLite database + backups/ (gitignored)
```