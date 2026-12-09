#!/usr/bin/env bash
# tests/test_hotswap_wait_ready.sh — wait_ready notices a DEAD server within seconds.
#
# Usage: bash tests/test_hotswap_wait_ready.sh
#
# wait_ready polled /v1/models until HOTSWAP_READY_TIMEOUT (480 s default) and only then asked
# whether the server pid was alive. A server that dies at once (a dead interpreter, a bad flag, an
# OOM at load) therefore looked like eight minutes of "loading" — the stall the user saw on
# 2026-10-30. The function is extracted VERBATIM from the shipped script and sourced, so the test
# exercises the real code. Scratch ports 18190+ only; nothing binds them.
set -uo pipefail

HERE="$(cd -P "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO="$(cd "$HERE/.." && pwd)"

PASS=0; FAIL=0
check() { if [ "$1" -eq 0 ]; then PASS=$((PASS+1)); printf '  PASS: %s\n' "$2"
          else FAIL=$((FAIL+1)); printf '  FAIL: %s\n' "$2"; fi; }
has() { printf '%s' "$2" | grep -qF -- "$1"; check $? "$3"; }

TMP="$(mktemp -d "${TMPDIR:-/tmp}/la-waitready-test.XXXXXX")"
LIVE_PID=""
trap '[ -n "$LIVE_PID" ] && kill "$LIVE_PID" 2>/dev/null; rm -rf "$TMP"' EXIT

sed -n '/^wait_ready() {/,/^}/p' "$REPO/bin/local-llm-hotswap.sh" > "$TMP/wait_ready.sh"
[ -s "$TMP/wait_ready.sh" ] || { echo "FATAL: wait_ready() not found in hotswap" >&2; exit 1; }
LOG="$TMP/server.log"
echo "Traceback: boom (fixture log line)" > "$LOG"

echo "== a server that already exited is reported DEAD within seconds =="
sh -c 'exit 3' & DEAD_PID=$!; wait "$DEAD_PID" 2>/dev/null
start=$SECONDS
out="$( HOTSWAP_READY_TIMEOUT=60 bash -c ". '$TMP/wait_ready.sh'; wait_ready 18191 '$LOG' fake-model $DEAD_PID" 2>&1 )"; rc=$?
elapsed=$((SECONDS - start))
check $(( rc == 0 )) "wait_ready fails for a dead pid (rc=$rc)"
check $(( elapsed > 6 )) "it fails within 6 s, not at the 60 s deadline (${elapsed}s)"
has "DEAD" "$out" "the message says the server is dead"
has "boom (fixture log line)" "$out" "the server log tail is shown"

echo "== a live server that never answers still reaches the deadline path =="
sleep 30 & LIVE_PID=$!
start=$SECONDS
out="$( HOTSWAP_READY_TIMEOUT=4 bash -c ". '$TMP/wait_ready.sh'; wait_ready 18192 '$LOG' slow-model $LIVE_PID" 2>&1 )"; rc=$?
elapsed=$((SECONDS - start))
check $(( rc == 0 )) "wait_ready fails at the deadline for a live-but-silent server (rc=$rc)"
check $(( elapsed < 4 )) "it waited the full deadline (${elapsed}s >= 4)"
has "ALIVE" "$out" "the deadline message says the pid is ALIVE (loading/wedged)"

echo "== _preflight_warmup accepts a slow first generation (> old 5s cap, < deadline) =="
sed -n '/^_preflight_warmup() {/,/^}/p' "$REPO/bin/local-llm-hotswap.sh" > "$TMP/warmup.sh"
[ -s "$TMP/warmup.sh" ] || { echo "FATAL: _preflight_warmup() not found in hotswap" >&2; exit 1; }
cat > "$TMP/fake_srv.py" <<'PY'
import json, sys, time
from http.server import BaseHTTPRequestHandler, HTTPServer
port, mode = int(sys.argv[1]), sys.argv[2]
state = {"n": 0}
class H(BaseHTTPRequestHandler):
    def do_POST(self):
        self.rfile.read(int(self.headers.get("Content-Length", 0)))
        state["n"] += 1
        if mode == "loading":
            body = {"detail": "model loading"}
        else:
            if mode == "slow" and state["n"] == 1:
                time.sleep(6)          # first generation slower than the old 5 s cap
            body = {"choices": [{"message": {"content": "hi"}, "finish_reason": "stop"}]}
        data = json.dumps(body).encode()
        self.send_response(200); self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(data))); self.end_headers()
        self.wfile.write(data)
    def log_message(self, *a): pass
HTTPServer(("127.0.0.1", port), H).serve_forever()
PY
python3 "$TMP/fake_srv.py" 18193 slow & SRV=$!
out="$( HOTSWAP_LOADED_TIMEOUT=30 bash -c ". '$TMP/warmup.sh'; _preflight_warmup 18193 fake-model" 2>&1 )"; rc=$?
kill "$SRV" 2>/dev/null
check "$rc" "a first generation slower than 5s but inside the deadline passes readiness (rc=$rc)"
has "ready" "$out" "the success line says ready"
python3 "$TMP/fake_srv.py" 18194 loading & SRV=$!
out="$( HOTSWAP_LOADED_TIMEOUT=3 bash -c ". '$TMP/warmup.sh'; _preflight_warmup 18194 fake-model" 2>&1 )"; rc=$?
kill "$SRV" 2>/dev/null
check $(( rc == 0 )) "only-loading replies fail readiness at the deadline (rc=$rc)"
has "not ready" "$out" "the deadline message says not ready"

echo "== T5-4: _wait_ready_generate gives a slow first generation the remaining window =="
sed -n '/^    _wait_ready_generate() {/,/^    }/p' "$REPO/bin/local-llm-hotswap.sh" > "$TMP/wrg.sh"
[ -s "$TMP/wrg.sh" ] || { echo "FATAL: _wait_ready_generate() not found" >&2; exit 1; }
sed -i '' 's/^        //' "$TMP/wrg.sh"   # de-indent the extracted body for sourcing
python3 "$TMP/fake_srv.py" 18195 slow & SRV=$!
out="$( HOTSWAP_READY_TIMEOUT=30 bash -c ". '$TMP/wrg.sh'; _wait_ready_generate 18195 srv.log fake-model" 2>&1 )"; rc=$?
kill "$SRV" 2>/dev/null
check "$rc" "a first completion slower than the old 5s cap passes (rc=$rc)"

echo
echo "test_hotswap_wait_ready: $PASS passed, $FAIL failed"
[ "$FAIL" -eq 0 ]
