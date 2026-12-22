#!/usr/bin/env bash
# Runs the API and the web page together, reachable from this computer only.
# Usage: bash run-local.sh    Stop with Ctrl+C.
set -euo pipefail
cd "$(dirname "${BASH_SOURCE[0]}")"

API_PORT=${API_PORT:-22815}
WEB_PORT=${WEB_PORT:-22814}
VENV="$PWD/artifacts/trading-intelligence/backend/.venv"

fail() { echo "Error: $*" >&2; exit 1; }

command -v python3 >/dev/null || fail "Python 3.11 or newer is needed."
python3 -c 'import sys; sys.exit(sys.version_info < (3, 11))' || fail "Python 3.11 or newer is needed."
command -v node >/dev/null || fail "Node.js 22.12 or newer is needed."
node -e 'const [a,b]=process.versions.node.split(".").map(Number); process.exit(a>22||(a===22&&b>=12)?0:1)' ||
  fail "Node.js 22.12 or newer is needed."
if command -v pnpm >/dev/null; then PNPM=(pnpm); else PNPM=(npx --yes pnpm@10); fi

echo "Installing dependencies (the first run takes longer)..."
[ -x "$VENV/bin/pip" ] || python3 -m venv --clear "$VENV" ||
  fail "could not create a Python environment. On Ubuntu/Debian: sudo apt install python3-venv"
"$VENV/bin/pip" install -q --disable-pip-version-check -r artifacts/trading-intelligence/backend/requirements.txt
"${PNPM[@]}" install --frozen-lockfile

(cd artifacts/trading-intelligence/backend &&
  exec "$VENV/bin/python" -m uvicorn app.main:app --host 127.0.0.1 --port "$API_PORT") &
api=$!
trap 'kill "$api" 2>/dev/null || true' EXIT
trap 'exit 130' INT
trap 'exit 143' TERM

for _ in $(seq 60); do
  kill -0 "$api" 2>/dev/null || fail "the API did not start. Is port $API_PORT already in use?"
  "$VENV/bin/python" -c "import urllib.request as u; u.urlopen('http://127.0.0.1:$API_PORT/api/trading/healthz', timeout=1)" 2>/dev/null && break
  sleep 0.5
done

echo "Open http://localhost:$WEB_PORT"
cd artifacts/trading-intelligence
PORT=$WEB_PORT API_URL="http://127.0.0.1:$API_PORT" node_modules/.bin/vite --config vite.config.ts
