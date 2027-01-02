#!/usr/bin/env bash
# 0.68.0 Task 3: --background on remote-session.sh — headless + detached.
#
# `--background` makes the launcher fork+setsid+execv a detached copy of itself (the
# child owns the proxy and teardown), print `run: <dir>` and return AT ONCE. A killed
# parent process GROUP (what a dying Bash-tool job does) must not reach the child.
# Same PATH-stubbed claude / LA_LITELLM_CMD proxy fixtures as test_headless_remote.sh.
# Kept in its own suite: the plan caps suites at 60 s and each stubbed launch costs
# several seconds of proxy startup under load.
#
# Usage: bash tests/test_headless_background.sh
set -u
HERE="$(cd "$(dirname "$0")" && pwd)"
ROOT="$(cd "$HERE/.." && pwd)"
RS="$ROOT/bin/remote-session.sh"
. "$HERE/lib/pick_band.sh"   # FU-B2: per-run fixture band, never the live 4141-4210
ALIAS="nvidia-glm53"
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
    elif [ "$2" = "-gt" ]; then [ "$1" -gt "$3" ] && ok=0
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
ck_file_nonempty() {
  if [ -s "$2" ]; then check 0 "$1"; else check 1 "$1 ($2 empty/missing)"; fi
}

T="$(mktemp -d "${TMPDIR:-/tmp}/hd-bg-XXXXXX")"
_hd_cleanup() {
  local pid
  pick_band_release "${BAND_PID:-}"
  # $T-anchored stubs AND launcher children (their argv carries the $T prompt path)
  for pid in $(pgrep -f "$T/stubs" 2>/dev/null) $(pgrep -f "$T/p.md" 2>/dev/null); do
    kill "$pid" 2>/dev/null
  done
  rm -rf "$T"
}
trap _hd_cleanup EXIT

# FU-B2: hold a private 10-port block outside the live bands so concurrent copies of
# this suite scan disjoint bands; released inside hd_bg right before each launch.
_band="$(pick_band_hold 10 "$T/band")" || { echo "pick_band_hold failed" >&2; exit 1; }
read -r BAND_PID BAND_LO BAND_HI <<<"$_band"

mkdir -p "$T/stubs" "$T/keys"
printf 'sk-test-fixture-not-a-real-key\n' > "$T/keys/nvidia"
chmod 600 "$T/keys/nvidia"
printf 'HDPROMPTMARKER background thing\n' > "$T/p.md"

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

# hd_bg <name> [KEY=VAL ...] — one sandboxed --background launch (no LA_HEADLESS_RUNDIR:
# the launcher creates the run dir itself). Echoes "<rc> <elapsed_s> <run_dir>".
hd_bg() {
  local name="$1"; shift
  local start out rc dir
  : > "$T/argv-$name.log"
  pick_band_release "$BAND_PID"   # free the held band so the launcher can bind it
  start=$(date +%s)
  out=$(env PATH="$T/stubs:$PATH" LA_LITELLM_CMD="$T/stubs/litellm" LA_API_KEYS_DIR="$T/keys" TMPDIR="$T" \
        LA_REMOTE_PROXY_PORT_MIN="$BAND_LO" LA_REMOTE_PROXY_PORT_MAX="$BAND_HI" \
        HD_ARGV_LOG="$T/argv-$name.log" "$@" \
        timeout 120 bash "$RS" "$ALIAS" --prompt-file "$T/p.md" --background 2> "$T/err-$name")
  rc=$?
  printf '%s\n' "$out" > "$T/out-$name"
  dir=$(printf '%s\n' "$out" | sed -n 's/^run: //p' | head -1)
  printf '%s %s %s' "$rc" "$(( $(date +%s) - start ))" "$dir"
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

# ---------------------------------------------------------------------------
echo "== T3: --background returns fast while the stub sleeps 30 s, then reaches done =="
# Bound is < 10 s, not < 5: under gate load the parent's pre-fork prologue (roster source,
# version probe) can take ~6 s. The discriminant stays sharp — a NON-detached run blocks
# for the whole stub sleep (>= 30 s) plus startup, far above the bound.
read -r rc elapsed dir <<<"$(hd_bg fast HD_STUB_SLEEP=30)"
check "$rc" -eq 0 "--background parent exits 0 (got $rc)"
check "$elapsed" -lt 10 "parent returned in < 10 s while the stub slept (got ${elapsed}s)"
if [ -n "$dir" ] && [ -d "$dir" ]; then check 0 "first stdout line names a real run dir ($dir)"; else check 1 "first stdout line names a real run dir (got: '$dir')"; fi
check_eq "$(head -1 "$T/out-fast")" "run: $dir" "the run: line is the FIRST stdout line"
check_eq "$(cat "$dir/status" 2>/dev/null)" "running" "status is running right after the parent returned"
s="$(wait_status "$dir" "done" 60)"
check_eq "$s" "done" "detached child reached done (bounded wait)"
check_eq "$(cat "$dir/result.json" 2>/dev/null)" '{"result":"HEADLESS-OK","session_id":"hd-stub-1234"}' \
  "result.json is the stub's JSON stdout"
# checked AFTER done: the child needs the full proxy startup before the stub runs
ck_file_nonempty "the stub claude ran in the child (argv log non-empty)" "$T/argv-fast.log"

# ---------------------------------------------------------------------------
echo "== T3: the detached run survives a kill -9 of the caller's whole process group =="
: > "$T/argv-surv.log"   # (no pre-made dir: $dir must keep T3's run dir for dirs_distinct)
# The caller leads its OWN process group (python setpgrp), like a Bash-tool job would.
env PATH="$T/stubs:$PATH" LA_LITELLM_CMD="$T/stubs/litellm" LA_API_KEYS_DIR="$T/keys" TMPDIR="$T" \
    LA_REMOTE_PROXY_PORT_MIN="$BAND_LO" LA_REMOTE_PROXY_PORT_MAX="$BAND_HI" \
    HD_ARGV_LOG="$T/argv-surv.log" HD_STUB_SLEEP=6 \
    python3 -c 'import os, sys; os.setpgrp(); os.execvp(sys.argv[1], sys.argv[1:])' \
    bash "$RS" "$ALIAS" --prompt-file "$T/p.md" --background > "$T/out-surv" 2> "$T/err-surv" &
lpid=$!
i=0
while [ "$i" -lt 15 ] && ! grep -q '^run: ' "$T/out-surv" 2>/dev/null; do sleep 1; i=$((i + 1)); done
sdir="$(sed -n 's/^run: //p' "$T/out-surv" | head -1)"
if [ -n "$sdir" ] && [ -d "$sdir" ]; then check 0 "caller printed its run dir ($sdir)"; else check 1 "caller printed its run dir (got: '$sdir')"; fi
# kill -9 the WHOLE caller group immediately — a plain & child would die with it only
# if it shared the group; the setsid child must not even notice.
kill -9 -- "-$lpid" 2>/dev/null
wait "$lpid" 2>/dev/null
s="$(wait_status "$sdir" "done" 40)"
check_eq "$s" "done" "the run still reached done after the caller group was kill -9'd"
check_eq "$(cat "$sdir/result.json" 2>/dev/null)" '{"result":"HEADLESS-OK","session_id":"hd-stub-1234"}' \
  "result.json written by the surviving child"
ck_file_nonempty "the stub claude ran" "$T/argv-surv.log"
# dirs_distinct, without two extra launches: the two background runs above must have
# gotten two distinct run dirs
if [ -n "$dir" ] && [ -n "$sdir" ] && [ "$dir" != "$sdir" ]; then
  check 0 "the two background runs got distinct run dirs"
else
  check 1 "the two background runs got distinct run dirs (got: '$dir' vs '$sdir')"
fi

# ---------------------------------------------------------------------------
echo "== T4: the re-exec keeps multi-word arguments whole (inline prompt, passthrough) =="
# The child is re-exec'd from the saved argv; a word-split there would break --prompt.
: > "$T/argv-words.log"
pick_band_release "$BAND_PID"
wout=$(env PATH="$T/stubs:$PATH" LA_LITELLM_CMD="$T/stubs/litellm" LA_API_KEYS_DIR="$T/keys" TMPDIR="$T" \
      LA_REMOTE_PROXY_PORT_MIN="$BAND_LO" LA_REMOTE_PROXY_PORT_MAX="$BAND_HI" HD_ARGV_LOG="$T/argv-words.log" \
      timeout 120 bash "$RS" "$ALIAS" --prompt "HDWORDS three  spaced words" --background \
      -- --hd-flag "arg with space" 2> "$T/err-words")
wdir=$(printf '%s\n' "$wout" | sed -n 's/^run: //p' | head -1)
s="$(wait_status "$wdir" "done" 60)"
check_eq "$s" "done" "a background run with multi-word args reached done"
ck_grep "the inline prompt reached claude as ONE argument (double space kept)" 'HDWORDS three  spaced words' "$T/argv-words.log"
ck_grep "a multi-word passthrough value reached claude intact" '--hd-flag arg with space' "$T/argv-words.log"

echo "== M2: a folder held by a live background run is refused to a second launch =="
# The claim must exist from the moment the parent accepts the folder (before any proxy or
# meta.json), so a second launch pointed at the same folder in that window is refused and
# the first run's result survives.
sdir2="$T/shared"; mkdir -p "$sdir2"
: > "$T/argv-own.log"; : > "$T/argv-intruder.log"
pick_band_release "$BAND_PID"
env PATH="$T/stubs:$PATH" LA_LITELLM_CMD="$T/stubs/litellm" LA_API_KEYS_DIR="$T/keys" TMPDIR="$T" \
    LA_REMOTE_PROXY_PORT_MIN="$BAND_LO" LA_REMOTE_PROXY_PORT_MAX="$BAND_HI" HD_ARGV_LOG="$T/argv-own.log" \
    HD_STUB_SLEEP=8 LA_HEADLESS_RUNDIR="$sdir2" \
    timeout 120 bash "$RS" "$ALIAS" --prompt-file "$T/p.md" --background > "$T/out-own" 2> "$T/err-own" < /dev/null
env PATH="$T/stubs:$PATH" LA_LITELLM_CMD="$T/stubs/litellm" LA_API_KEYS_DIR="$T/keys" TMPDIR="$T" \
    LA_REMOTE_PROXY_PORT_MIN="$BAND_LO" LA_REMOTE_PROXY_PORT_MAX="$BAND_HI" HD_ARGV_LOG="$T/argv-intruder.log" \
    LA_HEADLESS_RUNDIR="$sdir2" \
    timeout 120 bash "$RS" "$ALIAS" --prompt-file "$T/p.md" > "$T/out-intruder" 2> "$T/err-intruder" < /dev/null
rc=$?
check "$rc" -eq 2 "a second launch on a folder a live run holds => exit 2 (got $rc)"
ck_grep "the refusal says the folder is already in use" 'already in use' "$T/err-intruder"
s="$(wait_status "$sdir2" "done" 60)"
check_eq "$s" "done" "the first run still reaches done"
check_eq "$(cat "$sdir2/result.json" 2>/dev/null)" '{"result":"HEADLESS-OK","session_id":"hd-stub-1234"}' \
  "the first run's result is its own"
if [ ! -s "$T/argv-intruder.log" ]; then check 0 "the intruding launch never ran claude"; else check 1 "the intruding launch never ran claude"; fi

echo "== M2: a detached child that cannot start marks its run failed (never 'running' forever) =="
# A non-executable launcher copy: the parent runs it via bash and prints run:, but the
# child's execv of the same path fails (EACCES) after the parent has already returned 0.
RC="$T/rclone"; mkdir -p "$RC"
cp -RL "$ROOT/bin" "$ROOT/config" "$RC/" 2>/dev/null
chmod 644 "$RC/bin/remote-session.sh"
pick_band_release "$BAND_PID"
xout=$(env PATH="$T/stubs:$PATH" LA_LITELLM_CMD="$T/stubs/litellm" LA_API_KEYS_DIR="$T/keys" TMPDIR="$T" \
      LA_REMOTE_PROXY_PORT_MIN="$BAND_LO" LA_REMOTE_PROXY_PORT_MAX="$BAND_HI" HD_ARGV_LOG="$T/argv-noexec.log" \
      timeout 60 bash "$RC/bin/remote-session.sh" "$ALIAS" --prompt-file "$T/p.md" --background 2> "$T/err-noexec" < /dev/null)
xdir=$(printf '%s\n' "$xout" | sed -n 's/^run: //p' | head -1)
if [ -n "$xdir" ] && [ -d "$xdir" ]; then check 0 "the parent printed its run dir"; else check 1 "the parent printed its run dir (got: '$xdir')"; fi
s="$(wait_status "$xdir" "failed" 15)"
check_eq "$s" "failed" "a child that cannot exec flips the run to failed"
ck_grep "the run log says the detached child could not start" 'could not start' "$xdir/log"

echo "== T4: an unrelated proxy survives the run's teardown; no stub outlives the runs =="
# Do-not 4: teardown is by the run's OWN recorded pid/port. A second stub proxy on another
# band port, with a config outside the run's rundir, must still be alive afterwards.
pick_band_release "$BAND_PID"
mkdir -p "$T/other"
"$T/stubs/litellm" --port "$BAND_HI" --config "$T/other/proxy-$BAND_HI.yaml" > /dev/null 2>&1 &
upid=$!
read -r rc elapsed udir <<<"$(hd_bg unrel)"
s="$(wait_status "$udir" "done" 60)"
check_eq "$s" "done" "a background run next to an unrelated proxy reached done"
i=0
while [ "$i" -lt 15 ] && [ -n "$(pgrep -f "$T/local-agents-remote/proxy-" 2>/dev/null)" ]; do sleep 1; i=$((i + 1)); done
if kill -0 "$upid" 2>/dev/null; then check 0 "the unrelated stub proxy survived the run's teardown"
else check 1 "the unrelated stub proxy survived the run's teardown (pid $upid gone)"; fi
kill "$upid" 2>/dev/null; wait "$upid" 2>/dev/null
# Every run above reached done, so its child owns nothing any more: no $T/stubs process
# may remain (bounded wait for the last teardown).
i=0
while [ "$i" -lt 15 ] && [ -n "$(pgrep -f "$T/stubs" 2>/dev/null)" ]; do sleep 1; i=$((i + 1)); done
if [ -z "$(pgrep -f "$T/stubs" 2>/dev/null)" ]; then check 0 "no \$T/stubs process outlives the runs"
else check 1 "no \$T/stubs process outlives the runs"; fi

echo
echo "$passed passed, $failed failed"
[ "$failed" -eq 0 ]
