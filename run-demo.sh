#!/usr/bin/env bash
# Start the MCP server and the Opera backend with one shared configuration.
# Usage: ./run-demo.sh   (Ctrl+C stops both)
set -euo pipefail
here="$(cd "$(dirname "$0")" && pwd)"
backend="${OPERA_BACKEND_DIR:-$here/../opera-backend}"
set -a; . "$here/.env"; set +a
# Demo safety: without this override the backend falls back to the shared database
# named in its own env files, so refuse anything that is not on this machine.
if [[ ! "${OPERA_DB_URL:-}" =~ @(127\.0\.0\.1|localhost):[0-9]+/ ]]; then
  echo "Refusing to start: OPERA_DB_URL must point to a database on this machine." >&2
  exit 1
fi
"$here/.venv/bin/python" "$here/server.py" & mcp_pid=$!
trap 'kill $mcp_pid 2>/dev/null || true' EXIT
cd "$backend/src"
"$backend/.python310/bin/python" -m uvicorn app.main:app --host 127.0.0.1 --port 8001
