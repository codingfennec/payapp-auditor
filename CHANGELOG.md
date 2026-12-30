# Changelog

## 0.1.0
- Scaffold: FastAPI + SQLAlchemy/SQLite backend, React (Vite) SPA.
- `GET /api/health` returns `{status, db, version}`.
- `./start.sh` boots API on :8000 and SPA on :5173 (Vite proxies `/api`).
- pytest smoke test for `/api/health`.
- Secrets/DB path from env vars only (`SECRET_KEY`, `DB_PATH`, `.env.example`).