# Changelog

## 0.8.0
- **Export, sharing and hardening** (this release):
  - **CSV/PDF report export**: `GET /api/pay-apps/{id}/report.csv` and
    `GET /api/pay-apps/{id}/report.pdf` render the *persisted* findings —
    byte-for-byte the same rows the UI shows — with contract/pay-app
    context and severity.
    `backend/app/export.py` holds the pure formatters (CSV quoting,
    dependency-free PDF writer). Role-isolated like the rest of the API.
  - **Token share links**: `POST /api/pay-apps/{id}/share` mints a
    `token_urlsafe(24)` link (migration **0005**, reversible, additive);
    `GET /api/share/{token}` is public read-only and returns **410** once
    `SHARE_TTL_HOURS` (default 24h) elapses. The SPA adds a share panel on
    the pay app detail view plus an unauthenticated `/share/<token>` page.
  - **Rate limiting**: sliding-window middleware (`backend/app/ratelimit.py`)
    caps `/api/*` at `RATE_LIMIT_PER_MIN` (default 600) per client IP per
    60s; over the limit → **429 with `Retry-After`**. `/api/health` is
    exempt so monitoring pings are never throttled.
  - **Backup/restore**: `scripts/backup_db.py` (online SQLite backup API,
    integrity-checked output) and `scripts/restore_db.py` (moves any
    existing target aside to `.pre-restore`, integrity-checks the result).
    Verified: backup → restore into a fresh DB round-trips cleanly.
  - **No outbound HTTP**: the app makes zero external HTTP calls, so no
    timeout surface exists; all I/O is local (SQLite + static files).
  - **Single-server startup**: `start.sh` builds the SPA and serves API +
    UI from one FastAPI process on `$PORT` (same origin), fixing preview
    probes that expected `GET /api/health` on the ship port. `main.py`
    mounts `frontend/dist` with an index.html fallback for SPA routes like
    `/share/<token>`. Binds `0.0.0.0`, honors `$PORT`.
- Tests: +8 pytest (CSV matches on-screen findings, PDF non-empty, share
  mint/read/expire, rate-limit 429 + Retry-After, migration 0005
  reversibility, backup→restore into a fresh DB); 93 total, all green.

## 0.7.0
- Change orders & cost-to-complete forecasting (`backend/app/forecast.py`,
  pure functions): **EAC = billed to date + committed (approved COs) +
  remaining estimate**; variance = EAC − contract value, with an over-budget
  alert when the variance is positive. Negative COs are legal credits that
  lower committed value, contract value, and the forecast.
- Change order API: `GET/POST /api/contracts/{id}/change-orders`,
  `PUT/DELETE /api/change-orders/{id}`, `POST /api/change-orders/{id}/
  approve?approved=` (approval moves a CO into committed value and updates
  contract value + forecast immediately), `GET /api/contracts/{id}/forecast`.
  Office-role writes; subcontractors keep read-only access to their own.
- Migration **0004** (reversible, data-preserving): rebuilds `change_orders`
  without the `amount >= 0` CHECK (credits) and adds
  `contracts.remaining_estimate_cents`; downgrade restores the CHECK after
  the DB-file backup.
- Dashboard per-contract rows now carry `eac_cents`, `variance_cents`, and
  `over_budget`; the SPA shows a change-orders panel (approved/pending
  badges, approve/unapprove, credit rendering, add form) with a variance
  badge, plus per-contract variance badges on the project dashboard.
  Verified at 1280px and 390px: zero console errors, no horizontal overflow.
- Seed: SUB-100 gets a pending CO-002 and a $3,000 remaining estimate so the
  demo renders a live over-budget variance.
- Tests: +11 pytest (forecast identity, variance alert, negative credit,
  mid-project CO, approve transition, role isolation, duplicate rejection,
  migration 0004 reversibility); 85 total, all green.

## 0.6.0
- Audit report UI: pay app detail view with line-by-line SOV rows (budget,
  billed, over-budget badges, stored materials, includes-CO flag), waiver
  status badges, billed/retainage/net-due stats, and findings rendered with
  severity badges, rationale, and a **suggested fix** per finding; Run audit
  button re-runs the engine live.
- Every audit rule now ships a `suggestion` (actionable next step);
  persisted via migration **0003** (reversible: adds `audit_findings.
  suggestion` and `sov_lines.includes_change_order`, both dropped on
  downgrade with data preserved via the backup-first path).
- Project financial dashboard: `GET /api/projects/{id}/dashboard`
  (contract value, billed to date, retainage held, cost to complete,
  percent billed, per-contract rows, cash-flow series) reconciles exactly
  with the engine's rounding; role-isolated for subcontractors.
- SPA: dashboard stat cards + dependency-free SVG cash-flow chart on the
  project page; pay app cards now open the detail view. Verified at 1280px
  and 390px: zero console errors, zero failed requests, no horizontal
  overflow.
- Seed: SUB-100 gets a second draw (PA-002) with **three injected errors**
  (two over-billed lines + a change order double-counted via the new SOV
  flag); the seed runs the audit engine so findings render immediately.
- Tests: +5 pytest (dashboard reconciliation, cash-flow reconciliation,
  role isolation, 404, migration 0003 reversibility); 74 total. Also added
  `tests/conftest.py` pinning one fresh test DB per run (fixes stale-DB
  flakiness across modules).

## 0.5.0
- Lien waiver compliance tracker (`backend/app/waivers.py`): pure state
  rules for conditional/unconditional and partial/final waivers. Rules are
  encoded for CA, TX, NV, FL, AZ (plus a conservative default for unencoded
  states) and are runtime-configurable via `PUT /api/waiver-rules/{state}`
  (overrides persisted in `app_meta`). A final payment lacking a received
  unconditional waiver raises a high-severity (`error`) finding; missing
  conditional waivers on progress payments are `warn`; short waiver amounts
  are flagged.
- Migration 0002 (reversible, data-preserving): project `state` (drives the
  state rule), pay app `is_final`, waiver `scope` (partial/final).
- Waiver API: CRUD (`/api/contracts/{id}/lien-waivers`,
  `/api/lien-waivers/{id}`), idempotent CSV import with per-row errors
  (linked to pay apps by number), `GET /waiver-rules`,
  `GET /contracts/{id}/waiver-status`, `POST /contracts/{id}/waiver-audit`
  (persists findings onto the affected pay apps). Role-isolated: office
  roles write, subcontractors read only their own.
- SPA: lien waiver panel on the contract page (per-payment conditional/
  unconditional badges, state rule line, findings, waiver form, run waiver
  audit) and waiver badges on every pay app card. Verified at 1280px and
  390px with zero console errors and no horizontal overflow.
- Seed: project state CA; SUB-300's final draw intentionally lacks its
  unconditional waiver so the tracker demos a live high-severity finding.
- Tests: +13 pytest (pure rules across 5 states, overrides, CSV import
  linking/idempotency/row errors, rules endpoint, role isolation, migration
  0002 reversibility); 69 total.

## 0.4.0
- Audit engine v1 (`backend/app/audit.py`): pure rules engine (no DB, no
  side effects) recomputing totals, retainage and net due; seven rules with
  documented rationale — `NEGATIVE_AMOUNT`, `LINE_OVER_BILLED`,
  `TOTAL_MISMATCH`, `RETAINAGE_MISMATCH`, `NET_DUE_MISMATCH`,
  `CO_DOUBLE_COUNT`, `MATERIAL_DOUBLE_BILL`. A clean pay app yields zero
  findings; 500 lines audit in well under 100ms.
- `POST /api/pay-apps/{id}/audit` runs the engine and persists findings
  (replaced per run); `GET /api/pay-apps/{id}/findings` lists them.
  Role-isolated like all draw endpoints.
- SPA: pay app cards show a Run audit button with persisted findings
  (severity-coloured), clean badge when zero.
- Tests: +15 pytest (pure-rule injection per error class, clean zero,
  purity/perf, API wiring + role isolation); 55 total.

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
- run #7: Pay application intake: CSV/XLSX import plus manual entry
- run #8: Audit engine v1 — pure rules, findings API, SPA audit panel
- run #8: Audit engine v1: arithmetic, overbilling and duplicate detection
- run #9: Lien waiver compliance tracker
- run #10: Audit report UI and project dashboard
- run #12: Change orders and cost-to-complete forecasting
- run #16: Export, sharing and hardening
- run #17: Fix /api/health preview check
