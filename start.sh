#!/usr/bin/env bash
# PayApp Auditor — boots ONE server (FastAPI) on $PORT that serves both the
# JSON API (/api/*) and the built SPA from frontend/dist, so the app works
# end-to-end from a single origin (preview ships probe /api/health on $PORT).
# Secrets and DB path come from env vars; see .env.example.
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
cd "$ROOT"

# Load .env if present (SECRET_KEY, DB_PATH, etc.)
if [ -f "$ROOT/.env" ]; then
  set -a
  # shellcheck disable=SC1091
  . "$ROOT/.env"
  set +a
fi

PORT="${PORT:-8000}"
mkdir -p "$ROOT/data" "$ROOT/logs"

# Backend venv
if [ ! -d "$ROOT/.venv" ]; then
  python3 -m venv "$ROOT/.venv"
  "$ROOT/.venv/bin/pip" install -q -r "$ROOT/backend/requirements.txt"
fi

# Frontend deps + production build (served by FastAPI, same origin as /api)
if [ ! -d "$ROOT/frontend/node_modules" ]; then
  (cd "$ROOT/frontend" && npm install --no-audit --no-fund)
fi
if [ ! -f "$ROOT/frontend/dist/index.html" ]; then
  (cd "$ROOT/frontend" && npm run build)
fi

echo "PayApp Auditor running on http://0.0.0.0:$PORT (API + SPA, single origin)"
exec "$ROOT/.venv/bin/uvicorn" app.main:app --host 0.0.0.0 --port "$PORT" \
  --app-dir "$ROOT/backend"