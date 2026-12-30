# Changelog

## 0.3.0
- Pay application intake: CSV/XLSX import with column mapping (line,
  description, scheduled value, completed to date, stored materials,
  change order) plus a preview step showing every parsed row.
- Idempotent re-import keyed on contract + pay app number + period:
  matching pay apps are updated (lines replaced), never duplicated.
- Per-row error report with 1-based row numbers; malformed rows are
  skipped without aborting the batch (unknown SOV lines, bad money,
  missing required fields).
- Manual pay app entry (same idempotency key) for office roles.
- SPA: import panel on the contract page (file preview table with error
  highlighting, manual entry form), responsive, zero console errors.
- Tests: +9 pytest against committed CSV and XLSX fixtures (40 total).

## 0.2.2
- Project/contract/SOV CRUD: create, read, update, delete for projects,
  contracts, and schedule-of-values lines (office roles; subcontractors
  read-only, own contracts only).
- Computed totals per contract: SOV total = sum of line budgets; contract
  value = original amount + approved change orders; retainage rounded to
  cents (half-up); reconciliation flagged within 1% tolerance (min $1).
- Every mutation response carries fresh totals, and the SPA recomputes the
  totals panel immediately on edit (optimistic, rolled back on error).
- SPA drill-down: projects → contracts → SOV editor with running totals,
  responsive at 390px and desktop, zero console errors / no horizontal overflow.
- Tests: +8 pytest (reconciliation, out-of-tolerance, immediate recompute,
  cent rounding, zero values, negative rejection, conflicts, role isolation).

## 0.2.1
- Auth: register/login with argon2id password hashing (never plaintext).
- HMAC-signed session tokens (env `SECRET_KEY`, 12h expiry); invalid/expired/
  tampered tokens rejected with 401.
- Role permissions: owner/pm/accountant see all contracts and draws;
  subcontractors only their own (403 on another company's pay app).
- Protected routes: `/api/projects`, `/api/contracts`, `/api/pay-apps`.
- SPA: login/register screen, role-aware dashboard (pay apps, contracts,
  projects tabs), responsive at 390px and desktop, zero console errors.
- Tests: 23 pytest covering hash format, token rejection, and per-role
  allowed/denied routes.

## 0.2.0
- Core domain schema: users, projects, contracts, sov_lines, change_orders,
  pay_apps, pay_app_lines, lien_waivers, audit_findings, imports.
- Reversible migrations (`backend/app/migrations.py`) with `schema_migrations`
  tracking; downgrade backs up the DB file to `data/backups/` first.
- All money columns are integer cents; FK enforcement via per-connection pragma.
- Seed script: demo project with 3 subcontracts (SOV, pay apps, waivers, CO),
  auto-seeded on first boot of an empty database.
- Tests: migration up/down round-trip, backup creation, FK integrity,
  cents accuracy, seed coherence and idempotency.

## 0.1.0
- Scaffold: FastAPI + SQLAlchemy/SQLite backend, React (Vite) SPA.
- `GET /api/health` returns `{status, db, version}`.
- `./start.sh` boots API on :8000 and SPA on :5173 (Vite proxies `/api`).
- pytest smoke test for `/api/health`.
- Secrets/DB path from env vars only (`SECRET_KEY`, `DB_PATH`, `.env.example`).
- run #3: Core domain schema with reversible migrations
- run #5: Auth, sessions and role permissions
- run #6: Project, contract and schedule-of-values management
