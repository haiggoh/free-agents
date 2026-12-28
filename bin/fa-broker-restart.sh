#!/bin/bash
# fa-broker-restart.sh — restart the free-agents broker without ever guessing a process.
#
# WHY THIS EXISTS
# The broker is one long-lived local process: every plugin reaches it through the port
# in its state.json, and it holds the dispatch queue. Restarting it by hand means first
# working out WHICH process is the broker, and every way of doing that by name or by
# port (signalling whatever name matches, killing whatever a port scan prints) can take
# out something else — another session's backend, or a listener inside a reserved band
# this machine's live sessions are served through. So this script refuses to identify
# any process at all: it asks the broker what it is (state.json for the port, /health
# for the version and the queue depth) and lets the process's own owner restart it.
#
# WHAT ONE RUN DOES, IN ORDER
#   1. read the port from the broker state dir: ${FA_BROKER_STATE_DIR}/state.json.
#      No state file, or no usable "port" in it, means there is nothing to restart:
#      exit 0 and call nothing.
#   2. with --if-stale, compare the newest installed plugin's VERSION — the same
#      resolution the broker runner uses, ${CLAUDE_PLUGIN_ROOT} else
#      ${HOME}/.claude/plugins/cache, newest haiggoh/free-agents/* directory — against
#      /health's "version". Equal means nothing to do: exit 0, launchctl untouched.
#   3. wait for the queue to drain: poll /health every ${FA_BROKER_RESTART_POLL_S}
#      seconds (default 2) for --wait-idle seconds (default 600) until inflight == 0.
#      A broker from before 0.105.42 reports no "inflight" (and a dead one answers
#      nothing): then idle means no open connection on the broker's side of its port
#      (the front speaks HTTP/1.0, so an open connection IS a request in progress),
#      read with lsof — listed, never signalled. A timeout exits 3: nothing is cut off.
#   4. restart through the owner only: launchctl kickstart -k on
#      gui/<uid>/com.haiggoh.free-agents.broker when that agent is loaded, otherwise
#      fa-broker stop then fa-broker start ($FA_BROKER_BIN when set, else the
#      fa-broker sitting next to this script).
#   5. wait up to ${FA_BROKER_RESTART_READY_S} seconds (default 60) for /health to
#      answer with the expected version. If it never does, exit 1.
#
# The broker's key is never read and never printed. The port is only ever used to read
# /health from 127.0.0.1: no process is ever identified by name, no listener is ever
# signalled, and the reserved proxy bands stay out of reach.
#
# Usage: fa-broker-restart.sh [--dry-run] [--if-stale] [--wait-idle S] [--help]
#        (no arguments is the safe default: restart when idle, waiting up to 600s,
#         and act even when /health already reports the installed version)
#
# Exit: 0 restarted, or nothing to do (not stale / no broker state)
#       1 restart failed — /health never came back with the expected version
#       2 usage
#       3 not idle in time — nothing was restarted

set -u

# Resolve this script's own dir (symlink-safe) so the repo is derived from where the
# script really lives, not from wherever it was invoked or symlinked from.
_s="${BASH_SOURCE[0]}"; while [ -h "$_s" ]; do _d="$(cd -P "$(dirname "$_s")" && pwd)"; _s="$(readlink "$_s")"; case "$_s" in /*) ;; *) _s="$_d/$_s";; esac; done
SELF_DIR="$(cd -P "$(dirname "$_s")" && pwd)"
REPO_DIR="$(dirname "$SELF_DIR")"
unset _s _d

STATE_DIR="${FA_BROKER_STATE_DIR:-$HOME/.local/state/free-agents/broker}"
STATE_FILE="$STATE_DIR/state.json"
CACHE_ROOT="${CLAUDE_PLUGIN_ROOT:-$HOME/.claude/plugins/cache}"
CACHE_DIR="$CACHE_ROOT/haiggoh/free-agents"
AGENT_TARGET="gui/$(id -u)/com.haiggoh.free-agents.broker"
# Test seam: $FA_BROKER_BIN replaces <repo>/bin/fa-broker for the not-loaded path.
FA_BROKER="${FA_BROKER_BIN:-$SELF_DIR/fa-broker}"
POLL_S="${FA_BROKER_RESTART_POLL_S:-2}"
READY_S="${FA_BROKER_RESTART_READY_S:-60}"
WAIT_IDLE="${FA_BROKER_RESTART_WAIT_IDLE:-600}"
OVERRIDE_VERSION="${FA_BROKER_RESTART_VERSION:-}"
# absolute: a double-click or launchd run has PATH=/usr/bin:/bin, which lacks /usr/sbin
LSOF="${FA_BROKER_RESTART_LSOF:-/usr/sbin/lsof}"
DRY_RUN=0
IF_STALE=0

usage() {
    awk 'NR>1 && /^#/ {sub(/^# ?/,""); print; next} NR>1 {exit}' "$0" >&2
}

_is_int() {
    case "${1:-}" in
        ''|*[!0-9]*) return 1 ;;
    esac
    return 0
}

while [ $# -gt 0 ]; do
    case "$1" in
        -h|--help)   awk 'NR>1 && /^#/ {sub(/^# ?/,""); print; next} NR>1 {exit}' "$0"; exit 0 ;;
        --dry-run|-n) DRY_RUN=1 ;;
        --if-stale)   IF_STALE=1 ;;
        --wait-idle)
            shift
            _want="${1:-}"
            if ! _is_int "$_want"; then
                printf 'fa-broker-restart.sh: --wait-idle needs a whole number of seconds, got %s\n' "'${_want}'" >&2
                usage
                exit 2
            fi
            WAIT_IDLE="$_want"
            ;;
        *)
            printf 'fa-broker-restart.sh: unknown argument: %s\n' "$1" >&2
            usage
            exit 2
            ;;
    esac
    shift
done

# A broken interval would turn every poll into an instant spin, so fall back to the
# default rather than fail the run over a test knob.
case "${POLL_S:-}" in
    ''|*[!0-9.]*|.|*.*.*) POLL_S=2 ;;
esac
case "${READY_S:-}" in
    ''|*[!0-9]*) READY_S=60 ;;
esac

# --- 1. the port, from the broker's own state ---------------------------------
if [ ! -f "$STATE_FILE" ]; then
    echo "fa-broker-restart.sh: no broker state at $STATE_FILE — nothing to restart."
    echo "RESULT: nothing to do — the broker has not written a state file."
    exit 0
fi
PORT="$(python3 -c '
import json, sys
try:
    with open(sys.argv[1]) as fh:
        data = json.load(fh)
except Exception:
    raise SystemExit(0)
port = data.get("port") if isinstance(data, dict) else None
if isinstance(port, bool):
    raise SystemExit(0)
if isinstance(port, int):
    sys.stdout.write(str(port))
elif isinstance(port, str) and port.isdigit():
    sys.stdout.write(port)
' "$STATE_FILE" 2>/dev/null || true)"
if ! _is_int "$PORT" || [ "$PORT" = "0" ]; then
    echo "fa-broker-restart.sh: $STATE_FILE has no usable \"port\" — nothing to restart."
    echo "RESULT: nothing to do — the broker state does not name a port."
    exit 0
fi
HEALTH_URL="http://127.0.0.1:${PORT}/health"

HEALTH_STATUS=""
HEALTH_INFLIGHT=""
HEALTH_VERSION=""
# One /health read fills the three globals above. Empty means "did not answer": a
# silent curl failure must never be mistaken for an idle, up-to-date broker.
sample_health() {
    _body="$(curl -s -m 3 "$HEALTH_URL" 2>/dev/null || true)"
    HEALTH_STATUS=""
    HEALTH_INFLIGHT=""
    HEALTH_VERSION=""
    [ -n "$_body" ] || return 1
    _parsed="$(printf '%s' "$_body" | python3 -c '
import json, sys
try:
    data = json.loads(sys.stdin.read())
except Exception:
    raise SystemExit(0)
if not isinstance(data, dict):
    raise SystemExit(0)
def field(key):
    value = data.get(key)
    if value is None or isinstance(value, (dict, list)) or isinstance(value, bool):
        return ""
    return str(value).strip()
sys.stdout.write("\t".join([field("status"), field("inflight"), field("version")]))
' 2>/dev/null || true)"
    [ -n "$_parsed" ] || return 1
    HEALTH_STATUS="$(printf '%s' "$_parsed" | cut -f1)"
    HEALTH_INFLIGHT="$(printf '%s' "$_parsed" | cut -f2)"
    HEALTH_VERSION="$(printf '%s' "$_parsed" | cut -f3)"
    return 0
}

# Requests open on the broker's side of the port; empty when lsof cannot tell.
open_requests() {
    _out="$("$LSOF" -nP -iTCP@127.0.0.1:"$PORT" -sTCP:ESTABLISHED 2>/dev/null)"
    _rc=$?
    # lsof exits 1 when nothing matches: that is a real zero, any other failure is "unknown"
    [ "$_rc" -eq 0 ] || [ "$_rc" -eq 1 ] || return 1
    printf '%s\n' "$_out" | awk -v p="127.0.0.1:$PORT->" 'NR>1 && index($0, p) {n++} END {print n+0}'
}

broker_is_idle() {
    case "${HEALTH_INFLIGHT:-}" in
        '') ;;                                     # no count (older broker, or no answer): ask the sockets
        *[!0-9]*) return 1 ;;
        *) [ "$HEALTH_INFLIGHT" -eq 0 ]; return ;;
    esac
    _open="$(open_requests)" || return 1
    [ -n "$_open" ] && [ "$_open" -eq 0 ] || { HEALTH_INFLIGHT="${_open:-unknown} open"; return 1; }
}

# --- 2. the installed version (the broker runner's own resolution) ------------
installed_version() {
    if [ -n "$OVERRIDE_VERSION" ]; then
        printf '%s' "$OVERRIDE_VERSION"
        return 0
    fi
    _newest="$(ls -d "$CACHE_DIR"/*/ 2>/dev/null | sort -V | tail -1)"
    [ -n "$_newest" ] || return 1
    _newest="${_newest%/}"
    if [ -f "$_newest/VERSION" ]; then
        _v="$(head -n 1 "$_newest/VERSION" 2>/dev/null | tr -d ' \t\r\n')"
        if [ -n "$_v" ]; then
            printf '%s' "$_v"
            return 0
        fi
    fi
    basename "$_newest"
}

EXPECTED="$(installed_version || true)"

if [ "$IF_STALE" = 1 ]; then
    if sample_health; then
        if [ -n "$EXPECTED" ] && [ "$HEALTH_VERSION" = "$EXPECTED" ]; then
            echo "fa-broker-restart.sh: :$PORT already serves $HEALTH_VERSION — nothing stale."
            echo "RESULT: nothing to do — /health matches the installed version ($EXPECTED)."
            exit 0
        fi
    else
        echo "fa-broker-restart.sh: /health on :$PORT did not answer — treating it as stale."
    fi
fi

# --- 3. never restart over an in-flight dispatch ------------------------------
_deadline=$(( $(date +%s) + WAIT_IDLE ))
while : ; do
    sample_health
    if broker_is_idle; then
        break
    fi
    if [ "$(date +%s)" -ge "$_deadline" ]; then
        echo "fa-broker-restart.sh: :$PORT still busy (inflight=${HEALTH_INFLIGHT:-unknown}) after ${WAIT_IDLE}s — not restarting."
        echo "RESULT: exit 3 — held back, a dispatch may still be in flight. Nothing was restarted."
        exit 3
    fi
    sleep "$POLL_S"
done
echo "fa-broker-restart.sh: :$PORT is idle (inflight 0)."

# --- 4. restart through the owner --------------------------------------------
# --dry-run calls NO launchctl at all — not even the probe — so it prints the two
# possible actions and stops. Printing the plan is the whole point of the flag.
if [ "$DRY_RUN" = 1 ]; then
    echo "  [dry-run] would run: launchctl print $AGENT_TARGET"
    echo "  [dry-run]   loaded   -> launchctl kickstart -k $AGENT_TARGET"
    echo "  [dry-run]   not loaded -> $FA_BROKER stop; $FA_BROKER start"
    echo "  [dry-run] then wait up to ${READY_S}s for :$PORT /health to report ${EXPECTED:-any version}."
    echo "RESULT: dry run — nothing was restarted and no launchctl or fa-broker call was made."
    exit 0
fi

if launchctl print "$AGENT_TARGET" >/dev/null 2>&1; then
    echo "→ restart via launchd: launchctl kickstart -k $AGENT_TARGET"
    if ! launchctl kickstart -k "$AGENT_TARGET" >/dev/null 2>&1; then
        echo "fa-broker-restart.sh: launchctl kickstart -k $AGENT_TARGET failed." >&2
        echo "RESULT: exit 1 — restart failed, launchd refused the kickstart." >&2
        exit 1
    fi
else
    if [ ! -x "$FA_BROKER" ]; then
        echo "fa-broker-restart.sh: $AGENT_TARGET is not loaded and $FA_BROKER is missing or not executable." >&2
        echo "RESULT: exit 1 — restart failed, no way to (re)start the broker." >&2
        exit 1
    fi
    echo "→ $AGENT_TARGET is not loaded; using fa-broker"
    if ! "$FA_BROKER" stop >/dev/null 2>&1; then
        echo "fa-broker-restart.sh: $FA_BROKER stop failed." >&2
        echo "RESULT: exit 1 — restart failed at the stop step." >&2
        exit 1
    fi
    if ! "$FA_BROKER" start >/dev/null 2>&1; then
        echo "fa-broker-restart.sh: $FA_BROKER start failed." >&2
        echo "RESULT: exit 1 — restart failed at the start step." >&2
        exit 1
    fi
fi

# --- 5. wait for /health to come back on the expected version -----------------
_ready_deadline=$(( $(date +%s) + READY_S ))
while : ; do
    if sample_health && { [ -z "$EXPECTED" ] || [ "$HEALTH_VERSION" = "$EXPECTED" ]; }; then
        echo "✅ :$PORT answers /health — version ${HEALTH_VERSION:-unknown}${EXPECTED:+ (expected $EXPECTED)}"
        echo "RESULT: restarted — the broker on :$PORT is up and serving ${HEALTH_VERSION:-unknown}."
        exit 0
    fi
    if [ "$(date +%s)" -ge "$_ready_deadline" ]; then
        break
    fi
    sleep "$POLL_S"
done
echo "fa-broker-restart.sh: /health on :$PORT did not report ${EXPECTED:-a version} within ${READY_S}s (last: ${HEALTH_VERSION:-unreachable})." >&2
echo "RESULT: exit 1 — restart failed, the broker did not come back healthy." >&2
exit 1
