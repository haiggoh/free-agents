#!/usr/bin/env bash
# tests/test_hotswap_holders.sh — hotswap registers holders and reports started-vs-reused (R3.2).
#
# Usage: bash tests/test_hotswap_holders.sh
#
# Every SUCCESS exit of local-llm-hotswap.sh goes through _succeed PORT STARTED, which prints
# SERVER_STARTED=0|1 and — when the caller set FA_HOLDER_KIND — registers that caller as a holder
# via bin/server_holders.py before SUCCESS_PORT. _succeed is extracted VERBATIM from the shipped
# script and run against a temp meta dir; no server is started and no port is bound.
set -uo pipefail

HERE="$(cd -P "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO="$(cd "$HERE/.." && pwd)"
HS="$REPO/bin/local-llm-hotswap.sh"

PASS=0; FAIL=0
check() { if [ "$1" -eq 0 ]; then PASS=$((PASS+1)); printf '  PASS: %s\n' "$2"
          else FAIL=$((FAIL+1)); printf '  FAIL: %s\n' "$2"; fi; }
has() { grep -qF -- "$1" <<<"$2"; check $? "$3"; }
ok() { local msg="$1"; shift; "$@"; check $? "$msg"; }
count() { find "$1" -maxdepth 1 -name '*.json' 2>/dev/null | wc -l | tr -d ' '; }

TMP="$(mktemp -d "${TMPDIR:-/tmp}/la-hotswap-holders.XXXXXX")"
trap 'rm -rf "$TMP"' EXIT
mkdir -p "$TMP/meta"

sed -n '/^_succeed() {/,/^}/p' "$HS" > "$TMP/succeed.sh"
[ -s "$TMP/succeed.sh" ] || { echo "FATAL: _succeed() not found in hotswap" >&2; exit 1; }

run_succeed() {  # run_succeed PORT STARTED [ENV=VAL ...]
    local port="$1" started="$2"; shift 2
    env FA_HOTSWAP_META_DIR="$TMP/meta" HOTSWAP_DIR="$REPO/bin" "$@" \
        bash -c ". '$TMP/succeed.sh'; _succeed $port $started"
}

echo "== a fresh start reports SERVER_STARTED=1 and registers the caller =="
sleep 300 & OWNER=$!
out="$(run_succeed 8007 1 FA_HOLDER_KIND=once FA_HOLDER_OWNER_PID=$OWNER)"
has "SERVER_STARTED=1" "$out" "fresh start says SERVER_STARTED=1"
has "SUCCESS_PORT=8007" "$out" "SUCCESS_PORT still printed"
n=$(count "$TMP/meta/holders/8007")
check $(( n != 1 )) "one holder file registered (found $n)"
last=$(printf '%s\n' "$out" | tail -1)
ok "SUCCESS_PORT is the LAST line (holder registered before it)" [ "$last" = "SUCCESS_PORT=8007" ]

echo "== a reuse reports SERVER_STARTED=0 and ADDS a second holder =="
out="$(run_succeed 8007 0 FA_HOLDER_KIND=run FA_HOLDER_OWNER_PID=$OWNER FA_HOLDER_SESSION=s-1)"
has "SERVER_STARTED=0" "$out" "reuse says SERVER_STARTED=0"
n=$(count "$TMP/meta/holders/8007")
check $(( n != 2 )) "reuse adds a holder, never replaces (found $n)"
grep -q '"session_id": "s-1"' "$TMP/meta/holders/8007"/run-*.json; check $? "run holder carries its session id"
kill "$OWNER" 2>/dev/null; wait "$OWNER" 2>/dev/null

echo "== no FA_HOLDER_KIND: nothing is registered (legacy callers) =="
out="$(run_succeed 8008 1)"
has "SUCCESS_PORT=8008" "$out" "legacy call still succeeds"
ok "no holder dir for an undeclared caller" [ ! -d "$TMP/meta/holders/8008" ]

echo "== a fresh start rewrites the meta pid to the real LISTENER (0.74.0 dogfood finding) =="
LP_PORT=$(python3 -c "
import socket
s = socket.socket(); s.bind(('127.0.0.1', 0)); print(s.getsockname()[1]); s.close()
")
python3 -m http.server "$LP_PORT" --bind 127.0.0.1 >/dev/null 2>&1 & LP_PID=$!
for _ in $(seq 100); do lsof -nP -iTCP:"$LP_PORT" -sTCP:LISTEN -t >/dev/null 2>&1 && break; sleep 0.1; done  # bounded 10s: a fixed sleep raced the bind under load
printf 'backend=rapid\nalias=x\npid=999999\n' > "$TMP/meta/server_$LP_PORT.meta"
run_succeed "$LP_PORT" 1 >/dev/null
meta_pid=$(awk -F= '$1=="pid"{print $2}' "$TMP/meta/server_$LP_PORT.meta")
check "$([ "$meta_pid" = "$LP_PID" ] && echo 0 || echo 1)" "fresh-start meta pid is the listener pid (want $LP_PID, got $meta_pid)"
kill "$LP_PID" 2>/dev/null; wait "$LP_PID" 2>/dev/null

echo "== a FAILED holder registration is loud, never silent (M5 QC finding 7) =="
# set-but-missing FA_HOTSWAP_META_DIR aborts server_holders.py -> _hid empty -> marker on stderr;
# the launch itself must still succeed (the idle sweep is the fallback)
out="$(run_succeed 8009 1 FA_HOLDER_KIND=once FA_HOLDER_OWNER_PID=$$ FA_HOTSWAP_META_DIR="$TMP/meta/missing" 2>&1)"
has "SUCCESS_PORT=8009" "$out" "launch still succeeds when the registry fails"
has "HOLDER_REGISTER_FAILED=1" "$out" "failed registration prints HOLDER_REGISTER_FAILED=1"
ok "no holder dir created for the failed registration" [ ! -d "$TMP/meta/holders/8009" ]

echo "== every success exit of the shipped script goes through _succeed =="
raw=$(grep -c 'echo "SUCCESS_PORT=' "$HS")
check $(( raw != 1 )) "exactly one raw SUCCESS_PORT echo (inside _succeed) — found $raw"
reuse=$(grep -c '_succeed "\$port" 0' "$HS")
check $(( reuse != 2 )) "both reuse exits report 0 (found $reuse)"
fresh=$(grep -c '_succeed "\$TARGET_PORT" 1' "$HS")
check $(( fresh < 12 )) "fresh-start exits report 1 (found $fresh)"

echo "== dead holders are reclaimed BEFORE the RAM preflight of a new server =="
rl=$(grep -n 'server_holders.py" reclaim' "$HS" | head -1 | cut -d: -f1)
pl=$(grep -n 'RAM PREFLIGHT' "$HS" | head -1 | cut -d: -f1)
check $(( ${rl:-0} == 0 || ${rl:-0} > ${pl:-0} )) "reclaim (line ${rl:-none}) precedes the RAM preflight (line ${pl:-none})"

echo
echo "$PASS passed, $FAIL failed"
[ "$FAIL" -eq 0 ]
