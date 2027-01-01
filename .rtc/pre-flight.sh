#!/usr/bin/env bash
# .rtc/pre-flight.sh — free-agents' extra test gates, before anything else is shipped.
#
# Extracted in behaviour from the old ~/.claude/scripts/fa-ship.sh, which ran the main suite and the
# two venv suites TOGETHER. rtc-ship.sh runs the main suite itself, so this hook owns the two that
# need their own interpreters:
#
#   LiteLLM contract — test_la_proxy_hooks.py, test_anthropic_route.py, test_litellm_contract.py
#   picker pilots    — test_session_picker_pty.py, test_new_features.py
#
# The main suite alone SKIPS all five files, so without this hook a release ships untested code in
# the proxy contract and the TUI. That is the whole reason these gates exist.
#
# ONE DELIBERATE CHANGE from fa-ship.sh: a MISSING venv now FAILS the gate. It used to print
# "⚠ no LiteLLM venv — the contract gate is NOT run" and succeed, which is a gate that reports
# success while covering nothing — the exact failure shape rtc-ship.sh exists to prevent. The venvs
# are created by this repo's own scripts, so a missing one is a broken environment, not a reason to
# ship blind. Set FA_ALLOW_MISSING_VENVS=1 to keep the old warning-and-continue behaviour.
#
# Env: FA_LITELLM_PY / FA_PICKER_PY   interpreters for the two gates (defaults below)
#      FA_ALLOW_MISSING_VENVS=1        degrade to the old warning instead of failing
# Usage: ./.rtc/pre-flight.sh   (run by rtc-ship.sh from the repo root)
# --help must never run the real work (0.50.0 help sweep): parse args before anything else.
case "${1:-}" in
  -h|--help)
    printf 'Usage: bash %s [--help]\n\n%s\n' "$0" \
      ".rtc/pre-flight.sh — extra test gates rtc-ship.sh runs before packaging: the litellm and picker venv gates, plus the live_proxy gate (tests/live_proxy: REAL LiteLLM vs a fake OpenAI upstream, serial — cold starts ≈3 min; collected only with FA_LIVE_PROXY_GATE=1, set here), plus the gui venv gate (tests/test_gui_browser.py). Env: FA_LITELLM_PY, FA_PICKER_PY, FA_GUI_PY override the venv interpreters; FA_LIVE_PROXY_TESTS overrides the live gate's test path (an empty dir must FAIL the gate)."
    exit 0 ;;
  "") ;;
  *) printf 'Usage: bash %s [--help]  (unknown argument: %s)\n' "$0" "$1" >&2; exit 2 ;;
esac

set -uo pipefail

# 0.72.1 backstop: a stale portable/ fails here in seconds with the fix, not ~12 min into the
# main gate (test_portable). .rtc/post-bump.sh normally rebuilds it during the bump; this catches
# a bump made with an rtc older than 1.10.0, or a hand edit after the bump.
if ! python3 scripts/build-portable.py --check >/dev/null 2>&1; then
  echo '✖ portable/ is stale — run: python3 scripts/build-portable.py (then commit portable/)' >&2
  exit 1
fi

# ---- vendored door kits (K5a, plan 2026-12-12-native-surface-spawning) ------------------
# lib/spawn + lib/tls are vendored from run-to-completion with door-kit and are NEVER edited
# here. The gate re-checks the manifest checksums AND staleness against the rtc source
# (`door-kit check --kit <kit> --against "$RTC_ROOT" .`): exit 1 edited/missing, 3 stale,
# 4 rtc source unavailable. Inside a release the rtc source must exist — missing is a FAIL,
# never a skip. RTC_ROOT comes from the env or is self-discovered as the run-to-completion
# checkout next to this repo's canonical checkout (releases run from a git worktree on the
# dev Mac only, so no hardcoded path is needed).
if [ -f lib/spawn/door-kit.json ] || [ -f lib/tls/door-kit.json ] || [ -f lib/watch/door-kit.json ]; then
  RTC_ROOT="${RTC_ROOT:-}"
  if [ -z "$RTC_ROOT" ]; then
    _common="$(git rev-parse --path-format=absolute --git-common-dir 2>/dev/null || true)"
    if [ -n "$_common" ] && [ "$(basename "$_common")" = ".git" ]; then
      RTC_ROOT="$(dirname "$(dirname "$_common")")/run-to-completion"
    fi
  fi
  if [ -z "$RTC_ROOT" ] || [ ! -x "$RTC_ROOT/bin/door-kit" ]; then
    echo "✖ vendored kits present but the run-to-completion source is unavailable (RTC_ROOT=${RTC_ROOT:-<unresolved>}, no bin/door-kit) — FAIL (release gate; set RTC_ROOT to the run-to-completion checkout)" >&2
    exit 1
  fi
  _dk_rc=0
  for _kit in spawn tls watch; do
    [ -f "lib/$_kit/door-kit.json" ] || continue
    "$RTC_ROOT/bin/door-kit" check --kit "$_kit" --against "$RTC_ROOT" . || _dk_rc=$?
  done
  if [ "$_dk_rc" != 0 ]; then
    echo "✖ door-kit check FAILED (rc=$_dk_rc): a vendored lib/ kit was hand-edited, is stale vs $RTC_ROOT, or the rtc source is unavailable (exit 4) — re-vendor with: $RTC_ROOT/bin/door-kit vendor --kit spawn . && $RTC_ROOT/bin/door-kit vendor --kit tls ." >&2
    exit "$_dk_rc"
  fi
  echo "✓ door-kit check: lib/spawn + lib/tls + lib/watch clean and current vs $RTC_ROOT"
fi

LITELLM_PY=${FA_LITELLM_PY:-$HOME/.local/pipx/venvs/litellm/bin/python}
PICKER_PY=${FA_PICKER_PY:-$HOME/.local/share/free-agents/picker-venv/bin/python}
GUI_PY=${FA_GUI_PY:-$HOME/.local/share/free-agents/gui-venv/bin/python}

LITELLM_TESTS="tests/test_la_proxy_hooks.py tests/test_anthropic_route.py tests/test_litellm_contract.py tests/test_bridge_shim.py"
PICKER_TESTS="tests/test_session_picker_pty.py tests/test_new_features.py tests/test_local_capable_verdict_0521.py tests/test_picker_load_race_matrix_0540.py tests/test_lowkey_api_groups_0540.py tests/test_hf_params_cache_0540.py tests/test_back_row_rule_0540.py tests/test_hotkey_shift_0540.py tests/test_picker_copy_keyboard_0540.py tests/test_cycle_indicators_0555.py tests/test_cycle_ui_0554.py tests/test_hf_warm_completes_0541.py tests/test_hf_cache_writer_0541.py tests/test_no_real_notifications_0541.py tests/test_lowkey_keep_open_0541.py tests/test_lowkey_api_label_0541.py tests/test_lowkey_spinner_0541.py tests/test_registry_section_migration_0541.py tests/test_local_action_emoji_0541.py tests/test_dispatch_none_timeout_0562.py tests/test_quit_icon_hover_0562.py tests/test_picker_limits_infobox.py tests/test_resume_picker_0870.py tests/test_large_context_filter.py tests/test_roster_warm_0621.py"
GUI_TESTS="tests/test_gui_browser.py tests/test_gui_main_args.py"   # fast GUI-venv files; the playwright/crawl/theme suites run pre-merge (skip in the gate interpreter)

# Only what EXISTS: a renamed or deleted test file must not reach pytest as a path error, and a
# gate whose files are ALL gone must fail rather than "pass" over nothing.
existing() {  # existing <space-separated files> -> the subset that exists, one per line
  local f
  for f in $1; do [ -f "$f" ] && printf '%s\n' "$f"; done
  return 0
}

run_gate() {  # run_gate <name> <interpreter> <space-separated test files>
  local name=$1 py=$2 files=$3 d rc
  local -a t=()
  while IFS= read -r f; do [ -n "$f" ] && t+=("$f"); done < <(existing "$files")
  if [ ! -x "$py" ]; then
    if [ "${FA_ALLOW_MISSING_VENVS:-0}" = 1 ]; then
      echo "⚠ no $name venv at $py — the $name gate is NOT run" >&2; return 0
    fi
    echo "✖ no $name venv at $py — the $name gate would NOT run" >&2
    echo "  recreate it, or set FA_ALLOW_MISSING_VENVS=1 to knowingly ship without it" >&2
    return 1
  fi
  if [ "${#t[@]}" -eq 0 ]; then
    echo "✖ $name gate: none of its test files exist — the gate would cover nothing" >&2; return 1
  fi
  d=$(mktemp -d)
  # 0.56.6 L1: per-test timeout with stack dumps, but ONLY where the venv has pytest-timeout
  # (the picker venv pins it; the pipx litellm venv may not) — an unsupported flag errors out.
  local -a to=()
  if "$py" -m pytest --help 2>/dev/null | grep -q -- '--timeout=TIMEOUT'; then
    to=(--timeout=900 --timeout-method=thread)
  fi
  # Same deselection as the main gate (rtc-ship.json test_cmd): the venv gates list files that
  # CONTAIN load_sensitive tests, and those flaked on the loaded shared box (2026-11-12) —
  # pass -m 'not load_sensitive' here too. The marker is registered by tests/conftest.py.
  # NOTE 0.56.15: measured -n 12 on the picker PTY file did NOT shorten the wall time
  # (shared per-worker serialization; 977 s vs 724 s serial) — the venv gates stay serial.
  if "$py" -m pytest -q -m 'not load_sensitive' "${t[@]}" -p no:cacheprovider "${to[@]}" </dev/null >"$d/out" 2>&1; then
    echo "  $name: $(grep -E 'passed|failed|no tests ran' "$d/out" | tail -1)"
    rm -rf "$d"; return 0
  fi
  echo "✖ $name gate FAILED: $(grep -E 'passed|failed|error' "$d/out" | tail -1)" >&2
  grep -E '^(FAILED|ERROR) ' "$d/out" | head -10 >&2
  echo "  full log kept in $d" >&2
  return 1
}

# ---- live_proxy gate (provider-buckets Task 1): REAL LiteLLM vs a fake upstream -----------
# tests/live_proxy/ is collected ONLY with FA_LIVE_PROXY_GATE=1 (tests/live_proxy/conftest.py),
# so the main suite (-n 12) never starts real proxies. This gate is the ONLY route that runs
# them, and it must fail when it would cover nothing.
LIVE_PROXY_TESTS="${FA_LIVE_PROXY_TESTS:-tests/live_proxy}"

run_live_gate() {  # run_live_gate — serial, NO -m filter: the delivery proofs carry no
                   # load_sensitive marker and must never be deselected here; cold proxy
                   # starts measured ≈3 min (readiness inside the rig is progress-based,
                   # 420 s hard cap), so no -n either.
  local d
  if [ ! -d "$LIVE_PROXY_TESTS" ]; then
    echo "✖ live_proxy gate: covers nothing — $LIVE_PROXY_TESTS does not exist" >&2; return 1
  fi
  if [ ! -x "$LITELLM_PY" ]; then
    if [ "${FA_ALLOW_MISSING_VENVS:-0}" = 1 ]; then
      echo "⚠ no LiteLLM venv at $LITELLM_PY — the live_proxy gate is NOT run" >&2; return 0
    fi
    echo "✖ no LiteLLM venv at $LITELLM_PY — the live_proxy gate would NOT run" >&2
    echo "  recreate it, or set FA_ALLOW_MISSING_VENVS=1 to knowingly ship without it" >&2
    return 1
  fi
  local -a to=()
  if "$LITELLM_PY" -m pytest --help 2>/dev/null | grep -q -- '--timeout=TIMEOUT'; then
    # repo invariant (test_gate_timeout_below_stall.py): every --timeout=N must satisfy
    # N + 120 <= stall_seconds (1200) so the timeout dump prints before the watchdog kills
    to=(--timeout=900 --timeout-method=thread)
  fi
  d=$(mktemp -d)
  if FA_LIVE_PROXY_GATE=1 "$LITELLM_PY" -m pytest -q "$LIVE_PROXY_TESTS" \
      -p no:cacheprovider "${to[@]}" </dev/null >"$d/out" 2>&1; then
    if grep -q 'no tests ran' "$d/out" || ! grep -qE '[0-9]+ passed' "$d/out"; then
      echo "✖ live_proxy gate: covers nothing — ran zero tests" >&2; return 1
    fi
    echo "  live_proxy: $(grep -E 'passed|failed|no tests ran' "$d/out" | tail -1)"
    rm -rf "$d"; return 0
  fi
  if grep -q 'no tests ran' "$d/out"; then
    echo "✖ live_proxy gate: covers nothing — ran zero tests" >&2
  else
    echo "✖ live_proxy gate FAILED: $(grep -E 'passed|failed|error' "$d/out" | tail -1)" >&2
    grep -E '^(FAILED|ERROR) ' "$d/out" | head -10 >&2
    # E2 (waypoint free-agents-live-proxy-test): the ship log must carry the failure
    # DETAIL, not just the 6-line summary — print the FAILURES section's first
    # traceback so the timing assumption is visible without opening $d.
    sed -n '/FAILURES/,/short test summary/p' "$d/out" | head -60 >&2
    echo "  full log kept in $d" >&2
  fi
  return 1
}

# All three gates in parallel: independent interpreters, and each gate is dominated by
# interpreter startup (the live gate by the first cold proxy start).
a=$(mktemp -d); b=$(mktemp -d); c=$(mktemp -d); e=$(mktemp -d)
( run_gate litellm "$LITELLM_PY" "$LITELLM_TESTS" >"$a/out" 2>&1; echo $? >"$a/rc" ) &
pa=$!
( run_gate picker  "$PICKER_PY"  "$PICKER_TESTS"  >"$b/out" 2>&1; echo $? >"$b/rc" ) &
pb=$!
( run_live_gate >"$c/out" 2>&1; echo $? >"$c/rc" ) &
pc=$!
( FA_REQUIRE_GUI=1 run_gate gui "$GUI_PY" "$GUI_TESTS" >"$e/out" 2>&1; echo $? >"$e/rc" ) &   # missing GUI deps FAIL here, never skip
pe=$!
wait "$pa" "$pb" "$pc" "$pe"
cat "$a/out" "$b/out" "$c/out" "$e/out"
rc=0
[ "$(cat "$a/rc" 2>/dev/null || echo 1)" = 0 ] || rc=1
[ "$(cat "$b/rc" 2>/dev/null || echo 1)" = 0 ] || rc=1
[ "$(cat "$c/rc" 2>/dev/null || echo 1)" = 0 ] || rc=1
[ "$(cat "$e/rc" 2>/dev/null || echo 1)" = 0 ] || rc=1
rm -rf "$a" "$b" "$c" "$e"
[ "$rc" = 0 ] || echo "✖ pre-flight gates FAILED" >&2
exit "$rc"
