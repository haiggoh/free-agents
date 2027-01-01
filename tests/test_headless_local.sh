#!/usr/bin/env bash
# 0.68.0 Task 4: local launcher parity — launch-claude-agent.sh gains --prompt-file /
# --prompt / `--` passthrough / --background and the same LA_HEADLESS_RUNDIR headless
# env contract as remote-session.sh (implemented ONCE here; the omlx / rapid-auto
# variants do not exec through this script).
#
# Fixture: a scratch clone of bin/ + config/ (the test_launcher_smoke.py pattern), a
# stubbed local-llm-hotswap.sh printing SUCCESS_PORT=45999 + DISPATCH_MODEL=claude-opus-5
# (LA_CUR_SERVE=rapid, so the spoof id resolves with NO server and NO curl), and a
# PATH-stubbed claude recording argv. The WHOLE suite runs with stdin < /dev/null.
#
# Usage: bash tests/test_headless_local.sh
set -u
HERE="$(cd "$(dirname "$0")" && pwd)"
ROOT="$(cd "$HERE/.." && pwd)"
ALIAS="hdtest"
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

T="$(mktemp -d "${TMPDIR:-/tmp}/hd-local-XXXXXX")"
_hd_cleanup() {
  local pid
  for pid in $(pgrep -f "$T/stubs" 2>/dev/null) $(pgrep -f "$T/bin/launch-claude-agent.sh" 2>/dev/null); do
    kill "$pid" 2>/dev/null
  done
  rm -rf "$T"
}
trap _hd_cleanup EXIT

# Scratch clone of the launcher + its config (the test_launcher_smoke.py fixture pattern)
cp -RL "$ROOT/bin" "$ROOT/config" "$T/" 2>/dev/null
mkdir -p "$T/stubs" "$T/home" "$T/live" "$T/cfgdir" "$T/state"
printf '{"projects": {}}\n' > "$T/cfgdir/.claude.json"
# One registered alias, serve=rapid: the spoof id resolves from DISPATCH_MODEL with no server
printf 'la_register hdtest models/hdtest rapid "" "" "" "claude-opus-5" medium\n' > "$T/live/config.local.sh"
# Stubbed hotswap: prints the success contract and records that it RAN
cat > "$T/bin/local-llm-hotswap.sh" <<'STUB'
#!/bin/sh
[ -n "${HOTSWAP_MARKER:-}" ] && touch "$HOTSWAP_MARKER"
echo "SUCCESS_PORT=45999"
echo "DISPATCH_MODEL=claude-opus-5"
STUB
chmod 755 "$T/bin/local-llm-hotswap.sh"

printf 'HDPROMPTMARKER local headless thing\n' > "$T/p.md"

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
cat > "$T/stubs/curl" <<'STUB'
#!/bin/sh
echo '{"data":[{"id":"claude-opus-5"}]}'
STUB
chmod 755 "$T/stubs/curl"
printf '#!/bin/sh\nif [ "${1:-}" = --help ]; then echo "Fixture: all ports free"; exit 0; fi\nexit 1\n' > "$T/stubs/lsof"
chmod 755 "$T/stubs/lsof"

# hd_run <name> <rundir> [KEY=VAL ...] — one sandboxed headless launch (stdin /dev/null).
# Extra KEY=VAL pairs are ENV for the launch; launcher args are fixed (alias + prompt
# file + a `-- --hd-passthru-flag` passthrough, asserted in the first case).
hd_run() {
  local name="$1" dir="$2"; shift 2
  : > "$T/argv-$name.log"
  env HOME="$T/home" TMPDIR="$T" LA_LIVE_CONFIG_DIR="$T/live" CLAUDE_CONFIG_DIR="$T/cfgdir" \
      XDG_STATE_HOME="$T/state" PATH="$T/stubs:$PATH" \
      HD_ARGV_LOG="$T/argv-$name.log" HOTSWAP_MARKER="$T/hotswap-$name" \
      LA_HEADLESS_RUNDIR="$dir" "$@" \
      timeout 120 bash "$T/bin/launch-claude-agent.sh" "$ALIAS" --prompt-file "$T/p.md" -- --hd-passthru-flag \
      > "$T/out-$name" 2> "$T/err-$name" < /dev/null
  echo $?
}

# wait_status <dir> <want> <max_s> — bounded wait; echoes the last status seen
wait_status() {
  local dir="$1" want="$2" max="$3" s="" i=0
  while [ "$i" -lt "$max" ]; do
    s="$(cat "$dir/status" 2>/dev/null)"
    [ "$s" = "$want" ] && break
    sleep 1; i=$((i + 1))
  done
  printf '%s' "$s"
}

# meta_local_ok <meta.json> <want_exit_code>
meta_local_ok() {
  python3 - "$1" "$2" <<'PY'
import json, sys
m = json.load(open(sys.argv[1]))
want = int(sys.argv[2])
assert m["lane"] == "local", m
assert m["port"] == 45999, m
assert m["exit_code"] == want, m
assert m.get("launcher_pid"), m
assert str(m.get("prompt_source", "")).endswith("p.md"), m
print("META_OK")
PY
}

# ---------------------------------------------------------------------------
echo "== T4: foreground headless local run — prompt CONTENT reaches argv, not the path =="
dir="$T/hd-run1"; mkdir -p "$dir"
rc=$(hd_run run1 "$dir")
check "$rc" -eq 0 "foreground headless local launch exits 0 (got $rc)"
check_eq "$(head -1 "$T/out-run1")" "run: $dir" "first stdout line is 'run: <dir>'"
check_eq "$(cat "$dir/status" 2>/dev/null)" "done" "status is done"
ck_file_nonempty "the stub claude ran (argv log non-empty)" "$T/argv-run1.log"
check_eq "$(cat "$dir/result.json" 2>/dev/null)" '{"result":"HEADLESS-OK","session_id":"hd-stub-1234"}' \
  "result.json byte-equals the stub's JSON stdout"
ck_grep "the prompt CONTENT reaches claude's argv" 'HDPROMPTMARKER' "$T/argv-run1.log"
ck_grep_absent "the prompt file PATH never reaches claude" "$T/p.md" "$T/argv-run1.log"
ck_grep_absent "the --prompt-file flag never reaches claude" '--prompt-file' "$T/argv-run1.log"
if grep -qE -- '(^| )-p( |$)' "$T/argv-run1.log" 2>/dev/null; then check 0 "argv carries -p"; else check 1 "argv carries -p (no standalone -p in $T/argv-run1.log)"; fi
ck_grep "argv carries --output-format json" '--output-format json' "$T/argv-run1.log"
ck_grep "argv carries --no-session-persistence (quiet by default)" '--no-session-persistence' "$T/argv-run1.log"
ck_grep "the double-dash passthrough reaches claude's argv" '--hd-passthru-flag' "$T/argv-run1.log"
if meta_local_ok "$dir/meta.json" 0 > "$T/meta-run1.log" 2>&1; then
  check 0 "meta.json: lane=local, port=45999, exit_code=0, launcher_pid, prompt_source"
else
  check 1 "meta.json: lane=local, port=45999, exit_code=0, launcher_pid, prompt_source"
  tail -5 "$T/meta-run1.log"
fi

echo "== T4: stub exit 3 => failed + exit_code=3, rc propagated =="
dir="$T/hd-run3"; mkdir -p "$dir"
rc=$(hd_run run3 "$dir" HD_STUB_EXIT=3)
check "$rc" -eq 3 "launcher rc == claude's rc (got $rc)"
check_eq "$(cat "$dir/status" 2>/dev/null)" "failed" "status is failed"
if meta_local_ok "$dir/meta.json" 3 > "$T/meta-run3.log" 2>&1; then
  check 0 "meta.json exit_code=3"
else
  check 1 "meta.json exit_code=3"
  tail -5 "$T/meta-run3.log"
fi

echo "== T4: C0 refusal BEFORE hotswap — a bad prompt file never costs a server start =="
env HOME="$T/home" TMPDIR="$T" LA_LIVE_CONFIG_DIR="$T/live" CLAUDE_CONFIG_DIR="$T/cfgdir" \
    XDG_STATE_HOME="$T/state" PATH="$T/stubs:$PATH" HOTSWAP_MARKER="$T/hotswap-refused" \
    timeout 30 bash "$T/bin/launch-claude-agent.sh" "$ALIAS" --prompt-file "$T/missing.md" \
    > "$T/out-refused" 2>&1 < /dev/null; rc=$?
check "$rc" -eq 2 "missing prompt file => exit 2 (got $rc)"
ck_grep "the refusal names the missing path" "missing.md" "$T/out-refused"
if [ ! -e "$T/hotswap-refused" ]; then check 0 "hotswap NEVER ran (no marker)"; else check 1 "hotswap NEVER ran (marker exists)"; fi

echo "== T4: --background detaches (< 5 s), run reaches done =="
dir=""
start=$(date +%s)
env HOME="$T/home" TMPDIR="$T" LA_LIVE_CONFIG_DIR="$T/live" CLAUDE_CONFIG_DIR="$T/cfgdir" \
    XDG_STATE_HOME="$T/state" PATH="$T/stubs:$PATH" HD_ARGV_LOG="$T/argv-bg.log" \
    timeout 120 bash "$T/bin/launch-claude-agent.sh" "$ALIAS" --prompt-file "$T/p.md" --background \
    > "$T/out-bg" 2> "$T/err-bg" < /dev/null; rc=$?
elapsed=$(( $(date +%s) - start ))
check "$rc" -eq 0 "--background parent exits 0 (got $rc)"
check "$elapsed" -lt 5 "parent returned in < 5 s (got ${elapsed}s)"
dir="$(sed -n 's/^run: //p' "$T/out-bg" | head -1)"
if [ -n "$dir" ] && [ -d "$dir" ]; then check 0 "first stdout line names a real run dir"; else check 1 "first stdout line names a real run dir (got: '$dir')"; fi
check_eq "$(head -1 "$T/out-bg")" "run: $dir" "the run: line is the FIRST stdout line"
check_eq "$(cat "$dir/status" 2>/dev/null)" "running" "status is running right after the parent returned"
s="$(wait_status "$dir" "done" 40)"
check_eq "$s" "done" "detached local child reached done (bounded wait)"
ck_file_nonempty "the stub claude ran in the child" "$T/argv-bg.log"

echo "== T4: the detached LOCAL run survives a kill -9 of the caller's whole process group =="
# Do-not 3 on the local lane: the caller leads its OWN group (python setpgrp, like a
# Bash-tool job); the group is SIGKILLed right after `run:` while the stub still sleeps.
: > "$T/argv-surv.log"
env HOME="$T/home" TMPDIR="$T" LA_LIVE_CONFIG_DIR="$T/live" CLAUDE_CONFIG_DIR="$T/cfgdir" \
    XDG_STATE_HOME="$T/state" PATH="$T/stubs:$PATH" HD_ARGV_LOG="$T/argv-surv.log" HD_STUB_SLEEP=6 \
    python3 -c 'import os, sys; os.setpgrp(); os.execvp(sys.argv[1], sys.argv[1:])' \
    bash "$T/bin/launch-claude-agent.sh" "$ALIAS" --prompt-file "$T/p.md" --background \
    > "$T/out-surv" 2> "$T/err-surv" < /dev/null &
lpid=$!
i=0
while [ "$i" -lt 15 ] && ! grep -q '^run: ' "$T/out-surv" 2>/dev/null; do sleep 1; i=$((i + 1)); done
sdir="$(sed -n 's/^run: //p' "$T/out-surv" | head -1)"
if [ -n "$sdir" ] && [ -d "$sdir" ]; then check 0 "local caller printed its run dir"; else check 1 "local caller printed its run dir (got: '$sdir')"; fi
kill -9 -- "-$lpid" 2>/dev/null
wait "$lpid" 2>/dev/null
s="$(wait_status "$sdir" "done" 40)"
check_eq "$s" "done" "the local run still reached done after the caller group was kill -9'd"
check_eq "$(cat "$sdir/result.json" 2>/dev/null)" '{"result":"HEADLESS-OK","session_id":"hd-stub-1234"}' \
  "result.json written by the surviving local child"

echo "== T4: --resumable on the local lane — session_id + new-local-window.sh reopen line =="
dir="$T/hd-resum"; mkdir -p "$dir"
rc=$(hd_run resum "$dir" LA_HEADLESS_RESUMABLE=1)
check "$rc" -eq 0 "resumable local run exits 0 (got $rc)"
check_eq "$(cat "$dir/status" 2>/dev/null)" "done" "status is done"
ck_grep_absent "argv OMITS --no-session-persistence when resumable" '--no-session-persistence' "$T/argv-resum.log"
check_eq "$(cat "$dir/session_id" 2>/dev/null)" "hd-stub-1234" "session_id recorded in the run dir"
check_eq "$(tail -1 "$T/out-resum")" "new-local-window.sh $ALIAS -- --resume hd-stub-1234" \
  "LAST stdout line is the local reopen command"

echo "== M2: local — a folder held by a live background run is refused to a second launch =="
ldir2="$T/shared"; mkdir -p "$ldir2"
: > "$T/argv-own.log"; : > "$T/argv-intruder.log"
env HOME="$T/home" TMPDIR="$T" LA_LIVE_CONFIG_DIR="$T/live" CLAUDE_CONFIG_DIR="$T/cfgdir" \
    XDG_STATE_HOME="$T/state" PATH="$T/stubs:$PATH" HD_ARGV_LOG="$T/argv-own.log" HD_STUB_SLEEP=6 \
    LA_HEADLESS_RUNDIR="$ldir2" timeout 60 bash "$T/bin/launch-claude-agent.sh" "$ALIAS" --prompt-file "$T/p.md" --background \
    > "$T/out-own" 2> "$T/err-own" < /dev/null
env HOME="$T/home" TMPDIR="$T" LA_LIVE_CONFIG_DIR="$T/live" CLAUDE_CONFIG_DIR="$T/cfgdir" \
    XDG_STATE_HOME="$T/state" PATH="$T/stubs:$PATH" HD_ARGV_LOG="$T/argv-intruder.log" \
    LA_HEADLESS_RUNDIR="$ldir2" timeout 60 bash "$T/bin/launch-claude-agent.sh" "$ALIAS" --prompt-file "$T/p.md" \
    > "$T/out-intruder" 2> "$T/err-intruder" < /dev/null; rc=$?
check "$rc" -eq 2 "local: a second launch on a held folder => exit 2 (got $rc)"
ck_grep "local: the refusal says the folder is already in use" 'already in use' "$T/err-intruder"
s="$(wait_status "$ldir2" "done" 40)"
check_eq "$s" "done" "local: the first run still reaches done"
if [ ! -s "$T/argv-intruder.log" ]; then check 0 "local: the intruding launch never ran claude"; else check 1 "local: the intruding launch never ran claude"; fi

echo "== M2: local — a detached child that cannot start marks its run failed =="
# Last case on purpose: the scratch launcher copy is made non-executable, so the parent
# (run via bash) detaches but the child's execv of the same path fails with EACCES.
chmod 644 "$T/bin/launch-claude-agent.sh"
xout=$(env HOME="$T/home" TMPDIR="$T" LA_LIVE_CONFIG_DIR="$T/live" CLAUDE_CONFIG_DIR="$T/cfgdir" \
    XDG_STATE_HOME="$T/state" PATH="$T/stubs:$PATH" HD_ARGV_LOG="$T/argv-noexec.log" \
    timeout 60 bash "$T/bin/launch-claude-agent.sh" "$ALIAS" --prompt-file "$T/p.md" --background 2> "$T/err-noexec" < /dev/null)
xdir=$(printf '%s\n' "$xout" | sed -n 's/^run: //p' | head -1)
s="$(wait_status "$xdir" "failed" 15)"
check_eq "$s" "failed" "local: a child that cannot exec flips the run to failed"
ck_grep "local: the run log says the detached child could not start" 'could not start' "$xdir/log"

echo
echo "$passed passed, $failed failed"
[ "$failed" -eq 0 ]
