#!/usr/bin/env bash
# PayApp Auditor — boots the FastAPI backend (:8000) and the Vite React SPA (:5173).
# Secrets and DB path come from env vars; see .env.example.
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
cd "$ROOT"

# Load .env if present (SECRET_KEY, DB_PATH, API_PORT, etc.)
if [ -f "$ROOT/.env" ]; then
  set -a
  # shellcheck disable=SC1091
  . "$ROOT/.env"
  set +a
fi

API_PORT="${API_PORT:-8000}"
# Honor the launcher's $PORT for the SPA (explicit UI_PORT still wins).
UI_PORT="${UI_PORT:-${PORT:-5173}}"
mkdir -p "$ROOT/data" "$ROOT/logs"

# Backend venv
if [ ! -d "$ROOT/.venv" ]; then
  python3 -m venv "$ROOT/.venv"
  "$ROOT/.venv/bin/pip" install -q -r "$ROOT/backend/requirements.txt"
fi

# Frontend deps
if [ ! -d "$ROOT/frontend/node_modules" ]; then
  (cd "$ROOT/frontend" && npm install --no-audit --no-fund)
fi

cleanup() {
  [ -n "${API_PID:-}" ] && kill "$API_PID" 2>/dev/null || true
  [ -n "${UI_PID:-}" ] && kill "$UI_PID" 2>/dev/null || true
}
trap cleanup EXIT INT TERM

echo "Starting API on :$API_PORT ..."
"$ROOT/.venv/bin/uvicorn" app.main:app --host 0.0.0.0 --port "$API_PORT" \
  --app-dir "$ROOT/backend" > "$ROOT/logs/api.log" 2>&1 &
API_PID=$!

echo "Starting SPA on :$UI_PORT ..."
(cd "$ROOT/frontend" && npm run dev -- --host 0.0.0.0 --port "$UI_PORT") > "$ROOT/logs/ui.log" 2>&1 &
UI_PID=$!

echo "PayApp Auditor running: API http://localhost:$API_PORT  SPA http://localhost:$UI_PORT"
wait -n "$API_PID" "$UI_PID"