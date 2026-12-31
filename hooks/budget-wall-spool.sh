#!/usr/bin/env bash
# budget-wall-spool.sh — StopFailure hook (INSTANT shell only).
#
# Measured 2026-11-19 (probes q1hook7/8/9/10/11, engine 2.1.327): at StopFailure the engine
# gives the hook only a small, variable window (~100 ms; probes 10/11 showed it winning and
# losing the same race across runs) and kills anything it spawns (same-group backgrounded
# python AND setsid grandchildren both died before their first write; "setsid" = a child
# detached with os.setsid(): macOS has no `setsid` command, Linux does). StopFailure hooks
# run in PARALLEL (measured 2026-11-20), so list order is irrelevant; this hook does the
# minimum: mkdir the pending dir, then consume stdin with
# BASH BUILTINS ONLY (no cat, no date, no subshell — every fork narrows the window), and
# exit. The capture itself runs at the next SessionStart (budget-wall-capture.py --pending),
# where full time is available (Q1/Q2 cat-hook captures prove SessionStart is reliable).
#
# Usage: budget-wall-spool.sh [--help]
# Env: FA_TAKEOVER_DIR (override of ${XDG_STATE_HOME:-~/.local/state}/free-agents/takeovers)
set -u

case "${1:-}" in
    -h|--help)
        echo "budget-wall-spool.sh — StopFailure hook: spool the hook payload to <root>/.pending/<pid>.json"
        echo "Usage: budget-wall-spool.sh [--help]   Env: FA_TAKEOVER_DIR"
        exit 0
        ;;
    "") ;;
    *) echo "budget-wall-spool.sh: unknown flag: $1" >&2; exit 2 ;;
esac

root="${FA_TAKEOVER_DIR:-${XDG_STATE_HOME:-$HOME/.local/state}/free-agents/takeovers}"
case "$root" in
    /*) ;;
    *) echo "budget-wall-spool.sh: FA_TAKEOVER_DIR must be absolute: $root" >&2; exit 2 ;;
esac
d="$root/.pending"
# payloads carry the walled session's last message: dir 0700 / file 0600 (umask is a builtin)
umask 077
# NO fork in the hot path when the dir already exists (the SessionStart worker pre-creates
# it): `[ -d ]` is a builtin; mkdir runs only on first use. fail-open on any error.
[ -d "$d" ] || mkdir -p "$d" 2>/dev/null || exit 0
f="$d/$$.json"
{
    # Header line: THIS (dying) session's endpoint. The worker runs in the NEXT session,
    # whose own ANTHROPIC_BASE_URL says nothing about where the wall happened (PR #7
    # review). printf and ${var+x} are builtins/expansions — still zero forks.
    if [ -n "${ANTHROPIC_BASE_URL+x}" ]; then
        printf '#fa-endpoint %s\n' "$ANTHROPIC_BASE_URL"
    else
        printf '#fa-endpoint-unset\n'
    fi
    # 0.72.1: a probe launcher's opt-out, recorded HERE because the consumer runs later in
    # another process that does not have this session's env (budget-wall-capture.py reads it)
    if [ -n "${FA_NO_TAKEOVER+x}" ]; then
        v=${FA_NO_TAKEOVER//$'\n'/ }  # a raw newline would inject extra spool lines
        printf '#fa-no-takeover %s\n' "$v"
    fi
    # and its temp root: the watcher's own TMPDIR (often unset under launchd) says nothing about
    # where THIS session's probe projects live
    if [ -n "${TMPDIR:-}" ]; then
        v=${TMPDIR//$'\n'/ }
        printf '#fa-tmpdir %s\n' "$v"
    fi
    # 0.77.0: the launch route + profile, so a paid successor reopens the SAME way (D7/D10)
    if [ -n "${JOYIA_KEYSWITCH_SESSION:-}" ]; then
        v=${JOYIA_KEYSWITCH_SESSION//$'\n'/ }
        printf '#fa-keyswitch-session %s\n' "$v"
    fi
    if [ -n "${CLAUDE_PROJECTS_PROFILE:-}" ]; then
        v=${CLAUDE_PROJECTS_PROFILE//$'\n'/ }
        printf '#fa-launch-profile %s\n' "$v"
    fi
    # 0.77.0: a Herdr tab's terminal id + this hook's parent pid, so the successor opens in a
    # Herdr tab of the same space (the capture verifies both: the id alone can be stale)
    if [ -n "${HC_TERMINAL_ID:-}" ]; then
        v=${HC_TERMINAL_ID//$'\n'/ }
        printf '#fa-hc-terminal %s\n#fa-hc-ppid %s\n' "$v" "$PPID"
    fi
    if [ -n "${CLAUDE_PROJECTS_VIA:-}" ]; then
        v=${CLAUDE_PROJECTS_VIA//$'\n'/ }
        printf '#fa-launch-via %s\n' "$v"
    fi
    while IFS= read -r line || [ -n "$line" ]; do
        printf '%s\n' "$line"
    done
} > "$f"
# Floor contract (plan 2026-12-09, Task 7): this hook is a pure-bash builtins job that works
# at the base floor (no Python, no CLT), and it must never classify SILENT (exit 0 + empty
# stdout). ONE line per session — `[ -e ]`, printf and `:` are builtins and the marker write
# happens once, so the ~100 ms StopFailure teardown window keeps every fork out of the hot
# path (measured 2026-11-19/20; the fork-free pin also keeps hooks.json invoking this script
# DIRECTLY under bash — a sh door wrapper would add one fork, so the script IS its own door).
_spool_mark=${TMPDIR:-/tmp}/fa-spool-clear-$PPID
if [ ! -e "$_spool_mark" ]; then
    printf 'free-agents: budget-wall-spool — spooled with bash builtins only (works at the base floor, no dependency)\n'
    : > "$_spool_mark" 2>/dev/null
fi
exit 0