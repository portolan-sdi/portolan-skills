#!/usr/bin/env bash
# Install the pinned chiitiler from npm once, then start it detached from this shell.
# Usage: start_server.sh   (honours PORT, default 13579)
# Only this machine can reach the server.
# Exits non-zero with the end of the log when the server does not answer.
set -euo pipefail

VERSION="${CHIITILER_VERSION:-2.1.1}"
CHIITILER_DIR="${CHIITILER_DIR:-/tmp/chiitiler-$VERSION}"
PORT="${PORT:-13579}"
HERE="$(cd "$(dirname "$0")" && pwd)"
LOG="${LOG:-/tmp/chiitiler-$PORT.log}"

health() {
    curl -s -o /dev/null -w '%{http_code}' --noproxy '*' --max-time 5 "http://127.0.0.1:$PORT/health" || true
}

if [ "$(health)" = "200" ]; then
    echo "chiitiler already answers on port $PORT"
    exit 0
fi

BIN="$CHIITILER_DIR/node_modules/.bin/chiitiler"
if [ ! -x "$BIN" ]; then
    mkdir -p "$CHIITILER_DIR"
    npm install --prefix "$CHIITILER_DIR" --silent --no-audit --no-fund \
        --ignore-scripts "chiitiler@$VERSION"
fi

# nohup and a background job outlive the shell on Linux and macOS.
# setsid does not exist on macOS. One process is enough for one batch, and
# CHIITILER_PROCESSES=0 would start one for each CPU.
# NODE_USE_ENV_PROXY makes Node's fetch honour HTTPS_PROXY.
CHIITILER_PORT="$PORT" CHIITILER_PROCESSES="${CHIITILER_PROCESSES:-1}" \
    NODE_USE_ENV_PROXY="${NODE_USE_ENV_PROXY:-1}" \
    nohup node --require "$HERE/localhost_only.cjs" "$BIN" > "$LOG" 2>&1 < /dev/null &
PID=$!
disown

for _ in $(seq 1 40); do
    if [ "$(health)" = "200" ]; then
        echo "health=200 pid=$PID port=$PORT log=$LOG"
        exit 0
    fi
    # Stop waiting as soon as the process has gone.
    kill -0 "$PID" 2>/dev/null || break
    sleep 1
done
echo "chiitiler $VERSION did not start on port $PORT with Node $(node --version)" >&2
tail -n 20 "$LOG" >&2
exit 1
