#!/usr/bin/env bash
# tests/test_launcher_holders.sh — full-session launchers release their server on exit (R3.4).
#
# Usage: bash tests/test_launcher_holders.sh
#
# launch-claude-agent.sh and launch-local-auto-mode.sh hold their server as a `session` holder and
# release it in an EXIT/INT/TERM/HUP trap (claude runs as a CHILD, so the trap fires). The holder
# block is extracted VERBATIM from each launcher and run with the real config-lib.sh helpers; the
# "server" is a real http.server on a scratch port (outside the 8000-8010 band), "claude" a sleep.
# (launch-claude-agent-omlx.sh / -rapid-auto.sh start their server directly, write no hotswap meta,
# so no dispatch can reuse it; their own cleanup stays the stop path.)
set -uo pipefail

HERE="$(cd -P "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO="$(cd "$HERE/.." && pwd)"
PORT=18407

PASS=0; FAIL=0
check() { if [ "$1" -eq 0 ]; then PASS=$((PASS+1)); printf '  PASS: %s\n' "$2"
          else FAIL=$((FAIL+1)); printf '  FAIL: %s\n' "$2"; fi; }

TMP="$(mktemp -d "${TMPDIR:-/tmp}/la-launcher-holders.XXXXXX")"
SERVER=""; OTHER=""
cleanup() { for p in $SERVER $OTHER; do kill "$p" 2>/dev/null; done; rm -rf "$TMP"; }
trap cleanup EXIT
export FA_HOTSWAP_META_DIR="$TMP/meta"; mkdir -p "$FA_HOTSWAP_META_DIR"

start_server() {
    # a server left by a previous case would keep the port and make the NEW one die at bind,
    # which reads as "stopped" — so clear it, then prove THIS pid is the listener
    [ -n "$SERVER" ] && { kill "$SERVER" 2>/dev/null; wait "$SERVER" 2>/dev/null; }
    for _ in $(seq 50); do lsof -nP -iTCP:"$PORT" -sTCP:LISTEN -t >/dev/null 2>&1 || break; sleep 0.1; done
    # Homebrew's framework python3 hands off to a Python.app CHILD, so $! is not the listener;
    # record the LISTENER's pid in the meta, exactly as hotswap's meta does for real backends
    python3 -m http.server "$PORT" --bind 127.0.0.1 >/dev/null 2>&1 &
    SERVER=""
    for _ in $(seq 50); do
        SERVER="$(lsof -nP -iTCP:"$PORT" -sTCP:LISTEN -t 2>/dev/null | head -1)"
        [ -n "$SERVER" ] && break
        sleep 0.1
    done
    [ -n "$SERVER" ] || { echo "FATAL: stub server never listened on :$PORT" >&2; exit 1; }
    printf 'backend=stub\npid=%s\n' "$SERVER" > "$FA_HOTSWAP_META_DIR/server_$PORT.meta"
}
gone_within() { for _ in $(seq 150); do kill -0 "$1" 2>/dev/null || return 0; sleep 0.1; done; return 1; }
alive_after() { sleep "$2"; kill -0 "$1" 2>/dev/null; }

# extract LAUNCHER START_RE PORTVAR — the verbatim holder block of a launcher
extract() {
    sed -n "/$2/,/^trap _la_on_exit EXIT INT TERM HUP\$/p" "$REPO/bin/$1" > "$TMP/$1.block"
    [ -s "$TMP/$1.block" ] || { echo "FATAL: holder block not found in $1" >&2; exit 1; }
}
# shellcheck disable=SC2016  # literal $( in the sed pattern, not an expansion
extract launch-claude-agent.sh '^LA_HOLDER_ID=\$(la_holder_id'
# shellcheck disable=SC2016
extract launch-local-auto-mode.sh '^MAIN_HOLDER_ID=\$(la_holder_id'

# harness LAUNCHER PORTVAR CLAUDE_SECONDS — run the block, then "claude", then exit 0
harness() {
    cat > "$TMP/run.sh" <<EOF
LAUNCH_DIR="$REPO/bin"
. "$REPO/config/config-lib.sh" >/dev/null 2>&1
$2=$PORT
LAUNCH_OUTPUT="HOLDER_ID=\$(python3 "$REPO/bin/server_holders.py" add $PORT session \$\$)"
. "$TMP/$1.block"
: > "$TMP/ready"
sleep $3
exit 0
EOF
    bash "$TMP/run.sh"
}

for spec in "launch-claude-agent.sh VLLM_PORT" "launch-local-auto-mode.sh MAIN_PORT"; do
    # shellcheck disable=SC2086  # deliberate split of "LAUNCHER PORTVAR"
    set -- $spec; L="$1"; V="$2"
    echo "== $L: normal exit releases and stops the server =="
    start_server; harness "$L" "$V" 0.2
    gone_within "$SERVER"; check $? "$L: server stopped after the session exited"

    echo "== $L: SIGHUP (terminal closed) releases and stops the server =="
    # wait for the harness to be past the holder block (trap installed), bounded 15s: a fixed sleep raced it under load
    start_server; rm -f "$TMP/ready"; harness "$L" "$V" 30 & H=$!
    for _ in $(seq 150); do [ -e "$TMP/ready" ] && break; sleep 0.1; done
    kill -HUP "$H"; wait "$H" 2>/dev/null
    gone_within "$SERVER"; check $? "$L: server stopped after SIGHUP"

    echo "== $L: a second live holder keeps the server =="
    start_server; sleep 300 & OTHER=$!
    python3 "$REPO/bin/server_holders.py" add "$PORT" once "$OTHER" >/dev/null
    harness "$L" "$V" 0.2
    alive_after "$SERVER" 5; check $? "$L: server still running while a dispatch holds it"
    kill "$OTHER" "$SERVER" 2>/dev/null; wait "$OTHER" "$SERVER" 2>/dev/null; OTHER=""; SERVER=""
    rm -rf "$FA_HOTSWAP_META_DIR/holders"
done

echo
echo "$PASS passed, $FAIL failed"
[ "$FAIL" -eq 0 ]
