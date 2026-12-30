# Changelog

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
