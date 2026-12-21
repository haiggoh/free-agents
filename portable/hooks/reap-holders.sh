#!/bin/bash
# reap-holders.sh — SessionStart hook: run the holder fallback detached, bounded, fail-open.
#
# WHY DETACHED: la-evict.sh --reap (dead-holder reclaim + dispatch-only idle sweep) can take
# a few seconds (lsof/ps per port); session start must never wait on it or fail because of it.
# The watchdog bounds it to LA_REAP_TIMEOUT_S (default 60s) so a wedged run cannot pile up.
# Fail-open by construction: this hook always exits 0.
set -u
# Arguments are parsed before anything runs: --help prints usage, anything else exits 2.
if [ $# -gt 0 ]; then
    case "$1" in
        -h|--help)
            printf '%s\n' "reap-holders.sh — SessionStart hook: runs la-evict.sh --reap detached, bounded, fail-open."
            printf '%s\n' "Usage: reap-holders.sh [--help]   (no arguments; the hook always exits 0)"
            printf '%s\n' "Env: LA_REAP_TIMEOUT_S (default 60, reap watchdog), FA_SERVER_LIFECYCLE=0 (skip the reap)"
            exit 0 ;;
        *)
            printf 'reap-holders.sh: unknown argument: %s\n' "$1" >&2
            printf 'usage: reap-holders.sh [--help]\n' >&2
            exit 2 ;;
    esac
fi
_d="$(cd -P "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
[ -f "$_d/bin/la-evict.sh" ] || exit 0
if [ "${FA_SERVER_LIFECYCLE:-1}" = "0" ]; then exit 0; fi
nohup "$_d/bin/la-evict.sh" --reap >/dev/null 2>&1 &
_p=$!
# Watchdog: kill the reap AND its children (the python3 server_holders.py grandchildren —
# a hung lsof/ps per port would otherwise survive the parent and pile up).
( sleep "${LA_REAP_TIMEOUT_S:-60}"; pkill -TERM -P "$_p" 2>/dev/null; kill "$_p" 2>/dev/null ) >/dev/null 2>&1 &
exit 0
