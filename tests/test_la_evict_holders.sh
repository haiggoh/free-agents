#!/usr/bin/env bash
# tests/test_la_evict_holders.sh — R3.5 end-to-end: la-evict.sh --keep/--unkeep/--reap and the
# --status holder columns, against stub listeners on dynamic high ports. Never scans the real
# 8000-8010 range, never touches the proxy band, and never uses the real meta dir
# (FA_HOTSWAP_META_DIR is redirected to a temp dir).
export LA_EVICT_SLEEP_SCALE="${LA_EVICT_SLEEP_SCALE:-0.05}"
export LA_EVICT_TERM_WAIT="${LA_EVICT_TERM_WAIT:-1}"
set -uo pipefail

HERE="$(cd -P "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO="$(cd "$HERE/.." && pwd)"
SCRIPT="$REPO/bin/la-evict.sh"
HOLDERS="$REPO/bin/server_holders.py"
PYTHON="$(command -v python3)"

PASS=0; FAIL=0
check() {
    if [ "$1" -eq 0 ]; then PASS=$((PASS + 1)); printf '  PASS: %s\n' "$2"
    else FAIL=$((FAIL + 1)); printf '  FAIL: %s\n' "$2"; fi
}
assert_contains() {  # needle haystack label
    grep -qF -- "$1" <<<"$2"
    check $? "$3"
}
expect_rc() {  # want_rc label — reads $RC set by the caller right after the command
    if [ "$RC" -eq "$1" ]; then check 0 "$2"; else check 1 "$2 (got rc=$RC, want $1)"; fi
}
is_running() {
    kill -0 "$1" 2>/dev/null || return 1
    local s
    s="$(ps -o stat= -p "$1" 2>/dev/null | tr -d ' ')"
    case "$s" in ""|Z*) return 1 ;; *) return 0 ;; esac
}

# Serialize with tests/test_la_evict.sh (same lock dir): both pick dynamic ports machine-wide.
LOCKDIR="${TMPDIR:-/tmp}/free-agents-la-evict.lock.d"
if ! mkdir "$LOCKDIR" 2>/dev/null; then
    owner="$(cat "$LOCKDIR/pid" 2>/dev/null || true)"
    if [ -n "$owner" ] && kill -0 "$owner" 2>/dev/null; then
        while [ -d "$LOCKDIR" ]; do sleep 1; done
    else
        rm -rf "$LOCKDIR" 2>/dev/null
        mkdir "$LOCKDIR" 2>/dev/null || true
    fi
fi
echo $$ > "$LOCKDIR/pid" 2>/dev/null || true

SB="$(mktemp -d "${TMPDIR:-/tmp}/la-evict-holders.XXXXXX")"
TEST_HOME="$SB/home"
LOG_DIR="$TEST_HOME/.claude/logs"
META="$SB/meta"
REAL_PATH="$PATH"
PIDS=()
mkdir -p "$LOG_DIR" "$META"

cleanup() {
    local pid m
    # start_server runs inside $(…), so its PIDS+= is lost in the subshell; the meta files
    # it writes survive — without them every run leaked its unevicted stubs (2026-12-11: 20).
    for m in "$META"/server_*.meta; do
        [ -f "$m" ] && PIDS+=("$(sed -n 's/^pid=//p' "$m")")
    done
    for pid in "${PIDS[@]:-}"; do kill -TERM "$pid" 2>/dev/null || true; done
    sleep 0.2
    for pid in "${PIDS[@]:-}"; do kill -KILL "$pid" 2>/dev/null || true; wait "$pid" 2>/dev/null || true; done
    rm -rf "$SB" "$LOCKDIR"
}
trap cleanup EXIT

BASE="$("$PYTHON" - <<'PY'
import os, socket
start = int(os.environ.get("LA_EVICT_BASE_FROM", "23000"))
for base in range(start, 45000):
    socks = []
    try:
        for port in range(base, base + 3):
            s = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
            s.bind(("127.0.0.1", port))
            socks.append(s)
    except OSError:
        for s in socks: s.close()
        continue
    for s in socks: s.close()
    print(base)
    raise SystemExit(0)
raise SystemExit("no free three-port range")
PY
)" || exit 2

cat > "$SB/server.py" <<'PY'
#!/usr/bin/env python3
import socket, sys
sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
sock.bind(("127.0.0.1", int(sys.argv[1])))
sock.listen(8)
while True:
    conn, _ = sock.accept()
    conn.close()
PY
cp "$SB/server.py" "$SB/rapid-mlx-server.py"

wait_for_listener() {
    local port="$1" expected="$2" attempt=0 observed
    while [ "$attempt" -lt 50 ]; do
        observed="$(lsof -nP -t -iTCP:"$port" -sTCP:LISTEN 2>/dev/null | head -1)"
        [ "$observed" = "$expected" ] && return 0
        [ -n "$observed" ] && [ "$observed" != "$expected" ] && return 1
        sleep 0.1; attempt=$((attempt + 1))
    done
    return 1
}

start_server() {  # port -> echoes pid
    local port="$1" pid
    "$PYTHON" "$SB/rapid-mlx-server.py" "$port" >/dev/null 2>&1 &
    pid=$!
    PIDS+=("$pid")
    wait_for_listener "$port" "$pid" || { printf 'stub failed on %s\n' "$port" >&2; exit 2; }
    printf 'pid=%s\n' "$pid" > "$META/server_$port.meta"
    echo "$pid"
}

STATE_FILE="$SB/evict.state"
PORT_START="$BASE"
PORT_MAX="$((BASE + 2))"

run_evict() {
    env HOME="$TEST_HOME" PATH="$REAL_PATH" \
        LA_PORT_START="$PORT_START" LA_PORT_MAX="$PORT_MAX" \
        LA_EVICT_EXTRA_PORTS="" LA_EVICT_STATE="$STATE_FILE" \
        LA_EVICT_LOG_DIR="$LOG_DIR" LA_EVICT_WINDOW=600 LA_EVICT_YOUNG=120 \
        LA_EVICT_TERM_WAIT=1 FA_HOTSWAP_META_DIR="$META" \
        /bin/bash "$SCRIPT" "$@"
}

add_holder() { env FA_HOTSWAP_META_DIR="$META" "$PYTHON" "$HOLDERS" add "$@"; }
holder_status() { env FA_HOTSWAP_META_DIR="$META" "$PYTHON" "$HOLDERS" status "$@"; }

P1_PORT="$BASE"; P2_PORT="$((BASE + 1))"; P3_PORT="$((BASE + 2))"
printf 'Using controlled test ports %s-%s, meta dir %s\n' "$BASE" "$((BASE + 2))" "$META"

printf '\n== keep/usage/status ==\n'
P1="$(start_server "$P1_PORT")"
P2="$(start_server "$P2_PORT")"
P3="$(start_server "$P3_PORT")"

OUT="$(run_evict --keep "$P1_PORT" --reason "bench" --for 4h)"; RC=$?
check "$RC" "--keep exits 0"
H="$(holder_status "$P1_PORT")"
assert_contains "keep" "$H" "--keep registers a keep holder"
assert_contains "bench" "$H" "keep reason is recorded"
grep -qE 'expires_in=14[0-9]{3}s' <<<"$H"
check $? "--for 4h lands ≈14400s in the future"

OUT="$(run_evict --keep "$P1_PORT" --reason x)"; RC=$?; expect_rc 2 "--keep without --for refused (exit 2)"
OUT="$(run_evict --keep 4150 --reason x --for 1h)"; RC=$?; expect_rc 2 "--keep on proxy-band port refused (exit 2)"
OUT="$(run_evict --keep 99999 --reason x --for 1h)"; RC=$?; expect_rc 2 "--keep outside port range refused (exit 2)"
OUT="$(run_evict --keep "$P1_PORT" --reason x --for bogus)"; RC=$?; expect_rc 2 "--for bogus refused (exit 2)"
OUT="$(run_evict --reap --tier 0)"; RC=$?; expect_rc 2 "--reap + --tier refused (exit 2)"
OUT="$(run_evict --unkeep "$P1_PORT" --reap)"; RC=$?; expect_rc 2 "two holder modes in one run refused (exit 2)"
OUT="$(run_evict --dry-run --reap)"; RC=$?; expect_rc 2 "--dry-run --reap refused (holder modes have no dry-run; exit 2)"
OUT="$(run_evict --status --reap)"; RC=$?; expect_rc 2 "--status --reap refused (exit 2)"

OUT="$(run_evict --status)"
assert_contains ":$P1_PORT holders:" "$OUT" "--status shows holder column"
assert_contains "keep" "$OUT" "--status shows the keep holder"
assert_contains ":$P2_PORT holders: unowned" "$OUT" "--status labels a server with no records unowned"

printf '\n== reap: dispatch-only idle swept, keep/session never swept ==\n'
add_holder "$P2_PORT" once $$ >/dev/null          # live once holder (this test shell owns it)
add_holder "$P3_PORT" session $$ >/dev/null        # session holder

NOW="$(date +%s)"
export FA_HOLDERS_NOW="$((NOW + 7 * 3600))"
OUT="$(run_evict --reap)"; RC=$?; expect_rc 0 "--reap exits 0"
if is_running "$P2"; then check 1 "dispatch-only server idle 7h was swept"; else check 0 "dispatch-only server idle 7h was swept"; fi
is_running "$P1"; check $? "keep-held server survives --reap"
is_running "$P3"; check $? "session-held server survives --reap"

export FA_HOLDERS_NOW="$((NOW + 48 * 3600))"
OUT="$(run_evict --reap)"; RC=$?; expect_rc 0 "--reap at +48h exits 0"
is_running "$P3"; check $? "session-held server still alive at 48h idle (never idle-swept)"
is_running "$P1"; check $? "keep-held server still alive at 48h idle"
unset FA_HOLDERS_NOW

printf '\n== unkeep + reclaim ==\n'
OUT="$(run_evict --unkeep "$P1_PORT")"; RC=$?; expect_rc 0 "--unkeep exits 0"
assert_contains "removed 1 keep holder" "$OUT" "--unkeep reports the removed keep"
OUT="$(run_evict --status)"
assert_contains ":$P1_PORT holders: unowned" "$OUT" "after --unkeep the port is unowned again"
OUT="$(run_evict --reap)"; RC=$?; expect_rc 0 "--reap after --unkeep exits 0"
if is_running "$P1"; then check 1 "unowned unattached server reclaimed"; else check 0 "unowned unattached server reclaimed"; fi

printf '\n== csl switch OFF: reap stops nothing, holders still recorded ==\n'
CFG="$SB/cfg"; mkdir -p "$CFG"
env FREE_AGENTS_CONFIG_DIR="$CFG" "$PYTHON" - "$REPO/bin" "$CFG" <<'PY'
import sys
sys.path.insert(0, sys.argv[1])
import session_menu_state as sms
sms.save_local_registry(sys.argv[2], {"server_lifecycle": False})
PY
P4_PORT="$P2_PORT"
P4="$(start_server "$P4_PORT")"
add_holder "$P4_PORT" once $$ >/dev/null
export FREE_AGENTS_CONFIG_DIR="$CFG"
export FA_HOLDERS_NOW="$((NOW + 7 * 3600))"
OUT="$(run_evict --reap)"; RC=$?; expect_rc 0 "--reap with switch OFF exits 0"
is_running "$P4"; check $? "switch OFF: idle dispatch-only server NOT stopped"
if [ -n "$(ls "$META/holders/$P4_PORT"/*.json 2>/dev/null)" ]; then check 0 "switch OFF: holder still recorded"; else check 1 "switch OFF: holder still recorded"; fi
unset FREE_AGENTS_CONFIG_DIR FA_HOLDERS_NOW

printf '\n== hooks.json delivery: the registered SessionStart command runs ==\n'
HOOK_CMD="$("$PYTHON" - "$REPO/hooks/hooks.json" <<'PY'
import json, sys
doc = json.load(open(sys.argv[1]))
cmds = [h["command"] for g in doc["hooks"]["SessionStart"] for h in g["hooks"]]
hits = [c for c in cmds if "reap-holders.sh" in c]
print(hits[0] if hits else "")
PY
)"
if [ -n "$HOOK_CMD" ]; then check 0 "hooks.json registers reap-holders.sh on SessionStart"; else check 1 "hooks.json registers reap-holders.sh on SessionStart"; fi
CMD="${HOOK_CMD//\$\{CLAUDE_PLUGIN_ROOT\}/$REPO}"
T0="$(date +%s)"
env HOME="$TEST_HOME" PATH="$REAL_PATH" FA_HOTSWAP_META_DIR="$META" \
    LA_PORT_START="$PORT_START" LA_PORT_MAX="$PORT_MAX" LA_EVICT_EXTRA_PORTS="" \
    LA_EVICT_STATE="$STATE_FILE" LA_EVICT_LOG_DIR="$LOG_DIR" \
    bash -c "$CMD" >/dev/null 2>&1
RC=$?
if [ "$RC" -eq 0 ] && [ $(( $(date +%s) - T0 )) -lt 5 ]; then RC=0; else RC=1; fi
check "$RC" "registered hook command exits 0, detached (fail-open)"

printf '\n%d passed, %d failed\n' "$PASS" "$FAIL"
[ "$FAIL" -eq 0 ]
