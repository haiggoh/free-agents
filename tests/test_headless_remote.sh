#!/usr/bin/env bash
# 0.68.0 Task 1: remote-lane headless run-dir protocol (the LA_HEADLESS_RUNDIR env contract).
#
# LA_HEADLESS_RUNDIR=<existing dir> makes remote-session.sh run headless: claude gets
# `-p --output-format json`, its stdout lands in <dir>/result.json, stderr in <dir>/log,
# <dir>/status flips running -> done|failed, and the FIRST stdout line is `run: <dir>`.
# The launch runs the REAL choreography with a PATH-stubbed claude (records argv, prints a
# result JSON, configurable exit code) and the documented LA_LITELLM_CMD proxy stub.
#
# Usage: bash tests/test_headless_remote.sh
set -u
HERE="$(cd "$(dirname "$0")" && pwd)"
ROOT="$(cd "$HERE/.." && pwd)"
RS="$ROOT/bin/remote-session.sh"
. "$HERE/lib/pick_band.sh"   # FU-B2: per-run fixture band, never the live 4141-4210
ALIAS="nvidia-glm53"   # resolves with a catalog read only, no generation
passed=0; failed=0
# Two call shapes:  check <rc> -eq <want> "<label>"     (a comparison)
#                   check <0|1>      "<label>"          (an already-computed verdict)
check() {
  local ok=1 label
  if [ "$#" -eq 2 ]; then
    label="$2"; [ "$1" = "0" ] && ok=0
  else
    label="$4"
    if [ "$2" = "-eq" ]; then [ "$1" -eq "$3" ] && ok=0
    elif [ "$2" = "-ne" ]; then [ "$1" -ne "$3" ] && ok=0
    fi
  fi
  if [ "$ok" -eq 0 ]; then passed=$((passed + 1)); echo "  PASS: $label";
  else failed=$((failed + 1)); echo "  FAIL: $label"; fi
}
check_eq() { # check_eq <got> <want> <label>
  if [ "$1" = "$2" ]; then check 0 "$3"; else check 1 "$3 (got: $1, want: $2)"; fi
}
ck_grep() { # ck_grep <label> <pattern> <file> — pattern (regex) must be present
  if grep -q -- "$2" "$3" 2>/dev/null; then check 0 "$1"; else check 1 "$1 (pattern '$2' not in $3)"; fi
}
ck_grep_re() { # ck_grep_re <label> <egrep-pattern> <file>
  if grep -qE -- "$2" "$3" 2>/dev/null; then check 0 "$1"; else check 1 "$1 (pattern '$2' not in $3)"; fi
}
ck_grep_absent() { # ck_grep_absent <label> <fixed-string> <file> — must NOT be present
  if grep -qF -- "$2" "$3" 2>/dev/null; then check 1 "$1 ('$2' unexpectedly in $3)"; else check 0 "$1"; fi
}
ck_file_nonempty() { # ck_file_nonempty <label> <file>
  if [ -s "$2" ]; then check 0 "$1"; else check 1 "$1 ($2 empty/missing)"; fi
}
ck_file_empty() { # ck_file_empty <label> <file>
  if [ ! -s "$2" ]; then check 0 "$1"; else check 1 "$1 ($2 non-empty)"; fi
}

T="$(mktemp -d "${TMPDIR:-/tmp}/hd-remote-XXXXXX")"
# Safety net: a stub proxy that outlives this run holds a port in the launcher's range
# forever (2026-10-27: leaked stubs filled 4141-4151). Kill only $T-anchored pids.
_hd_cleanup() {
  local pid
  pick_band_release "${BAND_PID:-}"
  for pid in $(pgrep -f "$T/stubs" 2>/dev/null); do kill "$pid" 2>/dev/null; done
  rm -rf "$T"
}
trap _hd_cleanup EXIT

# FU-B2: hold a private 10-port block outside the live bands so concurrent copies of
# this suite scan disjoint bands; released inside hd_run right before each launch.
_band="$(pick_band_hold 10 "$T/band")" || { echo "pick_band_hold failed" >&2; exit 1; }
read -r BAND_PID BAND_LO BAND_HI <<<"$_band"
export BAND_LO BAND_HI   # meta_ok asserts the recorded port against this band

mkdir -p "$T/stubs" "$T/keys" "$T/keys-empty"
printf 'sk-test-fixture-not-a-real-key\n' > "$T/keys/nvidia"
chmod 600 "$T/keys/nvidia"
printf 'HDPROMPTMARKER do the headless thing\n' > "$T/p.md"

# Stub claude: records argv to $HD_ARGV_LOG, answers the version/help probes, prints a
# result JSON (session_id hd-stub-1234), sleeps HD_STUB_SLEEP, exits HD_STUB_EXIT.
cat > "$T/stubs/claude" <<'STUB'
#!/bin/sh
case "${1:-}" in
  --version|-v) echo "2.1.304 (Claude Code)"; exit 0 ;;
  --help) echo "claude [options]"; exit 0 ;;
esac
printf '%s\n' "$*" >> "$HD_ARGV_LOG"
if [ "${HD_STUB_NOJSON:-0}" = "1" ]; then echo 'this is not json'; exit "${HD_STUB_EXIT:-0}"; fi
if [ "${HD_STUB_SLEEP:-0}" -gt 0 ]; then sleep "$HD_STUB_SLEEP"; fi
echo 'HDSTDERRMARKER from claude' >&2
if [ -n "${HD_STUB_JSON:-}" ]; then echo "$HD_STUB_JSON"; exit "${HD_STUB_EXIT:-0}"; fi
echo '{"result":"HEADLESS-OK","session_id":"hd-stub-1234"}'
exit "${HD_STUB_EXIT:-0}"
STUB
chmod 755 "$T/stubs/claude"

# Stub proxy named `litellm` on purpose: the launcher tears down only a process it can
# identify as ITS proxy (_is_our_proxy: "litellm" + proxy-<port>.yaml in argv).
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

# hd_run <name> <rundir> [KEY=VAL ...] — one sandboxed headless foreground launch.
# HD_TIMEOUT (suite-global) overrides the per-launch timeout. Echoes the launch rc.
hd_run() {
  local name="$1" dir="$2"; shift 2
  : > "$T/argv-$name.log"
  pick_band_release "$BAND_PID"   # free the held band so the launcher can bind it
  env PATH="$T/stubs:$PATH" LA_LITELLM_CMD="$T/stubs/litellm" TMPDIR="$T" \
      LA_REMOTE_PROXY_PORT_MIN="$BAND_LO" LA_REMOTE_PROXY_PORT_MAX="$BAND_HI" \
      HD_ARGV_LOG="$T/argv-$name.log" LA_HEADLESS_RUNDIR="$dir" "$@" \
      timeout "${HD_TIMEOUT:-120}" bash "$RS" "$ALIAS" --prompt-file "$T/p.md" \
      > "$T/out-$name" 2> "$T/err-$name"
  echo $?
}

# meta_ok <meta.json> <want_exit_code> — asserts the meta.json contract, prints META_OK
meta_ok() {
  python3 - "$1" "$2" <<'PY'
import json, os, sys
m = json.load(open(sys.argv[1]))
want = int(sys.argv[2])
assert m["lane"] == "remote", m
assert isinstance(m["port"], int) and int(os.environ["BAND_LO"]) <= m["port"] <= int(os.environ["BAND_HI"]), m
assert m["exit_code"] == want, m
assert m.get("launcher_pid"), m
assert str(m.get("prompt_source", "")).endswith("p.md"), m
print("META_OK")
PY
}

# ---------------------------------------------------------------------------
echo "== T1: foreground headless run reaches done, result.json is claude's stdout =="
dir="$T/hd-run1"; mkdir -p "$dir"
rc=$(hd_run run1 "$dir" LA_API_KEYS_DIR="$T/keys")
check "$rc" -eq 0 "foreground headless launch exits 0 (got $rc)"
check_eq "$(head -1 "$T/out-run1")" "run: $dir" "first stdout line is 'run: <dir>'"
check_eq "$(cat "$dir/status" 2>/dev/null)" "done" "status is done"
ck_file_nonempty "the stub claude ran (argv log non-empty)" "$T/argv-run1.log"
check_eq "$(cat "$dir/result.json" 2>/dev/null)" \
  '{"result":"HEADLESS-OK","session_id":"hd-stub-1234"}' \
  "result.json byte-equals the stub's JSON stdout"
ck_grep "argv carries --output-format json" '--output-format json' "$T/argv-run1.log"
ck_grep_re "argv carries -p" '(^| )-p( |$)' "$T/argv-run1.log"
ck_grep "argv carries --no-session-persistence (quiet by default)" \
  '--no-session-persistence' "$T/argv-run1.log"
ck_grep "the prompt CONTENT reaches claude" 'HDPROMPTMARKER' "$T/argv-run1.log"
ck_grep_absent "the --prompt-file flag never reaches claude" '--prompt-file' "$T/argv-run1.log"
ck_grep_absent "the prompt file PATH never reaches claude" "$T/p.md" "$T/argv-run1.log"
if meta_ok "$dir/meta.json" 0 > "$T/meta-run1.log" 2>&1; then
  check 0 "meta.json: lane=remote, port in fixture band $BAND_LO-$BAND_HI, exit_code=0, launcher_pid, prompt_source"
else
  check 1 "meta.json: lane=remote, port in fixture band $BAND_LO-$BAND_HI, exit_code=0, launcher_pid, prompt_source"
  tail -5 "$T/meta-run1.log"
fi
if pgrep -f "$T/stubs/litellm" > /dev/null 2>&1; then
  check 1 "the stub proxy was torn down (still running)"
else
  check 0 "the stub proxy was torn down"
fi
ck_grep "claude's own stderr lands in the run log" 'HDSTDERRMARKER' "$dir/log"

# ---------------------------------------------------------------------------
echo "== T1: stub exit 3 => status=failed, exit_code recorded, rc propagated =="
dir="$T/hd-run2"; mkdir -p "$dir"
rc=$(hd_run run2 "$dir" LA_API_KEYS_DIR="$T/keys" HD_STUB_EXIT=3)
check "$rc" -eq 3 "launcher rc == claude's rc (got $rc)"
check_eq "$(cat "$dir/status" 2>/dev/null)" "failed" "status is failed"
ck_file_nonempty "the stub claude ran" "$T/argv-run2.log"
if meta_ok "$dir/meta.json" 3 > "$T/meta-run2.log" 2>&1; then
  check 0 "meta.json exit_code=3"
else
  check 1 "meta.json exit_code=3"
  tail -5 "$T/meta-run2.log"
fi

# ---------------------------------------------------------------------------
echo "== T1: a set-but-missing LA_HEADLESS_RUNDIR is a loud exit 2 =="
out=$(env PATH="$T/stubs:$PATH" LA_API_KEYS_DIR="$T/keys" TMPDIR="$T" \
      LA_HEADLESS_RUNDIR="$T/nope" timeout 30 bash "$RS" "$ALIAS" --prompt-file "$T/p.md" 2>&1)
rc=$?
check "$rc" -eq 2 "missing run dir => exit 2 (got $rc)"
case "$out" in *"$T/nope"*) check 0 "the refusal names the missing dir";;
                 *) check 1 "the refusal names the missing dir (got: $out)";; esac

# ---------------------------------------------------------------------------
echo "== T1: launcher dies before claude starts (no credential) => failed + refusal in log =="
dir="$T/hd-run3"; mkdir -p "$dir"
rc=$(hd_run run3 "$dir" LA_API_KEYS_DIR="$T/keys-empty")
check "$rc" -ne 0 "no credential => non-zero rc (got $rc)"
check_eq "$(cat "$dir/status" 2>/dev/null)" "failed" "status is failed"
ck_grep "the refusal is in the run log" "no credential" "$dir/log"
ck_file_empty "claude never ran (argv log empty)" "$T/argv-run3.log"
# Do-not 5: no session ran => no result.json may exist (nothing may look like a success)
if [ ! -e "$dir/result.json" ]; then check 0 "no result.json when claude never ran"; else check 1 "no result.json when claude never ran (found one)"; fi

# ---------------------------------------------------------------------------
echo "== T1: provider stream-closed result => failed, rc 1; --result-file gets the marked envelope =="
# The obs 0226 shape: claude exits 0 and the envelope says success, but the RESULT text
# carries the [free-agents] marker. la-result-envelope.py (reused, no second result path)
# must turn the run into failed, keep result.json raw, and feed --result-file.
dir="$T/hd-closed"; mkdir -p "$dir"
closed='{"result":"partial [free-agents] The provider closed this response mid-stream","is_error":false,"subtype":"success"}'
: > "$T/argv-closed.log"
pick_band_release "$BAND_PID"
env PATH="$T/stubs:$PATH" LA_LITELLM_CMD="$T/stubs/litellm" TMPDIR="$T" LA_API_KEYS_DIR="$T/keys" \
    LA_REMOTE_PROXY_PORT_MIN="$BAND_LO" LA_REMOTE_PROXY_PORT_MAX="$BAND_HI" \
    HD_ARGV_LOG="$T/argv-closed.log" LA_HEADLESS_RUNDIR="$dir" HD_STUB_JSON="$closed" \
    timeout 120 bash "$RS" "$ALIAS" --prompt-file "$T/p.md" --result-file "$T/closed-env.json" \
    > "$T/out-closed" 2> "$T/err-closed"
rc=$?
check "$rc" -eq 1 "stream-closed result => launcher rc 1 (got $rc)"
check_eq "$(cat "$dir/status" 2>/dev/null)" "failed" "stream-closed result => status failed"
check_eq "$(cat "$dir/result.json" 2>/dev/null)" "$closed" "result.json stays claude's raw stdout"
if python3 -c 'import json,sys; e=json.load(open(sys.argv[1])); sys.exit(0 if e.get("is_error") is True and e.get("subtype")=="provider_stream_closed" else 1)' "$T/closed-env.json" 2>/dev/null; then
  check 0 "--result-file holds the envelope marked provider_stream_closed"
else
  check 1 "--result-file holds the envelope marked provider_stream_closed"
fi
# run1 had no --result-file, so its envelope copy was scratch: it must not be left behind
if [ ! -e "$T/hd-run1/.envelope.json" ]; then check 0 "no scratch envelope left in a run dir"; else check 1 "no scratch envelope left in a run dir"; fi

# ---------------------------------------------------------------------------
echo "== T1: SIGTERM mid-run, after claude started => status flips to failed =="
# The launcher runs in its OWN process group (python setpgrp, as a dying Bash-tool job
# would see it) and gets a group-wide TERM — the stub dies too, so the launcher's wait
# returns and its TERM trap fires promptly. Startup to claude can take seconds under
# load, so the suite waits (bounded) for the argv log before sending the TERM: the
# interrupt must land in the post-proxy window the main trap covers.
dir="$T/hd-run4"; mkdir -p "$dir"
: > "$T/argv-run4.log"
pick_band_release "$BAND_PID"
env PATH="$T/stubs:$PATH" LA_LITELLM_CMD="$T/stubs/litellm" LA_API_KEYS_DIR="$T/keys" TMPDIR="$T" \
    LA_REMOTE_PROXY_PORT_MIN="$BAND_LO" LA_REMOTE_PROXY_PORT_MAX="$BAND_HI" \
    HD_ARGV_LOG="$T/argv-run4.log" LA_HEADLESS_RUNDIR="$dir" HD_STUB_SLEEP=30 \
    python3 -c 'import os, sys; os.setpgrp(); os.execvp(sys.argv[1], sys.argv[1:])' \
    bash "$RS" "$ALIAS" --prompt-file "$T/p.md" > "$T/out-run4" 2> "$T/err-run4" &
lpid=$!
i=0
while [ "$i" -lt 40 ] && [ ! -s "$T/argv-run4.log" ]; do sleep 1; i=$((i + 1)); done
ck_file_nonempty "the stub claude had started before the TERM" "$T/argv-run4.log"
kill -TERM -- "-$lpid" 2>/dev/null || kill -TERM "$lpid" 2>/dev/null
i=0
while [ "$i" -lt 15 ] && kill -0 "$lpid" 2>/dev/null; do sleep 1; i=$((i + 1)); done
if kill -0 "$lpid" 2>/dev/null; then
  kill -9 -- "-$lpid" 2>/dev/null
  wait "$lpid" 2>/dev/null
else
  wait "$lpid" 2>/dev/null
fi
# The contract here is the status flip, not the rc: when the group TERM is serviced after
# _hd_finish returned 0, the TERM trap's _teardown exits 0 — only status=failed matters.
s=""; i=0
while [ "$i" -lt 15 ]; do
  s="$(cat "$dir/status" 2>/dev/null)"
  [ "$s" = "failed" ] && break
  sleep 1; i=$((i + 1))
done
check_eq "$s" "failed" "status flipped to failed after the group kill (bounded wait)"

# ---------------------------------------------------------------------------
echo "== T2: quiet by default — no session_id file, no resume line (run1 artifacts) =="
if [ ! -e "$T/hd-run1/session_id" ]; then check 0 "no session_id file on the default run"; else check 1 "no session_id file on the default run"; fi
ck_grep_absent "no resume line on the default path" '--resume' "$T/out-run1"

echo "== T2: --resumable opts one run in — session_id hand-back + reopen line =="
dir="$T/hd-resum"; mkdir -p "$dir"
rc=$(hd_run resum "$dir" LA_API_KEYS_DIR="$T/keys" LA_HEADLESS_RESUMABLE=1)
check "$rc" -eq 0 "resumable run exits 0 (got $rc)"
check_eq "$(cat "$dir/status" 2>/dev/null)" "done" "status is done"
ck_grep_absent "argv OMITS --no-session-persistence when resumable" '--no-session-persistence' "$T/argv-resum.log"
check_eq "$(cat "$dir/session_id" 2>/dev/null)" "hd-stub-1234" "session_id recorded in the run dir"
check_eq "$(tail -1 "$T/out-resum")" "launch-remote-window.sh $ALIAS -- --resume hd-stub-1234" \
  "LAST stdout line is the reopen command"

echo "== T2: resumable but result.json is not JSON — fail-open, no session_id, no crash =="
dir="$T/hd-nojson"; mkdir -p "$dir"
rc=$(hd_run nojson "$dir" LA_API_KEYS_DIR="$T/keys" LA_HEADLESS_RESUMABLE=1 HD_STUB_NOJSON=1)
check "$rc" -eq 0 "non-JSON result still exits 0 (got $rc)"
check_eq "$(cat "$dir/status" 2>/dev/null)" "done" "status is done"
if [ ! -e "$dir/session_id" ]; then check 0 "no session_id file (fail-open)"; else check 1 "no session_id file (fail-open)"; fi
ck_grep_absent "no resume line when there is no id" '--resume' "$T/out-nojson"
ck_grep_absent "no traceback in the run log" 'Traceback' "$dir/log"

echo
echo "$passed passed, $failed failed"
[ "$failed" -eq 0 ]
