#!/bin/sh
# Takes the screenshots in docs/screenshots from a throwaway profile, with stand-ins for llama.cpp and Pi, so no model,
# download or personal chat is needed and every run looks the same.
#
#   packaging/dev/screenshots/run.sh [profile folder] [shot ...]
#
# The profile folder (default: /tmp/shoggoth-demo, a short path because paths show in the pictures) is rebuilt from scratch. Name shots to take only those (see shoot.mjs).
# Needs node and playwright-core (PLAYWRIGHT_CORE=/path/to/node_modules/playwright-core if it isn't installed where node finds it)
# and a Chromium (CHROMIUM=/path/to/chrome; by default the newest one Playwright downloaded). Leave SERVE_ONLY=1 to start the
# demo Shoggoth and keep it running for a look in a browser, without taking any pictures. OUT=<folder> saves them elsewhere.
set -eu
HERE=$(cd "$(dirname "$0")" && pwd)
REPO=$(cd "$HERE/../../.." && pwd)
ROOT=${1:-${TMPDIR:-/tmp}/shoggoth-demo}
[ $# -gt 0 ] && shift
PORT=${PORT:-13490}

if [ -e "$ROOT" ] && [ ! -e "$ROOT/.shoggoth-demo" ]; then
  echo "$ROOT exists and was not made by this script; choose another folder." >&2; exit 1
fi
rm -rf "$ROOT"
python3 "$HERE/seed.py" "$ROOT" >/dev/null
REAL_HOME=$HOME
export HOME="$ROOT/home" SHOGGOTH_DATA_DIR="$ROOT/data" SHOGGOTH_CONFIG_DIR="$ROOT/config" SHOGGOTH_LLAMACPP_DIR="$ROOT/no-bundled-build" \
       SHOGGOTH_PI="$HERE/demo_pi.py" SHOGGOTH_DEMO_DIR="$ROOT/demo" SHOGGOTH_AUTH=off SHOGGOTH_SCAN=off
python3 "$REPO/shoggoth/server.py" --port "$PORT" --no-browser --keep-running >"$ROOT/server.log" 2>&1 &
PID=$!
trap 'kill $PID 2>/dev/null; pkill -f "fake_llama_server.py" 2>/dev/null || true' EXIT INT TERM
i=0
until python3 -c "import urllib.request,sys; urllib.request.urlopen('http://127.0.0.1:$PORT/ui/ping', timeout=1)" 2>/dev/null; do
  i=$((i + 1)); [ $i -gt 60 ] && { echo "Shoggoth did not start; see $ROOT/server.log"; exit 1; }; sleep 0.5
done
echo "Demo Shoggoth on http://127.0.0.1:$PORT/ (profile $ROOT)"
if [ "${SERVE_ONLY:-}" = 1 ]; then wait $PID; exit 0; fi
HOME=$REAL_HOME node "$HERE/shoot.mjs" "http://127.0.0.1:$PORT/" "${OUT:-$REPO/docs/screenshots}" "$@"
