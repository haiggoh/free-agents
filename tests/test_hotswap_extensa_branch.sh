#!/usr/bin/env bash
# test_hotswap_extensa_branch.sh — plan Task 5: hotswap's serve=extensa branch (CUDA-only, pin-only).
#
# Drives the REAL hotswap against a stub extensa binary + server. The stub follows upstream's
# documented interface (assumed, not measured — no CUDA host here): `extensa serve DIR --dflash D
# --host H --port P --idle-sleep S --model-name NAME`; /v1/models lists NAME; /health may report
# "sleeping": true after --idle-sleep. Covers the plan's Review Focus 1/2/3/5 plus the
# LA_EXTENSA_BIN override and the pin-only vocabulary rule.
set -uo pipefail
cd "$(dirname "${BASH_SOURCE[0]}")/.." || exit 1
REPO="$PWD"

case "${1:-}" in -h|--help) awk 'NR>1 && /^#/ {sub(/^# ?/,""); print; next} NR>1 {exit}' "$0"; exit 0 ;; esac

pass=0 fail=0
ok()  { printf '  ✓ %s\n' "$1"; pass=$((pass+1)); }
bad() { printf '  ✗ %s\n' "$1"; fail=$((fail+1)); }

PORT=$(( 9800 + ($$ % 80) ))
WORK="$(mktemp -d)"; FIX="$(mktemp -d)"
_port_only() { for p in $(/usr/sbin/lsof -t -i :$PORT -sTCP:LISTEN 2>/dev/null); do kill -9 "$p" 2>/dev/null; done; return 0; }
_cleanup() { _port_only; rm -rf "$WORK" "$FIX"; }
trap _cleanup EXIT
_port_only

echo "hotswap extensa branch:"

STUB_PY="$FIX/stub-server.py"
cat > "$STUB_PY" <<'PY'
import sys, json, http.server
a = sys.argv
port = int(a[a.index("--port") + 1])
name = a[a.index("--model-name") + 1] if "--model-name" in a else "extensa"
class H(http.server.BaseHTTPRequestHandler):
    def _json(self, code, obj):
        b = json.dumps(obj).encode()
        self.send_response(code); self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(b))); self.end_headers(); self.wfile.write(b)
    def do_GET(self):
        if self.path.startswith("/health"):
            self._json(200, {"status": "ok", "sleeping": True})   # idle-slept server: still alive
        else:
            self._json(200, {"object": "list", "data": [{"id": name, "object": "model"}]})
    def do_POST(self):
        self.rfile.read(int(self.headers.get("Content-Length") or 0))
        self._json(200, {"choices": [{"finish_reason": "length", "message": {"content": "x"}}], "model": name})
    def log_message(self, *x): pass
http.server.HTTPServer(("127.0.0.1", port), H).serve_forever()
PY
EXT_BIN="$FIX/extensa"
cat > "$EXT_BIN" <<STUB
#!/bin/bash
printf '%s\n' "\$*" >> "\$EXT_ARGV"
case "\$1" in --version|--help) echo "extensa 0.7.0"; exit 0 ;; serve) exec /usr/bin/python3 "\$STUB_PY" "\$@" ;; esac
exit 0
STUB
chmod +x "$EXT_BIN"

MODELS="$WORK/models"
mk_model() {   # <subdir> <model_type> [with-drafter]
  mkdir -p "$MODELS/$1"; printf '{"model_type":"%s"}' "$2" > "$MODELS/$1/config.json"
  # la-vram-preflight refuses a dir with no file > 1 MiB ("metadata-only shell"): a sparse 2 MiB weight
  /usr/bin/truncate -s 2M "$MODELS/$1/model-00001-of-00001.safetensors" 2>/dev/null \
    || /bin/dd if=/dev/zero of="$MODELS/$1/model-00001-of-00001.safetensors" bs=1m count=2 2>/dev/null
  [ "${3:-}" = drafter ] && mkdir -p "$MODELS/$1-dflash2" && printf '{}' > "$MODELS/$1-dflash2/config.json"
  return 0
}
mk_model qwen4-35b qwen4_moe drafter
mk_model qwen4-nodraft qwen4_moe
mk_model llama-wrong llama drafter

SCRATCH="$WORK/repo"; mkdir -p "$SCRATCH"
cp -RL "$REPO/bin" "$REPO/config" "$SCRATCH/" 2>/dev/null
# Hermeticity: stub the RAM preflight so this suite never reads live machine RAM.
# The real preflight probes vm_stat/sysctl and refuses on a loaded box, so every hotswap
# path (not just the happy one) short-circuits with "Not launching ... RAM preflight".
printf '#!/bin/sh\nexit 0\n' > "$SCRATCH/bin/la-ram-preflight.sh"
chmod +x "$SCRATCH/bin/la-ram-preflight.sh"
rm -f "$SCRATCH/config/config.local.sh"
cat > "$SCRATCH/config/config.local.sh" <<CFG
LA_MODELS_DIR=$MODELS
LA_PORT_START=$PORT
LA_PORT_MAX=$PORT
LA_RAPID_BIN=/nonexistent/rapid-mlx
LA_OMLX_BIN=/nonexistent/omlx
LA_VENV=/nonexistent/venv/bin
la_register ext-qwen4 qwen4-35b extensa "" "" false "" high "" "" ""
la_register ext-nodraft qwen4-nodraft extensa "" "" false "" high "" "" ""
la_register ext-wrong llama-wrong extensa "" "" false "" high "" "" ""
CFG

run() { env -u LA_LIVE_CONFIG_DIR EXT_ARGV="$FIX/argv.log" STUB_PY="$STUB_PY" \
        LA_CONFIG_DIR="$SCRATCH/config" LA_USER_STATE_DIR="$WORK/state" \
        HOTSWAP_READY_TIMEOUT="${EXT_TEST_READY_TIMEOUT:-25}" LA_HOTSWAP_PREFLIGHT=1 \
        "$@" 2>&1; }
hs() { run env LA_EXTENSA_BIN="$EXT_BIN" "$SCRATCH/bin/local-llm-hotswap.sh" "$@"; }

# 1. Review Focus 1: no extensa binary on this host -> refuse naming cuda-extensa + install, launch nothing.
: > "$FIX/argv.log"
out=$(run "$SCRATCH/bin/local-llm-hotswap.sh" ext-qwen4); rc=$?
if [ $rc -ne 0 ] && grep -q 'cuda-extensa' <<<"$out" && grep -q 'install' <<<"$out"; then
  ok "no extensa binary: refuses naming cuda-extensa and the install command"
else bad "no-binary refusal missing (rc=$rc): $(tail -3 <<<"$out" | tr '\n' ' ')"; fi

# 2. LA_EXTENSA_BIN set but not runnable -> abort naming the variable.
out=$(run env LA_EXTENSA_BIN=/nonexistent/extensa "$SCRATCH/bin/local-llm-hotswap.sh" ext-qwen4); rc=$?
if [ $rc -ne 0 ] && grep -q 'LA_EXTENSA_BIN' <<<"$out"; then ok "a set-but-dead LA_EXTENSA_BIN aborts naming the variable"
else bad "dead LA_EXTENSA_BIN not named (rc=$rc): $(tail -2 <<<"$out" | tr '\n' ' ')"; fi

# 3. Review Focus 2: a non-qwen4 architecture pinned to extensa -> refuse, never launch.
: > "$FIX/argv.log"
out=$(hs ext-wrong); rc=$?
if [ $rc -ne 0 ] && grep -q 'qwen4_moe' <<<"$out" && [ ! -s "$FIX/argv.log" ]; then
  ok "a non-qwen4_moe model refuses by architecture before launching"
else bad "wrong-architecture refusal missing (rc=$rc): $(tail -2 <<<"$out" | tr '\n' ' ')"; fi

# 4. Review Focus 3: missing drafter -> refuse naming the drafter repo, unless LA_EXTENSA_NO_DFLASH=1.
: > "$FIX/argv.log"
out=$(hs ext-nodraft); rc=$?
if [ $rc -ne 0 ] && grep -q 'Qwen4-35B-A3B-Dflash2' <<<"$out" && [ ! -s "$FIX/argv.log" ]; then
  ok "a missing drafter refuses naming RadixArk/Qwen4-35B-A3B-Dflash2"
else bad "missing-drafter refusal missing (rc=$rc): $(tail -2 <<<"$out" | tr '\n' ' ')"; fi

# 5. Happy path: launch with the drafter, the spoof id served by --model-name, idle-sleep.
: > "$FIX/argv.log"
out=$(hs ext-qwen4); rc=$?
if grep -q "SUCCESS_PORT=$PORT" <<<"$out"; then ok "an extensa registration launches and prints SUCCESS_PORT"
else bad "no SUCCESS_PORT (rc=$rc): $(tail -3 <<<"$out" | tr '\n' ' ')"; fi
argv="$(head -1 "$FIX/argv.log" 2>/dev/null)"
for want in "serve $MODELS/qwen4-35b " "--dflash $MODELS/qwen4-35b-dflash2" "--host 127.0.0.1" "--port $PORT" "--idle-sleep 300" "--model-name "; do
  case "$argv" in *"$want"*) ok "argv carries '$want'" ;; *) bad "argv lacks '$want': $argv" ;; esac
done
# 5b. 0.87.0 QC: the plan demands the ADVERTISED id be asserted, not just the flag's presence —
#     a wrong served id would have dispatch sending prompts for a model the server does not list.
#     The advertised id is the Claude-facing spoof id (plan Task 5: "serves the Claude model id
#     itself"); pinned literally — a deliberate default change updates this pin.
mn="$(printf '%s' "$argv" | tr ' ' '\n' | grep -A1 -x -- '--model-name' | tail -1)"
if [ "$mn" = "claude-opus-5-5" ]; then
  ok "--model-name serves the advertised Claude id (claude-opus-5-5), not a placeholder"
else
  bad "--model-name serves '$mn', expected the advertised id claude-opus-5-5: $argv"
fi

# 6. Review Focus 5: reuse a healthy server even while it reports sleeping (never relaunch it).
: > "$FIX/argv.log"
out2=$(hs ext-qwen4)
if grep -q 'already healthy' <<<"$out2" && [ ! -s "$FIX/argv.log" ]; then
  ok "a sleeping healthy server is REUSED, not relaunched"
else bad "no reuse of the sleeping server: $(tail -3 <<<"$out2" | tr '\n' ' ')"; fi
_port_only

# 7. LA_EXTENSA_NO_DFLASH=1 launches the drafterless model without --dflash.
: > "$FIX/argv.log"
out=$(run env LA_EXTENSA_BIN="$EXT_BIN" LA_EXTENSA_NO_DFLASH=1 "$SCRATCH/bin/local-llm-hotswap.sh" ext-nodraft)
argv="$(head -1 "$FIX/argv.log" 2>/dev/null)"
if grep -q "SUCCESS_PORT=$PORT" <<<"$out" && [[ "$argv" != *--dflash* ]]; then
  ok "LA_EXTENSA_NO_DFLASH=1 launches without --dflash"
else bad "NO_DFLASH opt-out did not launch cleanly: $argv $(tail -2 <<<"$out" | tr '\n' ' ')"; fi
_port_only

# 8. Pin-only: extensa is a legal pin, never what a generic value resolves to.
# Sources config.example.sh too (la_load_config's fallback branch): without it
# LA_DEFAULT_MLX_BACKEND is unset here and every generic resolution printed an empty
# line — the generic half of this assertion could never fail (0.87.0 mutation drill).
res=$(bash -c '. "$1/config/config-lib.sh"; . "$1/config/config.example.sh"; la_resolve_serve extensa; for g in "" mlx auto; do la_resolve_serve "$g"; done' _ "$SCRATCH")
first=$(head -1 <<<"$res"); rest=$(tail -n +2 <<<"$res")
if [ "$first" = extensa ] && ! grep -qx extensa <<<"$rest"; then ok "extensa is a pin; generic values never resolve to it"
else bad "vocabulary wrong: pin='$first' generic='$(tr '\n' ' ' <<<"$rest")'"; fi

# 9. 0.87.0 QC: LA_EXTENSA_DFLASH_DIR set but nonexistent must refuse naming the directory
#    (the check was implemented but untested — QC finding; deleting it left the suite green).
out=$(run env LA_EXTENSA_BIN="$EXT_BIN" LA_EXTENSA_DFLASH_DIR="$MODELS/no-such-drafter" "$SCRATCH/bin/local-llm-hotswap.sh" ext-qwen4); rc=$?
if [ "$rc" -ne 0 ] && grep -q 'no-such-drafter' <<<"$out"; then
  ok "LA_EXTENSA_DFLASH_DIR set-but-nonexistent refuses naming the directory"
else
  bad "dflash-dir refusal missing (rc=$rc): $(tail -3 <<<"$out" | tr '\n' ' ')"
fi

# 10. Review 2026-12-21: with LA_EXTENSA_NO_DFLASH=1 the generic drafter gate is skipped, so ONLY the
#     explicit-override check stops a set-but-missing LA_EXTENSA_DFLASH_DIR from being silently ignored.
out=$(run env LA_EXTENSA_BIN="$EXT_BIN" LA_EXTENSA_NO_DFLASH=1 LA_EXTENSA_DFLASH_DIR="$MODELS/no-such-drafter" "$SCRATCH/bin/local-llm-hotswap.sh" ext-qwen4); rc=$?
if [ "$rc" -ne 0 ] && grep -q 'no-such-drafter' <<<"$out"; then
  ok "NO_DFLASH=1 does not excuse a set-but-nonexistent LA_EXTENSA_DFLASH_DIR"
else
  bad "NO_DFLASH=1 silently ignored a broken LA_EXTENSA_DFLASH_DIR (rc=$rc): $(tail -3 <<<"$out" | tr '\n' ' ')"
fi

echo "$pass passed, $fail failed"
[ "$fail" -eq 0 ]
