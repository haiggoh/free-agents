#!/bin/bash
# la-local-fallback-up.sh — start the shared local last-resort server if it is down (0.93.0).
#
# Called by la_proxy_hooks.py when a request reaches the local chain member and the
# server is not answering. Concurrent callers serialize on an flock'd lock (kernel
# flock via a stdlib-python wrapper — macOS has no flock(1)); whoever finds the
# server up exits 0 without starting anything. NEVER restarts a running server and
# NEVER stops one — stopping is the user's call. Readiness = one real generation
# (max_tokens 1), never /v1/models alone (repo memory: readiness rule).
#
# Usage: la-local-fallback-up.sh [--check]
#   --check  exit 0 iff /v1/models answers; no side effects beyond reading config
# Exit: 0 up / started-and-ready · 1 down (--check) · 3 refused (config/RAM preflight)
#       4 omlx missing · 5 lock timeout · 6 server did not come up · 7 generation failed
# Reads: bin/local-fallback-config.py (the single source). Env: LA_LOCAL_FALLBACK_CONFIG
#        (path override), LA_LOCAL_FALLBACK_LOCK_TIMEOUT (default 300 s).

set -u
SELF="${BASH_SOURCE[0]:-$0}"
while [ -h "$SELF" ]; do
    d="$(cd -P "$(dirname "$SELF")" && pwd)"; SELF="$(readlink "$SELF")"
    case "$SELF" in /*) ;; *) SELF="$d/$SELF" ;; esac
done
BIN="$(cd -P "$(dirname "$SELF")" && pwd)"
READER="$BIN/local-fallback-config.py"
cfg() { python3 "$READER" --field "$1"; }

PORT="$(cfg port)" || exit 3
BASE_URL="$(cfg base_url)" || exit 3
MODEL_ID="$(cfg model_id)" || exit 3
RAM_ALIAS="$(cfg ram_alias)" || exit 3
STATE_DIR="$(cfg state_dir)" || exit 3
LOG_NAME="$(cfg log)"; LOG_NAME="${LOG_NAME:-start.log}"
STATE_DIR="${STATE_DIR/#\~/$HOME}"

if [ -z "$PORT" ] || [ -z "$BASE_URL" ] || [ -z "$STATE_DIR" ]; then
    echo "la-local-fallback-up: local fallback config is incomplete (port/base_url/state_dir)" >&2
    exit 3
fi

MODELS_URL="$BASE_URL/models"
OMLX_DIR="$STATE_DIR/omlx"
MODELS_DIR="$STATE_DIR/models"
LOCK="$STATE_DIR/local-fallback.lock"
PIDFILE="$STATE_DIR/omlx.pid"
SERVER_LOG="$STATE_DIR/omlx-serve.log"
START_LOG="$STATE_DIR/$LOG_NAME"
LOCK_TIMEOUT="${LA_LOCAL_FALLBACK_LOCK_TIMEOUT:-300}"

log_line() { printf '%s %s\n' "$(date -u +%Y-%m-%dT%H:%M:%SZ)" "$1" >> "$START_LOG"; }

models_up() {
    local code
    code="$(curl -m 2 -so /dev/null -w '%{http_code}' "$MODELS_URL" 2>/dev/null)"
    [ "$code" = "200" ]
}

if [ "${1:-}" = "--help" ] || [ "${1:-}" = "-h" ]; then
    sed -n '2,20p' "$SELF"
    exit 0
fi

if [ "${1:-}" = "--check" ]; then
    if models_up; then exit 0; fi
    exit 1
fi

mkdir -p "$STATE_DIR"

# --- exclusive lock, held until this process exits -------------------------------
# macOS has no flock(1): a stdlib-python wrapper takes the kernel flock and
# execv's this script with the fd still open, so the lock lives exactly as long
# as the start attempt. A dead holder's lock is reclaimed by the kernel.
if [ "${LA_LOCAL_FALLBACK_LOCKED:-}" != "1" ]; then
    python3 - "$LOCK" "$LOCK_TIMEOUT" "$SELF" <<'PYEOF'
import fcntl, os, sys, time
lock, timeout, script = sys.argv[1], float(sys.argv[2]), sys.argv[3]
fd = os.open(lock, os.O_CREAT | os.O_RDWR, 0o600)
deadline = time.time() + timeout
while True:
    try:
        fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        break
    except OSError:
        if time.time() >= deadline:
            print("la-local-fallback-up: timed out waiting for the local-fallback lock",
                  file=sys.stderr)
            sys.exit(5)
        time.sleep(0.2)
# Pin the lock to fd 9 so it survives the execv below — and ONLY there: the
# script closes fd 9 in every long-lived child (nohup'd server), or a server
# running for days would hold the fallback lock forever.
os.dup2(fd, 9)
os.set_inheritable(9, True)
os.environ["LA_LOCAL_FALLBACK_LOCKED"] = "1"
os.execv(script, [script])
PYEOF
    exit "$?"   # reached only when the python failed (timeout = 5)
fi

if models_up; then
    # A concurrent caller (holding the lock until now) already started it. Idempotent.
    exit 0
fi

# --- RAM preflight: refuse BEFORE loading, never kill anything -------------------
PREFLIGHT="$(command -v la-ram-preflight.sh || true)"
[ -n "$PREFLIGHT" ] || PREFLIGHT="$BIN/la-ram-preflight.sh"
pf_rc=0
pf_out="$(bash "$PREFLIGHT" "$RAM_ALIAS" --quiet 2>&1)" || pf_rc=$?
if [ "$pf_rc" -ne 0 ]; then
    if [ "$pf_rc" -eq 2 ]; then
        pf_out="$pf_out (alias unresolvable? register it with la_register: $RAM_ALIAS)"
    fi
    echo "la-local-fallback-up: RAM preflight refused $RAM_ALIAS: $pf_out" >&2
    log_line "refused: memory ($RAM_ALIAS, rc=$pf_rc)"
    exit 3
fi

command -v omlx >/dev/null 2>&1 || {
    echo "la-local-fallback-up: omlx not found on PATH; cannot start the local fallback" >&2
    exit 4
}

# --- start; own base-path so the shared ~/.omlx/settings.json is never touched ---
nohup omlx serve --base-path "$OMLX_DIR" --model-dir "$MODELS_DIR" --port "$PORT" \
    >>"$SERVER_LOG" 2>&1 9>&- &
OMLX_PID=$!
echo "$OMLX_PID" > "$PIDFILE"

wait_models() { # $1 = seconds
    local deadline=$(( $(date +%s) + $1 ))
    while [ "$(date +%s)" -lt "$deadline" ]; do
        models_up && return 0
        kill -0 "$OMLX_PID" 2>/dev/null || {
            echo "la-local-fallback-up: server pid $OMLX_PID died during startup (see $SERVER_LOG)" >&2
            return 1
        }
        sleep 1
    done
    echo "la-local-fallback-up: /v1/models not up within $1 s (see $SERVER_LOG)" >&2
    return 1
}

if ! wait_models 240; then
    log_line "failed: server did not come up (pid $OMLX_PID)"
    kill "$OMLX_PID" 2>/dev/null   # a start that never became ready is ours to stop
    exit 6
fi

gen_rc=0
# -f: an HTTP >= 400 answer (empty body, exit 22) is a FAILED generation — curl -s
# alone returns 0 for any completed exchange, which would call a dead server ready.
gen_out="$(curl -m 300 -f -s -X POST "$BASE_URL/chat/completions" \
    -H 'Content-Type: application/json' \
    -d "{\"model\":\"$MODEL_ID\",\"max_tokens\":1,\"messages\":[{\"role\":\"user\",\"content\":\"ping\"}]}" 2>/dev/null)" || gen_rc=$?
if [ "$gen_rc" -eq 0 ] && [ -n "$gen_out" ]; then
    printf '%s' "$gen_out" | python3 -c 'import json,sys
d = json.load(sys.stdin)
sys.exit(0 if d.get("choices") else 1)' 2>/dev/null || gen_rc=$?
fi
if [ "$gen_rc" -ne 0 ]; then
    echo "la-local-fallback-up: real generation failed (rc=$gen_rc)" >&2
    log_line "failed: generation rc=$gen_rc (pid $OMLX_PID stopped)"
    kill "$OMLX_PID" 2>/dev/null   # never leave a half-started 33 GB server resident
    exit 7
fi

log_line "started $MODEL_ID on port $PORT by ppid $PPID"
echo "la-local-fallback-up: $MODEL_ID ready on port $PORT (pid $OMLX_PID)" >&2
exit 0
