#!/usr/bin/env bash
# Start the expense agent service (LangChain agents + MCP tools) and the Opera backend with one shared configuration.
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
# Demo bills stay on this machine: with this folder set, the backend uploads nothing to S3.
export EXPENSE_AGENT_LOCAL_STORAGE_DIR="${EXPENSE_AGENT_LOCAL_STORAGE_DIR:-$here/local_bills}"
# No error mails from this machine: the local database lacks tables other Opera pages need, and every
# such failure would mail the team and freeze the server for seconds while sending.
export OPERA_RECEPIENTS_MAIL=""
# The demo shows the steps behind every answer. Leave this unset in production.
export EXPENSE_AGENT_SHOW_ACTIVITY="${EXPENSE_AGENT_SHOW_ACTIVITY:-1}"
# The agents call the model. Without a key in .env, use the one the backend already has.
if [[ -z "${GROQ_API_KEY:-}" ]]; then
  GROQ_API_KEY="$(sed -nE 's/^GROQ_API_KEY[[:space:]]*=[[:space:]]*//p' "$backend/src/app/environments/.env.${profile:-dev}" | tr -d "\"'\r" | head -1)"
  export GROQ_API_KEY
fi
"$here/.venv/bin/python" "$here/server.py" & agent_pid=$!
trap 'kill $agent_pid 2>/dev/null || true' EXIT
cd "$backend/src"
"$backend/.python310/bin/python" -m uvicorn app.main:app --host 127.0.0.1 --port 8001
