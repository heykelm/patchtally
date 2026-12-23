#!/bin/bash
set -eu
cd "$(dirname "$0")"
umask 077
if [[ ! -x .venv/bin/python || ! -f web/dist/index.html ]]; then
  echo "Setup required. See dashboard/README.md."
  exit 1
fi
mkdir -p .pilot
export ORCHESTRATOR_DATABASE_URL="sqlite:///./.pilot/local.db"
export ORCHESTRATOR_LEDGER=.pilot/simulation.jsonl
export ORCHESTRATOR_API_TOKEN="$(.venv/bin/python -c 'import secrets; print(secrets.token_urlsafe(32))')"
export ORCHESTRATOR_ALLOWED_AGENTS=mock WORKER_MODE=mock
export ORCHESTRATOR_WATCH_INTERVAL_S="${ORCHESTRATOR_WATCH_INTERVAL_S:-20}"
export ORCHESTRATOR_NATIVE_NOTIFICATIONS="${ORCHESTRATOR_NATIVE_NOTIFICATIONS:-1}"
# Start empty by default (no personal repos, no ~/Downloads auto-discovery).
# Users add only the repositories they want via the Browse button (saved in .pilot/projects.json).
export ORCHESTRATOR_ALLOWED_PROJECTS="${ORCHESTRATOR_ALLOWED_PROJECTS:-}"
export ORCHESTRATOR_PROJECT_PATHS="${ORCHESTRATOR_PROJECT_PATHS:-}"
unset TELEGRAM_WEBHOOK_SECRET TELEGRAM_ALLOWED_CHAT_IDS TELEGRAM_ALLOWED_USER_IDS
.venv/bin/python -m uvicorn app.main:create_app --factory --host 127.0.0.1 --port 8724 --no-access-log &
api=$!
cleanup() {
  if [[ -n "${worker:-}" ]]; then kill "$worker" 2>/dev/null || true; fi
  kill "$api" 2>/dev/null || true
}
trap cleanup EXIT
trap 'exit 0' INT TERM
for i in {1..50}; do
  kill -0 "$api" 2>/dev/null || exit 1
  if curl --noproxy '*' -sf http://127.0.0.1:8724/health >/dev/null; then break; fi
  sleep 0.2
done
curl --noproxy '*' -sf http://127.0.0.1:8724/health >/dev/null
kill -0 "$api"
.venv/bin/python -m app.mock_worker &
worker=$!
printf '\nPatchTally · Local Dashboard\nhttp://127.0.0.1:8724\nToken to paste in browser\n%s\n\nCtrl+C to stop.\n' "$ORCHESTRATOR_API_TOKEN"
if [[ "${PT_OPEN_BROWSER:-1}" == 1 ]]; then open http://127.0.0.1:8724; fi
wait "$api"
