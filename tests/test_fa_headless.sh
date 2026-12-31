#!/usr/bin/env bash
# 0.68.0 Task 5: bin/fa-headless — the one advertised headless entry point for both
# lanes. A thin dispatcher: it validates the CLI, creates the run dir, exports
# LA_HEADLESS_RUNDIR and execs the REAL sibling launchers (remote in place with the
# usual PATH stubs; local from a scratch clone of bin/+config/ with a stubbed hotswap,
# the test_launcher_smoke.py fixture pattern).
#
# Usage: bash tests/test_fa_headless.sh
set -u
HERE="$(cd "$(dirname "$0")" && pwd)"
ROOT="$(cd "$HERE/.." && pwd)"
FA="$ROOT/bin/fa-headless"
. "$HERE/lib/pick_band.sh"   # FU-B2: per-run fixture band, never the live 4141-4210
RALIAS="nvidia-glm53"
LALIAS="hdtest"
passed=0; failed=0
check() {
  local ok=1 label
  if [ "$#" -eq 2 ]; then
    label="$2"; [ "$1" = "0" ] && ok=0
  else
    label="$4"
    if [ "$2" = "-eq" ]; then [ "$1" -eq "$3" ] && ok=0
    elif [ "$2" = "-ne" ]; then [ "$1" -ne "$3" ] && ok=0
    elif [ "$2" = "-lt" ]; then [ "$1" -lt "$3" ] && ok=0
    fi
  fi
  if [ "$ok" -eq 0 ]; then passed=$((passed + 1)); echo "  PASS: $label";
  else failed=$((failed + 1)); echo "  FAIL: $label"; fi
}
check_eq() {
  if [ "$1" = "$2" ]; then check 0 "$3"; else check 1 "$3 (got: $1, want: $2)"; fi
}
ck_grep() {
  if grep -q -- "$2" "$3" 2>/dev/null; then check 0 "$1"; else check 1 "$1 (pattern '$2' not in $3)"; fi
}
ck_grep_absent() {
  if grep -qF -- "$2" "$3" 2>/dev/null; then check 1 "$1 ('$2' unexpectedly in $3)"; else check 0 "$1"; fi
}
ck_file_nonempty() {
  if [ -s "$2" ]; then check 0 "$1"; else check 1 "$1 ($2 empty/missing)"; fi
}

T="$(mktemp -d "${TMPDIR:-/tmp}/fa-headless-XXXXXX")"
_fa_cleanup() {
  local pid
  pick_band_release "${BAND_PID:-}"
  for pid in $(pgrep -f "$T/stubs" 2>/dev/null) $(pgrep -f "$T/loc/bin/launch-claude-agent.sh" 2>/dev/null) $(pgrep -f "$T/p.md" 2>/dev/null); do
    kill "$pid" 2>/dev/null
  done
  rm -rf "$T"
}
trap _fa_cleanup EXIT

# FU-B2: hold a private 10-port block outside the live bands so concurrent copies of
# this suite scan disjoint bands; released inside fa_remote right before each launch.
_band="$(pick_band_hold 10 "$T/band")" || { echo "pick_band_hold failed" >&2; exit 1; }
read -r BAND_PID BAND_LO BAND_HI <<<"$_band"

mkdir -p "$T/stubs" "$T/keys" "$T/keys-empty" "$T/rundir"
printf 'sk-test-fixture-not-a-real-key\n' > "$T/keys/nvidia"
chmod 600 "$T/keys/nvidia"
printf 'HDPROMPTMARKER shim run\n' > "$T/p.md"

cat > "$T/stubs/claude" <<'STUB'
#!/bin/sh
case "${1:-}" in
  --version|-v) echo "2.1.304 (Claude Code)"; exit 0 ;;
  --help) echo "claude [options]"; exit 0 ;;
esac
printf '%s\n' "$*" >> "$HD_ARGV_LOG"
if [ "${HD_STUB_SLEEP:-0}" -gt 0 ]; then sleep "$HD_STUB_SLEEP"; fi
echo '{"result":"HEADLESS-OK","session_id":"hd-stub-1234"}'
exit "${HD_STUB_EXIT:-0}"
STUB
chmod 755 "$T/stubs/claude"

cat > "$T/stubs/litellm" <<'STUB'
#!/usr/bin/env python3
import sys, http.server
port = 4141
args = sys.argv[1:]
for i, a in enumerate(args):
    if a == "--port" and i + 1 < len(args):
        port = int(args[i + 1])
http.server.test(HandlerClass=http.server.SimpleHTTPRequestHandler, port=port)
STUB
chmod 755 "$T/stubs/litellm"

cat > "$T/stubs/curl" <<'STUB'
#!/bin/sh
echo '{"data":[{"id":"claude-opus-5"}]}'
STUB
chmod 755 "$T/stubs/curl"
printf '#!/bin/sh\nif [ "${1:-}" = --help ]; then echo "Fixture: all ports free"; exit 0; fi\nexit 1\n' > "$T/stubs/lsof"
chmod 755 "$T/stubs/lsof"

# fa_remote <name> [KEY=VAL ...] [-- <extra shim args after the prompt file>] — one
# remote-lane shim run. KEY=VAL pairs are ENV; everything after `--` goes to the shim.
fa_remote() {
  local name="$1"; shift
  local envs=() shimargs=()
  while [ $# -gt 0 ]; do
    if [ "$1" = "--" ]; then shift; shimargs=("$@"); break; fi
    envs+=("$1"); shift
  done
  : > "$T/argv-$name.log"
  pick_band_release "$BAND_PID"   # free the held band so the launcher can bind it
  env PATH="$T/stubs:$PATH" LA_LITELLM_CMD="$T/stubs/litellm" TMPDIR="$T" \
      LA_REMOTE_PROXY_PORT_MIN="$BAND_LO" LA_REMOTE_PROXY_PORT_MAX="$BAND_HI" \
      LA_REMOTE_RUNDIR="$T/rundir" HD_ARGV_LOG="$T/argv-$name.log" \
      ${envs[@]+"${envs[@]}"} \
      timeout 120 bash "$FA" remote "$RALIAS" --prompt-file "$T/p.md" \
      ${shimargs[@]+"${shimargs[@]}"} \
      > "$T/out-$name" 2> "$T/err-$name"
  echo $?
}

wait_status() {
  local dir="$1" want="$2" max="$3" s="" i=0
  while [ "$i" -lt "$max" ]; do
    s="$(cat "$dir/status" 2>/dev/null)"
    [ "$s" = "$want" ] && break
    sleep 1; i=$((i + 1))
  done
  printf '%s' "$s"
}

# ---------------------------------------------------------------------------
echo "== T5: --help exits 0 and documents never-for-handovers =="
bash "$FA" --help > "$T/help.txt" 2>&1; rc=$?
check "$rc" -eq 0 "--help exits 0 (got $rc)"
ck_grep "--help says 'never for handovers'" 'never for handovers' "$T/help.txt"

echo "== T5: validation exits 2 naming the offender =="
bash "$FA" boguslane x --prompt t > "$T/out-lane" 2>&1; rc=$?
check "$rc" -eq 2 "unknown lane => exit 2 (got $rc)"
ck_grep "the refusal names the lane" 'boguslane' "$T/out-lane"
bash "$FA" remote "$RALIAS" --bogus > "$T/out-flag" 2>&1; rc=$?
check "$rc" -eq 2 "unknown flag => exit 2 (got $rc)"
ck_grep "the refusal names the flag" '--bogus' "$T/out-flag"
bash "$FA" remote "$RALIAS" > "$T/out-noprompt" 2>&1; rc=$?
check "$rc" -eq 2 "neither prompt option => exit 2 (got $rc)"
ck_grep "the refusal names the missing prompt option" '--prompt' "$T/out-noprompt"
bash "$FA" remote > "$T/out-noalias" 2>&1; rc=$?
check "$rc" -eq 2 "missing alias => exit 2 (got $rc)"
bash "$FA" remote "$RALIAS" --prompt-file "$T/p.md" --prompt x > "$T/out-both" 2>&1; rc=$?
check "$rc" -eq 2 "both prompt options => exit 2 (got $rc)"
ck_grep "the refusal names the mutual exclusion" 'mutually exclusive' "$T/out-both"

echo "== T5: remote done through the shim =="
rc=$(fa_remote run1 LA_API_KEYS_DIR="$T/keys")
check "$rc" -eq 0 "shim remote run exits 0 (got $rc)"
dir="$(sed -n 's/^run: //p' "$T/out-run1" | head -1)"
if [ -n "$dir" ] && [ -d "$dir" ]; then check 0 "first stdout line names a real run dir"; else check 1 "first stdout line names a real run dir (got: '$dir')"; fi
check_eq "$(cat "$dir/status" 2>/dev/null)" "done" "status is done"
ck_file_nonempty "the stub claude ran" "$T/argv-run1.log"
python3 - "$dir/meta.json" > "$T/meta-run1.log" 2>&1 <<'PY'
import json, sys
m = json.load(open(sys.argv[1]))
assert m["lane"] == "remote" and m["alias"] == "nvidia-glm53", m
assert m["exit_code"] == 0, m
print("META_OK")
PY
check "$?" -eq 0 "meta.json lane=remote via the shim"

echo "== T5: --background through the shim (< 10 s, then done) =="
# Bound is < 10 s, not < 5: under gate load (-n 4) the parent's pre-fork prologue
# (roster source, version probe) measured ~5-6 s (same as test_headless_background.sh
# T3, which relaxed to < 10 s for the same reason). The discriminant stays sharp: the
# stub sleeps 30 s, so a NON-detached parent blocks >= 30 s, far above the bound.
start=$(date +%s)
rc=$(fa_remote bg LA_API_KEYS_DIR="$T/keys" HD_STUB_SLEEP=30 -- --background)
# note: the trailing `-- --background` above reaches the SHIM (not env)
elapsed=$(( $(date +%s) - start ))
check "$rc" -eq 0 "shim --background parent exits 0 (got $rc)"
check "$elapsed" -lt 10 "parent returned in < 10 s (got ${elapsed}s)"
bdir="$(sed -n 's/^run: //p' "$T/out-bg" | head -1)"
check_eq "$(cat "$bdir/status" 2>/dev/null)" "running" "status is running right after return"
s="$(wait_status "$bdir" "done" 60)"
check_eq "$s" "done" "detached run through the shim reached done"

echo "== T5: --resumable through the shim (session_id + reopen line) =="
rc=$(fa_remote resum LA_API_KEYS_DIR="$T/keys" LA_HEADLESS_RESUMABLE=1)
check "$rc" -eq 0 "shim resumable run exits 0 (got $rc)"
rdir="$(sed -n 's/^run: //p' "$T/out-resum" | head -1)"
check_eq "$(cat "$rdir/session_id" 2>/dev/null)" "hd-stub-1234" "session_id recorded"
check_eq "$(tail -1 "$T/out-resum")" "launch-remote-window.sh $RALIAS -- --resume hd-stub-1234" \
  "LAST stdout line is the reopen command"
ck_grep_absent "argv OMITS the default persistence flag when resumable" '--no-session-persistence' "$T/argv-resum.log"

echo "== T5: shim early failure (no credential) => failed + refusal in log =="
rc=$(fa_remote nokeys LA_API_KEYS_DIR="$T/keys-empty")
check "$rc" -ne 0 "no credential => non-zero rc (got $rc)"
kdir="$(sed -n 's/^run: //p' "$T/out-nokeys" | head -1)"
check_eq "$(cat "$kdir/status" 2>/dev/null)" "failed" "status is failed"
ck_grep "the refusal is in the run log" "no credential" "$kdir/log"

echo "== T5: --list prints the runs, newest last =="
env LA_REMOTE_RUNDIR="$T/rundir" TMPDIR="$T" bash "$FA" --list > "$T/list.txt" 2>&1; rc=$?
check "$rc" -eq 0 "--list exits 0 (got $rc)"
ck_grep "--list shows the done run with status+lane/alias" "done remote/$RALIAS" "$T/list.txt"
ck_grep "--list line carries the run dir path" "$dir" "$T/list.txt"
if [ "$(grep -c . "$T/list.txt")" -ge 3 ]; then check 0 "--list lists all shim runs (>=3 lines)"; else check 1 "--list lists all shim runs (got $(grep -c . "$T/list.txt") lines)"; fi

echo "== T5: local done through the shim (scratch clone of bin/+config/) =="
L="$T/loc"
mkdir -p "$L"
cp -RL "$ROOT/bin" "$ROOT/config" "$L/" 2>/dev/null
mkdir -p "$L/home" "$L/live" "$L/cfgdir" "$L/state"
printf '{"projects": {}}\n' > "$L/cfgdir/.claude.json"
printf 'la_register hdtest models/hdtest rapid "" "" "" "claude-opus-5" medium\n' > "$L/live/config.local.sh"
cat > "$L/bin/local-llm-hotswap.sh" <<'STUB'
#!/bin/sh
echo "SUCCESS_PORT=45999"
echo "DISPATCH_MODEL=claude-opus-5"
STUB
chmod 755 "$L/bin/local-llm-hotswap.sh"
: > "$T/argv-local.log"
env HOME="$L/home" TMPDIR="$T" LA_LIVE_CONFIG_DIR="$L/live" CLAUDE_CONFIG_DIR="$L/cfgdir" \
    XDG_STATE_HOME="$L/state" PATH="$T/stubs:$PATH" LA_REMOTE_RUNDIR="$T/rundir" \
    HD_ARGV_LOG="$T/argv-local.log" \
    timeout 120 bash "$L/bin/fa-headless" local "$LALIAS" --prompt-file "$T/p.md" \
    > "$T/out-local" 2> "$T/err-local" < /dev/null; rc=$?
check "$rc" -eq 0 "shim local run exits 0 (got $rc)"
ldir="$(sed -n 's/^run: //p' "$T/out-local" | head -1)"
if [ -n "$ldir" ] && [ -d "$ldir" ]; then check 0 "local run dir printed"; else check 1 "local run dir printed (got: '$ldir')"; fi
check_eq "$(cat "$ldir/status" 2>/dev/null)" "done" "local status is done"
python3 - "$ldir/meta.json" > "$T/meta-local.log" 2>&1 <<'PY'
import json, sys
m = json.load(open(sys.argv[1]))
assert m["lane"] == "local" and m["alias"] == "hdtest" and m["port"] == 45999, m
assert m["exit_code"] == 0, m
print("META_OK")
PY
check "$?" -eq 0 "meta.json lane=local port=45999 via the shim"
ck_grep "the prompt CONTENT reached claude through the shim" 'HDPROMPTMARKER' "$T/argv-local.log"

echo "== T5: a run folder is single-use — a finished or claimed folder is refused, its result kept =="
# Re-pointing a launcher at a FINISHED run folder (e.g. to "resume" it) must refuse with a
# clear message and leave the old result.json/status untouched (no lost result). A folder
# another launch already claimed (meta.json present) is refused too: two runs never share one.
# A DISTINCT original result: the stub always prints the same JSON, so without this an
# overwrite would be byte-identical and the "untouched" check could never fail.
printf '{"result":"ORIGINAL-RUN1-KEEP"}\n' > "$dir/result.json"
cp "$dir/result.json" "$T/run1-result.keep"
: > "$T/argv-reuse.log"
pick_band_release "$BAND_PID"
env PATH="$T/stubs:$PATH" LA_LITELLM_CMD="$T/stubs/litellm" TMPDIR="$T" LA_API_KEYS_DIR="$T/keys" \
    LA_REMOTE_PROXY_PORT_MIN="$BAND_LO" LA_REMOTE_PROXY_PORT_MAX="$BAND_HI" \
    HD_ARGV_LOG="$T/argv-reuse.log" LA_HEADLESS_RUNDIR="$dir" LA_HEADLESS_RESUMABLE=1 \
    timeout 60 bash "$ROOT/bin/remote-session.sh" "$RALIAS" --prompt-file "$T/p.md" \
    > "$T/out-reuse" 2> "$T/err-reuse" < /dev/null; rc=$?
check "$rc" -eq 2 "remote: a finished run folder => exit 2 (got $rc)"
ck_grep "remote: the refusal says the run already finished" 'already finished' "$T/err-reuse"
ck_file_empty_or_missing() { if [ ! -s "$2" ]; then check 0 "$1"; else check 1 "$1 ($2 non-empty)"; fi; }
ck_file_empty_or_missing "remote: claude never ran on the finished folder" "$T/argv-reuse.log"
if cmp -s "$dir/result.json" "$T/run1-result.keep"; then check 0 "remote: the finished run's result.json is untouched"
else check 1 "remote: the finished run's result.json is untouched"; fi
check_eq "$(cat "$dir/status" 2>/dev/null)" "done" "remote: the finished run's status is still done"

printf '{"result":"ORIGINAL-LOCAL-KEEP"}\n' > "$ldir/result.json"
cp "$ldir/result.json" "$T/local-result.keep"
: > "$T/argv-lreuse.log"
env HOME="$L/home" TMPDIR="$T" LA_LIVE_CONFIG_DIR="$L/live" CLAUDE_CONFIG_DIR="$L/cfgdir" \
    XDG_STATE_HOME="$L/state" PATH="$T/stubs:$PATH" LA_REMOTE_RUNDIR="$T/rundir" \
    HD_ARGV_LOG="$T/argv-lreuse.log" LA_HEADLESS_RUNDIR="$ldir" \
    timeout 60 bash "$L/bin/launch-claude-agent.sh" "$LALIAS" --prompt-file "$T/p.md" \
    > "$T/out-lreuse" 2> "$T/err-lreuse" < /dev/null; rc=$?
check "$rc" -eq 2 "local: a finished run folder => exit 2 (got $rc)"
ck_grep "local: the refusal says the run already finished" 'already finished' "$T/err-lreuse"
ck_file_empty_or_missing "local: claude never ran on the finished folder" "$T/argv-lreuse.log"
if cmp -s "$ldir/result.json" "$T/local-result.keep"; then check 0 "local: the finished run's result.json is untouched"
else check 1 "local: the finished run's result.json is untouched"; fi

cdir="$T/claimed"; mkdir -p "$cdir"
printf 'running\n' > "$cdir/status"
printf '{"lane": "remote", "launcher_pid": 1}\n' > "$cdir/meta.json"
: > "$T/argv-claimed.log"
env PATH="$T/stubs:$PATH" TMPDIR="$T" LA_API_KEYS_DIR="$T/keys" HD_ARGV_LOG="$T/argv-claimed.log" \
    LA_HEADLESS_RUNDIR="$cdir" timeout 60 bash "$ROOT/bin/remote-session.sh" "$RALIAS" --prompt-file "$T/p.md" \
    > "$T/out-claimed" 2> "$T/err-claimed" < /dev/null; rc=$?
check "$rc" -eq 2 "a folder another launch already claimed => exit 2 (got $rc)"
ck_grep "the refusal says the folder is already in use" 'already in use' "$T/err-claimed"
ck_file_empty_or_missing "claude never ran on the claimed folder" "$T/argv-claimed.log"

echo "== M2: a launcher refusal BEFORE its headless block never leaves the shim's folder 'running' =="
# The shim creates the folder (status running) and only then hands off; a launcher that
# refuses its arguments early (bad prompt file, empty prompt) must not leave a zombie run.
_running_count() { env LA_REMOTE_RUNDIR="$1" TMPDIR="$T" bash "$FA" --list 2>/dev/null | grep -c ' running '; }
RR="$T/rundir-refuse"; mkdir -p "$RR"
env HOME="$L/home" TMPDIR="$T" LA_LIVE_CONFIG_DIR="$L/live" CLAUDE_CONFIG_DIR="$L/cfgdir" \
    XDG_STATE_HOME="$L/state" PATH="$T/stubs:$PATH" LA_REMOTE_RUNDIR="$RR" \
    timeout 60 bash "$L/bin/fa-headless" local "$LALIAS" --prompt-file "$T/gone.md" \
    > "$T/out-lrefuse" 2> "$T/err-lrefuse" < /dev/null; rc=$?
check "$rc" -eq 2 "local: a missing prompt file through the shim => exit 2 (got $rc)"
env PATH="$T/stubs:$PATH" TMPDIR="$T" LA_API_KEYS_DIR="$T/keys" LA_REMOTE_RUNDIR="$RR" \
    timeout 60 bash "$FA" remote "$RALIAS" --prompt "   " > "$T/out-rrefuse" 2> "$T/err-rrefuse" < /dev/null; rc=$?
check "$rc" -eq 2 "remote: an empty prompt through the shim => exit 2 (got $rc)"
n_run="$(_running_count "$RR")"
check_eq "$n_run" "0" "no run folder is left 'running' after early refusals"
n_failed="$(env LA_REMOTE_RUNDIR="$RR" TMPDIR="$T" bash "$FA" --list 2>/dev/null | grep -c ' failed ')"
check_eq "$n_failed" "2" "both refused runs read 'failed'"
rf="$(env LA_REMOTE_RUNDIR="$RR" TMPDIR="$T" bash "$FA" --list 2>/dev/null | head -1 | cut -d' ' -f1)"
ck_grep "the refused run's log names the launcher's refusal" 'refused' "$rf/log"

echo
echo "$passed passed, $failed failed"
[ "$failed" -eq 0 ]
