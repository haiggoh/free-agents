#!/usr/bin/env bash
# tests/test_csl_menu.sh — deterministic coverage for csl, the session launcher front-end.
#
# Uses a sandboxed HOME, a sandboxed copy of the runtime (tests/lib/sandbox.sh), fake model
# files, and stub launchers. It never reads private configuration, starts a server, opens a
# watcher, or touches a live model.
#
# What csl IS since 0.22 (the Textual picker replaced the numbered home/local menus):
#   * `csl` / `csl local` / `csl lowkey` / `csl download-models` exec bin/session-picker, whose
#     keys and screens are covered by tests/test_session_picker_*.py — NOT here.
#   * `csl --inventory` is the picker's model list; `csl --picker-launch <alias> <effort>` is how
#     the picker starts a local session (csl applies the profile, watcher and toggles there).
#   * `csl --dry-run` prints the resolved roster and toggle defaults without launching.
#   * `csl remote` still opens remote-session.sh's numbered menu as a csl-owned child; that
#     menu is the one interactive text UI left, so its navigation and filter are tested here.
#
# Every expectation is derived from the fixture variables below; rename a fixture model and the
# assertions follow.
set -uo pipefail

HERE="$(cd -P "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO="$(cd -P "$HERE/.." && pwd)"

case "${1:-}" in
  -h|--help) sed -n '2,/^set -uo/{/^set -uo/d;s/^# \{0,1\}//;p;}' "$0"; exit 0 ;;
  "") ;;
  *) echo "usage: tests/test_csl_menu.sh [--help]" >&2; exit 2 ;;
esac

PASS=0
FAIL=0

check() {
  if [ "$1" -eq 0 ]; then
    PASS=$((PASS + 1))
    printf '  PASS: %s\n' "$2"
  else
    FAIL=$((FAIL + 1))
    printf '  FAIL: %s\n' "$2"
  fi
}

assert_grep()    { printf '%s' "$2" | grep -qF -- "$1"; check $? "$3"; }
assert_no_grep() { if printf '%s' "$2" | grep -qF -- "$1"; then check 1 "$3"; else check 0 "$3"; fi; }
# Regex match for cosmetic text (labels, emoji) that may be reworded without changing behaviour.
assert_grep_flexible() { printf '%s' "$2" | grep -qE -- "$1"; check $? "$3"; }
assert_eq() {
  if [ "$1" = "$2" ]; then check 0 "$3"
  else printf '     expected: %s\n     actual:   %s\n' "$1" "$2"; check 1 "$3"; fi
}

SB="$(mktemp -d "${TMPDIR:-/tmp}/la-csl-menu-test.XXXXXX")"
SB="$(cd -P "$SB" && pwd -P)"
trap 'rm -rf "$SB"' EXIT INT TERM HUP

# --- fixture roster ------------------------------------------------------------------------
# name|dir|serve|thinking|effort|role   (role "" = untagged). ON-disk rows get a weight file.
SESSION_RAPID=alpha;    SESSION_RAPID_DIR=ModelAlpha;   SESSION_RAPID_EFFORT=high;   SESSION_RAPID_ROLE=operator
SESSION_VLLM=beta;      SESSION_VLLM_DIR=ModelBeta;     SESSION_VLLM_EFFORT=medium;  SESSION_VLLM_ROLE=reasoner
ABSENT=absent;          ABSENT_DIR=ModelAbsent
DISPATCH_ONLY=dispatch-only; DISPATCH_ONLY_DIR=DispatchOnly
ON_DISK_SESSION_MODELS=("$SESSION_RAPID" "$SESSION_VLLM")

# Remote roster: alias|provider|model|display|tier|note. HIDDEN_* is classified local-capable by
# the policy below; it sits BETWEEN the two visible rows so an index that tracks the unfiltered
# roster instead of the filtered one picks the wrong model.
REMOTE_ONE=remoteone;     REMOTE_ONE_NAME="Remote One";     REMOTE_ONE_PROVIDER=gemini
REMOTE_HIDDEN=remotehidden; REMOTE_HIDDEN_NAME="Remote Hidden"; REMOTE_HIDDEN_PROVIDER=nvidia
REMOTE_HIDDEN_MODEL=nvidia/local-capable-model
REMOTE_TWO=remotetwo;     REMOTE_TWO_NAME="Remote Two";     REMOTE_TWO_PROVIDER=groq
REMOTE_TWO_MODEL=groq-model
REMOTE_TOTAL=3
REMOTE_HIDDEN_COUNT=1
REMOTE_VISIBLE=$((REMOTE_TOTAL - REMOTE_HIDDEN_COUNT))

. "$REPO/tests/lib/sandbox.sh"
la_test_sandbox "$SB" || { echo "sandbox build failed"; exit 1; }
mkdir -p "$SB/home/.models/$SESSION_RAPID_DIR" "$SB/home/.models/$SESSION_VLLM_DIR" \
         "$SB/home/.models/$ABSENT_DIR" "$SB/home/.models/$DISPATCH_ONLY_DIR" "$SB/install" "$SB/tmp"
for d in "$SESSION_RAPID_DIR" "$SESSION_VLLM_DIR" "$DISPATCH_ONLY_DIR"; do
  head -c 2097152 /dev/zero > "$SB/home/.models/$d/weights.bin"
done

cat > "$SB/config/config.local.sh" <<CSL_TEST_CONFIG
LA_MODELS_DIR="\$HOME/.models"
LA_RAPID_BIN=/nonexistent/rapid-mlx

la_register $SESSION_RAPID $SESSION_RAPID_DIR rapid qwen "" false claude-opus-5 $SESSION_RAPID_EFFORT
la_register $SESSION_VLLM $SESSION_VLLM_DIR vllm qwen qwen3 true claude-opus-5 $SESSION_VLLM_EFFORT
la_register $ABSENT $ABSENT_DIR rapid qwen "" false claude-opus-5 low
la_register $DISPATCH_ONLY $DISPATCH_ONLY_DIR mlx_lm llama "" false claude-haiku-4-5-20251001 low

la_role $SESSION_RAPID_ROLE $SESSION_RAPID $SESSION_RAPID_EFFORT both
la_role $SESSION_VLLM_ROLE $SESSION_VLLM $SESSION_VLLM_EFFORT both
CSL_TEST_CONFIG

cat > "$SB/config/remote-agents.sh" <<ROSTER
LA_REMOTE_AGENTS=(
  "$REMOTE_ONE|$REMOTE_ONE_PROVIDER|gemini-3.8-flash|$REMOTE_ONE_NAME|renewing_free|note"
  "$REMOTE_HIDDEN|$REMOTE_HIDDEN_PROVIDER|$REMOTE_HIDDEN_MODEL|$REMOTE_HIDDEN_NAME|renewing_free|note"
  "$REMOTE_TWO|$REMOTE_TWO_PROVIDER|$REMOTE_TWO_MODEL|$REMOTE_TWO_NAME|renewing_free|note"
)
ROSTER
# One hidden row; everything else is unclassified and therefore visible (fail-open).
cat > "$SB/config/local-capable-remote-models.psv" <<POLICY
$REMOTE_HIDDEN_PROVIDER|$REMOTE_HIDDEN_MODEL|local-capable|SomeLocalModel|rapid|20|has a local MLX artifact
POLICY

# Stubs. The picker and the key checker are replaced; everything else is the real runtime.
cat > "$SB/bin/session-picker" <<'PICKER_STUB'
#!/usr/bin/env bash
printf 'session-picker %s\n' "$*" >> "$CSL_TEST_LOG"
PICKER_STUB
cat > "$SB/bin/la-roles.sh" <<'ROLES_STUB'
#!/usr/bin/env bash
printf 'la-roles %s\n' "$*" >> "$CSL_TEST_LOG"
ROLES_STUB
printf '#!/usr/bin/env bash\nexit 0\n' > "$SB/bin/remote-keys.sh"
cat > "$SB/install/setup-api-keys.py" <<'SETUP_STUB'
import os, sys
open(os.environ["CSL_TEST_LOG"], "a").write("setup-api-keys %s\n" % " ".join(sys.argv[1:]))
SETUP_STUB
# The launcher stub records what the launcher would RECEIVE — the contract, not menu text.
cat > "$SB/bin/stub-launcher" <<'CSL_STUB_LAUNCHER'
#!/usr/bin/env bash
printf '%s|%s|auto=%s|blind=%s|telemetry=%s|stop=%s|mcp=%s\n' \
  "${1:-}" "${2:-}" "${LA_AUTO_MODE:-unset}" "${LA_BLIND_AUTO:-unset}" "${LA_TELEMETRY:-unset}" \
  "${LA_QUEUE_STOP_HOOK:-unset}" "${LA_ENABLE_MCP:-unset}" > "$CSL_TEST_RESULT"
CSL_STUB_LAUNCHER
chmod +x "$SB/bin/session-picker" "$SB/bin/la-roles.sh" "$SB/bin/remote-keys.sh" "$SB/bin/stub-launcher"

# The runtime gate (fa_picker_ok in bin/fa-runtime.sh) needs a picker venv whose python imports
# textual; the sandboxed HOME has none, and a caller's LA_PICKER_VENV must not decide the result,
# so provision a stub venv and export it for every child below (the real picker is stubbed anyway).
# shortcut: the stub exits 0 for any argv, so it pins dispatch, not the gate's probe fidelity; upgrade if a fa-runtime suite should own that.
mkdir -p "$SB/picker-venv/bin"
printf '#!/bin/sh\nexit 0\n' > "$SB/picker-venv/bin/python"
chmod +x "$SB/picker-venv/bin/python"
export LA_PICKER_VENV="$SB/picker-venv"

LOG="$SB/calls.log"
# Scrub every CSL_*/LA_* toggle from the caller so the user's own shell cannot change a default.
CLEAN_ENV=(-u CSL_WATCH -u CSL_AUTO_MODE_STATE -u CSL_TELEMETRY -u CSL_STOP_HOOK -u CSL_LOCAL_CAPABLE
           -u CSL_INTERCEPT_AGENTS -u CSL_ENABLE_MCP -u LA_QUEUE_STOP_HOOK -u INTERCEPT_AGENTS
           -u LA_ENABLE_MCP -u LA_AUTO_MODE -u LA_BLIND_AUTO -u LA_TELEMETRY -u LA_AUTO_COMPACT_WINDOW
           -u LA_USER_STATE_DIR)
csl() {  # csl [VAR=value ...] -- <args...>   (stdin from /dev/null unless piped)
  local -a extra=()
  while [ "$#" -gt 0 ] && [ "$1" != "--" ]; do extra+=("$1"); shift; done
  [ "${1:-}" = "--" ] && shift
  : > "$LOG"
  env "${CLEAN_ENV[@]}" HOME="$SB/home" TMPDIR="$SB/tmp" CSL_NO_WATCH_WINDOW=1 \
    CSL_LAUNCHER="$SB/bin/stub-launcher" CSL_TEST_RESULT="$SB/result" CSL_TEST_LOG="$LOG" \
    ${extra[@]+"${extra[@]}"} bash "$SB/bin/csl" "$@" 2>&1
}
result() { cat "$SB/result" 2>/dev/null; rm -f "$SB/result"; }

echo "== 1. entry points dispatch to the picker / tools, launching nothing =="
csl -- </dev/null >/dev/null
assert_eq "session-picker home" "$(cat "$LOG")" 'bare csl opens the picker at Home'
csl -- local </dev/null >/dev/null
assert_eq "session-picker local" "$(cat "$LOG")" 'csl local opens the Local picker directly'
csl -- lowkey </dev/null >/dev/null
assert_eq "session-picker lowkey" "$(cat "$LOG")" 'csl lowkey with no args opens the Lowkey picker'
csl -- roles --json </dev/null >/dev/null
assert_eq "la-roles --json" "$(cat "$LOG")" 'csl roles passes its arguments to la-roles.sh'
csl -- setup-remote --check </dev/null >/dev/null
assert_eq "setup-api-keys --check" "$(cat "$LOG")" 'csl setup-remote reaches the key wizard'
if [ ! -e "$SB/result" ]; then check 0 'none of the entry points launched a session'; else check 1 'none of the entry points launched a session'; fi

out="$(csl -- --help)"; rc=$?
assert_eq 0 "$rc" '--help exits 0'
assert_grep 'Usage: csl' "$out" '--help prints usage'
if [ ! -s "$LOG" ]; then check 0 '--help does no work (no picker, no tool)'; else check 1 '--help does no work (no picker, no tool)'; fi
out="$(csl -- --no-such-flag)"; rc=$?
assert_eq 2 "$rc" 'an unknown flag exits 2 instead of running anything'
assert_grep 'unrecognised option' "$out" 'an unknown flag names the problem'

echo "== 2. --inventory is exactly the on-disk, session-capable roster =="
inv="$(csl -- --inventory)"
# Launchable rows only: since 0.36.0 the inventory ALSO reports registered-but-missing models as
# "#missing<TAB>alias<TAB>subdir" so the picker can offer to retire them (user 2026-10-15).
assert_eq "${#ON_DISK_SESSION_MODELS[@]}" "$(printf '%s\n' "$inv" | grep -v '^#missing' | grep -c .)" \
  "inventory lists ${#ON_DISK_SESSION_MODELS[@]} models"
# 7 columns since the 2026-11-22 hotfix: alias, backend, effort, role, broken-flag, ctx, subdir
# (bin/csl appends cols 6-7 so positional consumers of 1-5 are unchanged; the fixture models
# have no ctx, so col 6 is empty and col 7 is the on-disk subdir).
assert_eq "$SESSION_RAPID	rapid	$SESSION_RAPID_EFFORT	$SESSION_RAPID_ROLE			$SESSION_RAPID_DIR" \
  "$(printf '%s\n' "$inv" | grep "^$SESSION_RAPID	")" 'a Rapid row carries backend, configured effort and role'
assert_eq "$SESSION_VLLM	vllm	$SESSION_VLLM_EFFORT	$SESSION_VLLM_ROLE			$SESSION_VLLM_DIR" \
  "$(printf '%s\n' "$inv" | grep "^$SESSION_VLLM	")" 'a vllm row carries backend, configured effort and role'
# Whole-line test (assert_no_grep is grep -F, where a leading ^ would be a literal character).
if printf '%s\n' "$inv" | grep -q "^$ABSENT	"; then check 1 'a registered model with no weights is not listed as launchable'
else check 0 'a registered model with no weights is not listed as launchable'; fi
assert_grep "#missing	$ABSENT	$ABSENT_DIR" "$inv" 'and is reported as #missing for the cleanup offer'
assert_no_grep "$DISPATCH_ONLY	" "$inv" 'a dispatch-only backend (no /v1/messages) is omitted'

echo "== 3. --dry-run shows the roster and the toggle defaults =="
out="$(csl -- --dry-run-skip-preflight)"
for a in "${ON_DISK_SESSION_MODELS[@]}"; do
  assert_grep_flexible "^  $a +backend=" "$out" "dry run lists $a"
done
assert_grep_flexible "$SESSION_VLLM +backend=vllm +thinking=true +effort=$SESSION_VLLM_EFFORT +roles=$SESSION_VLLM_ROLE" "$out" \
  'dry run shows backend, thinking, effort and role per model'
assert_no_grep "  $ABSENT " "$out" 'dry run omits the absent model'
assert_grep 'Auto-mode: blind-trust' "$out" 'auto mode defaults to blind-trust (state 0)'
assert_grep 'Telemetry: OFF' "$out" 'telemetry defaults OFF (a local session stays local)'
assert_grep 'Watcher:   OFF' "$out" 'the watcher defaults OFF'
assert_grep 'Stop hook: OFF' "$out" 'the queued-prompt hook defaults OFF (since 0.22.3)'
assert_grep_flexible 'Subagents: native Agent/Workflow' "$out" 'free sessions keep native subagents (0.27.0)'
assert_no_grep 'Intercept Agents' "$out" 'no local intercept toggle any more (cloud-only setting)'
assert_no_grep 'Using public fallback defaults' "$out" 'no fallback notice when config.local.sh exists'
for case_ in "CSL_AUTO_MODE_STATE=1|Auto-mode: classifier" "CSL_AUTO_MODE_STATE=2|Auto-mode: off" \
             "CSL_TELEMETRY=1|Telemetry: ON" "CSL_WATCH=1|Watcher:   ON" "CSL_STOP_HOOK=1|Stop hook: ON"; do
  var="${case_%%|*}"; want="${case_#*|}"
  assert_grep "$want" "$(csl "$var" -- --dry-run-skip-preflight)" "$var shows '$want'"
done

echo "== 4. --picker-launch hands the launcher what the picker chose =="
# The picker always exports LA_AUTO_MODE / LA_BLIND_AUTO / LA_TELEMETRY / LA_ENABLE_MCP itself;
# csl only owns the toggle it re-derives (stop hook), so that is its default.
csl -- --picker-launch "$SESSION_RAPID" "$SESSION_RAPID_EFFORT" >/dev/null
assert_grep "$SESSION_RAPID|$SESSION_RAPID_EFFORT|" "$(cat "$SB/result" 2>/dev/null)" 'the alias and effort reach the launcher'
assert_grep '|stop=0|' "$(result)" 'with nothing set, csl hands the launcher hook OFF'
# The picker exports its toggles as the LAUNCHER's variable names. csl used to re-derive
# LA_QUEUE_STOP_HOOK from CSL_* and silently drop the picker's choice.
csl LA_AUTO_MODE=1 LA_BLIND_AUTO=0 LA_TELEMETRY=1 LA_QUEUE_STOP_HOOK=1 LA_ENABLE_MCP=1 \
  -- --picker-launch "$SESSION_VLLM" max >/dev/null
assert_eq "$SESSION_VLLM|max|auto=1|blind=0|telemetry=1|stop=1|mcp=1" "$(result)" \
  'every toggle the picker exports reaches the launcher unchanged'
csl CSL_STOP_HOOK=1 -- --picker-launch "$SESSION_RAPID" low >/dev/null
assert_grep '|stop=1|' "$(result)" 'CSL_STOP_HOOK still sets the default'
out="$(csl CSL_WATCH=1 -- --picker-launch "$SESSION_RAPID" high)"
assert_grep_flexible 'watcher .*--attach [0-9]+' "$out" 'CSL_WATCH=1 offers the watcher, following the session pid'
out="$(csl -- --picker-launch "$SESSION_RAPID" high)"
assert_no_grep '--attach' "$out" 'the watcher is not opened unless asked for'
csl -- "$SESSION_VLLM" xhigh >/dev/null
assert_grep "$SESSION_VLLM|xhigh|" "$(result)" 'csl <alias> <effort> passes straight through to the launcher'

echo "== 5. installed-copy fallback notice =="
FB="$SB/fallback"; la_test_sandbox "$FB" || exit 1
mkdir -p "$FB/home/.models/$SESSION_RAPID_DIR"
head -c 2097152 /dev/zero > "$FB/home/.models/$SESSION_RAPID_DIR/weights.bin"
# Deliberately config.example.sh, NOT config.local.sh, so la_load_config takes the fallback branch.
cat > "$FB/config/config.example.sh" <<FALLBACK_CONFIG
LA_MODELS_DIR="\$HOME/.models"
LA_RAPID_BIN=/nonexistent/rapid-mlx
la_register $SESSION_RAPID $SESSION_RAPID_DIR rapid qwen "" false claude-opus-5 high
FALLBACK_CONFIG
out="$(env "${CLEAN_ENV[@]}" HOME="$FB/home" bash "$FB/bin/csl" --dry-run-skip-preflight 2>&1)"
assert_grep 'Using public fallback defaults' "$out" 'the fallback notice appears when only config.example.sh exists'

# --- the remote numbered menu (csl remote) ----------------------------------------------------
NAV="$SB/nav"
remote_menu() {  # remote_menu <keys> [VAR=value ...] — drives the csl-owned menu, nav token in $NAV
  local keys="$1"; shift
  rm -f "$NAV"
  printf '%b' "$keys" | env "${CLEAN_ENV[@]}" HOME="$SB/home" TMPDIR="$SB/tmp" "$@" \
    bash "$SB/bin/remote-session.sh" --csl-owner --csl-nav-file "$NAV" 2>&1
}
nav_target() { head -1 "$NAV" 2>/dev/null; }
nav_state()  { grep "^$1=" "$NAV" 2>/dev/null | cut -d= -f2; }

echo "== 6. csl remote opens the remote numbered menu =="
out="$(printf 'q\n' | env "${CLEAN_ENV[@]}" HOME="$SB/home" TMPDIR="$SB/tmp" bash "$SB/bin/csl" remote 2>&1)"
assert_grep_flexible 'Remote cloud-API agents' "$out" 'csl remote reaches the remote menu'
assert_no_grep 'unknown remote alias' "$out" 'quitting never falls through to alias resolution'

# 0.67.5: 'api' is an alias of 'remote' — same lane, same menu, same quit semantics
out="$(printf 'q\n' | env "${CLEAN_ENV[@]}" HOME="$SB/home" TMPDIR="$SB/tmp" bash "$SB/bin/csl" api 2>&1)"
assert_grep_flexible 'Remote cloud-API agents' "$out" 'csl api reaches the same remote menu'
assert_no_grep 'unknown remote alias' "$out" 'csl api quits without falling through to alias resolution'
out="$(env "${CLEAN_ENV[@]}" HOME="$SB/home" TMPDIR="$SB/tmp" CSL_REMOTE_LAUNCHER="$SB/bin/stub-remote" bash "$SB/bin/csl" api --list 2>&1)"
[ -f "$SB/bin/stub-remote" ] || printf '#!/usr/bin/env bash\necho "stub-remote $*" >> "%s"\n' "$SB/result" > "$SB/bin/stub-remote"
chmod +x "$SB/bin/stub-remote"
out="$(env "${CLEAN_ENV[@]}" HOME="$SB/home" TMPDIR="$SB/tmp" CSL_REMOTE_LAUNCHER="$SB/bin/stub-remote" CSL_TEST_LOG="$SB/result" bash "$SB/bin/csl" api --list 2>&1)"
assert_eq "stub-remote --list" "$(cat "$SB/result" 2>/dev/null)" 'csl api passes args to remote-session.sh like csl remote'

echo "== 7. the local-capable filter: SHOWN by default (0.75.1), fail-open, f/l toggle, R reports =="
out="$(remote_menu 'q\n')"
assert_grep_flexible "\($REMOTE_TOTAL available\)" "$out" "the header counts all $REMOTE_TOTAL by default"
assert_grep_flexible 'Local-capable: SHOWN' "$out" 'the filter is SHOWN by default'
assert_grep "$REMOTE_HIDDEN_NAME" "$out" 'the classified model is listed by default'
assert_grep "$REMOTE_ONE_NAME" "$out" 'an unclassified model stays visible (fail-open)'
assert_grep "$REMOTE_TWO_NAME" "$out" 'every unclassified model stays visible'
assert_no_grep 'local-cap:' "$out" 'the ambiguous abbreviation is gone'
assert_eq quit "$(nav_target)" 'q writes the quit nav token'

out="$(remote_menu 'f\nq\n')"
# Both renders stay in the captured stream, so assert the FILTERED render's unique marks (its
# count and label) plus the exit state; a pre-f-only match would be vacuous.
assert_grep_flexible "\($REMOTE_VISIBLE available\)" "$out" "after f, only $REMOTE_VISIBLE are counted"
assert_grep_flexible 'Local-capable: HIDDEN' "$out" 'f flips the filter to HIDDEN'
assert_eq 0 "$(nav_state LOCAL_CAPABLE)" 'the HIDDEN state is handed back to csl'
out="$(remote_menu 'l\nq\n')"
assert_eq 0 "$(nav_state LOCAL_CAPABLE)" 'l toggles the filter exactly like f'

out="$(remote_menu 'q\n' CSL_LOCAL_CAPABLE=0)"
# 0.75.1: an explicit CSL_LOCAL_CAPABLE wins over the shown-by-default state, so a child driven
# directly with 0 must start HIDDEN (the default would list the classified model).
assert_no_grep "$REMOTE_HIDDEN_NAME" "$out" 'an explicit CSL_LOCAL_CAPABLE=0 hides the classified model'
assert_grep_flexible 'Local-capable: HIDDEN' "$out" 'the env-hidden state renders as HIDDEN'

out="$(remote_menu 'R\n\nq\n')"
assert_no_grep '(report unavailable)' "$out" 'R renders the hidden-model report'
assert_grep_flexible "^$REMOTE_HIDDEN\$" "$out" 'R names the hidden model'
assert_grep 'press enter to return to menu' "$out" 'R tells the user how to get back'
assert_eq 2 "$(printf '%s' "$out" | grep -c 'Remote cloud-API agents')" 'after R, the menu redraws (does not exit)'

echo "== 8. a number resolves against the rows ON SCREEN, filtered or not =="
# --dry-run prints the resolved model id and stops before launching, so the selection is observable.
pick() { rm -f "$NAV"; printf '%b' "$1" | env "${CLEAN_ENV[@]}" HOME="$SB/home" TMPDIR="$SB/tmp" \
  bash "$SB/bin/remote-session.sh" --csl-owner --csl-nav-file "$NAV" --dry-run 2>&1; }
assert_grep_flexible "model +: $REMOTE_HIDDEN_MODEL\$" "$(pick '2\n')" \
  "unfiltered row 2 is $REMOTE_HIDDEN (the classified model is shown by default)"
assert_grep_flexible "model +: $REMOTE_TWO_MODEL\$" "$(pick 'f\n2\n')" \
  "after f, filtered row 2 is $REMOTE_TWO, not a stale unfiltered index"

echo "== 9. navigation tokens and state sync back to csl =="
remote_menu 'h\n' >/dev/null
assert_eq home "$(nav_target)" 'h hands control back to Home'
remote_menu 's\n' >/dev/null
assert_eq local "$(nav_target)" 's jumps to the local picker'
remote_menu 'a\nh\n' >/dev/null
assert_eq 1 "$(nav_state AUTO_MODE_STATE)" 'a cycles blind-trust -> classifier, and csl is told'
remote_menu 'a\na\na\nh\n' >/dev/null
assert_eq 0 "$(nav_state AUTO_MODE_STATE)" 'three presses of a wrap back to blind-trust'
remote_menu 't\nh\n' >/dev/null
assert_eq 1 "$(nav_state TELEMETRY)" 't flips telemetry, and csl is told'

echo "== 10. every framed row is the same display width, and none overflows =="
# Alignment cannot be asserted with grep: rows differ in CHARACTER count on purpose, and it is
# their DISPLAY width that must match. Emoji count two columns; U+FE0F counts zero.
out="$(remote_menu 'f\nq\n')"
box_widths="$(printf '%s' "$out" | LC_ALL=en_US.UTF-8 python3 -c '
import sys, unicodedata
def width(text):
    total = 0
    for char in text:
        if char == "️" or unicodedata.combining(char):
            continue
        total += 2 if (unicodedata.east_asian_width(char) in ("W", "F")
                       or ord(char) >= 0x1F300) else 1
    return total
rows = [l.split("Select [")[-1] for l in sys.stdin.read().split("\n")]
seen = {width(r) for r in rows if r.startswith(("║", "╔", "╠", "╚"))}
print(len(seen), sorted(seen))
')"
if [ "${box_widths%% *}" = "1" ]; then check 0 "all framed rows share ONE display width (got: $box_widths)"; else check 1 "all framed rows share ONE display width (got: $box_widths)"; fi
assert_no_grep '║.*║.*║' "$out" 'no row renders a stray frame character mid-line'

echo "== 11. y copies a row's launch command to the clipboard (0.50.8: csl menu had no copy) =="
STUBBIN="$SB/tmp/stubbin"; mkdir -p "$STUBBIN"
CLIP="$SB/tmp/clip.txt"; : > "$CLIP"
printf '#!/bin/sh\ncat > "%s"\n' "$CLIP" > "$STUBBIN/pbcopy"; chmod +x "$STUBBIN/pbcopy"
out="$(remote_menu 'y\n1\nq\n' "PATH=$STUBBIN:$PATH")"
assert_grep "y) Copy a row's launch command" "$out" 'the menu offers the copy action'
assert_grep "Copied to clipboard: csl remote $REMOTE_ONE" "$out" 'y + row 1 copies the launch command'
assert_eq "csl remote $REMOTE_ONE" "$(cat "$CLIP")" 'the stubbed pbcopy received exactly the launch command'
assert_eq quit "$(nav_target)" 'q after copying still quits cleanly'
# row numbers track the FILTERED list: with the hidden row revealed, row 1 is still $REMOTE_ONE
out="$(remote_menu 'f\ny\n1\nq\n' "PATH=$STUBBIN:$PATH")"
assert_eq "csl remote $REMOTE_ONE" "$(cat "$CLIP")" 'after f, row 1 is still the first roster entry'
# empty input cancels and copies nothing
: > "$CLIP"
out="$(remote_menu 'y\n\nq\n' "PATH=$STUBBIN:$PATH")"
assert_grep 'Copy cancelled.' "$out" 'empty row number cancels the copy'
assert_eq "" "$(cat "$CLIP")" 'cancelled copy writes nothing to the clipboard'

printf '\n%d passed, %d failed\n' "$PASS" "$FAIL"
[ "$FAIL" -eq 0 ]
