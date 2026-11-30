#!/usr/bin/env bash
# handover-verify — prove a launched session STARTED WORK, not that its port listens.
#
# C0b (v0.46.0, measured 2026-10-25): a launch's --verify used to check
# `lsof -sTCP:LISTEN` — true for an idle session, so it reported success on the
# failure. The verify that matters proves the FIRST PROMPT ARRIVED: a transcript
# for the new session's sessionId whose content contains the handoff path.
#
# Resolution: the sessionId comes from --session-id, or from the launcher's
# registry entry ~/.claude/sessions/<pid>.json (--pid). The transcript is found by
# globbing <projects-dir>/*/<sessionId>.jsonl — never by guessing the project
# directory from the launch cwd, which would read as NOT_VERIFIED for the wrong
# reason. Polls once a second until the timeout, then reports.
#
# Usage:
#   handover-verify.sh --expect SUBSTRING [--session-id ID | --pid PID]
#                      [--timeout S] [--sessions-dir D] [--projects-dir D] [--rundir D]
#   handover-verify.sh --help
# Prints VERIFIED (exit 0) once the transcript exists AND contains the substring;
# NOT_VERIFIED (exit 1) when the timeout expires without that; WAITING_FOR_PORT (exit 3)
# when the timeout expires while the launcher is still waiting for a free proxy port
# (0.67.0 — a live port-wait-*.json record in the rundir). Read-only.
set -u
SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
usage() {
    cat <<'USAGE'
handover-verify.sh — prove a launched session received its first prompt.

Usage:
  handover-verify.sh --expect SUBSTRING [--session-id ID | --pid PID]
                     [--timeout S] [--sessions-dir D] [--projects-dir D]

  --expect SUBSTRING   text the new session's transcript must contain. Required. Prefer a
                       string unique to the handoff doc body (e.g. its H1 title): the
                       handoff path also appears in the link-form first prompt, so a path
                       match proves prompt delivery only, not that the doc was read.
  --session-id ID      the session id to look up directly.
  --pid PID            resolve the session id from ~/.claude/sessions/<pid>.json
                       (the launcher's registry entry for the new process).
  --timeout S          seconds to poll before giving up (default 60).
  --sessions-dir D     registry directory override (tests; default ~/.claude/sessions).
  --projects-dir D     transcript root override (tests; default ~/.claude/projects).
  --rundir D           launcher runtime dir override (tests; default LA_REMOTE_RUNDIR,
                       i.e. ${TMPDIR:-/tmp}/local-agents-remote).

Environment:
  FA_PRE_TRUST_TARGET  folder the handover was launched into (exported by the launcher
                       when pre-trust failed); used for the timeout notification.
                       Default: this script's cwd.

Prints VERIFIED (exit 0) once the transcript exists AND contains the substring;
NOT_VERIFIED (exit 1) when the timeout expires without that; WAITING_FOR_PORT (exit 3)
when the timeout expires while the launcher is still waiting for a free proxy port
(0.67.0). Read-only, except: at the first timeout with no registered session AND no live
port-wait record, ONE macOS notification is sent via fa_notify
("free-agents handover waiting", naming the target folder) — the pre-trust fallback.
USAGE
}
expect=""; sid=""; pid=""; tmo=60; sdir=""; pdir=""; rundir=""
while [[ $# -gt 0 ]]; do
    case "$1" in
        --help|-h)      usage; exit 0 ;;
        --expect)       [[ $# -ge 2 ]] || { echo 'handover-verify: --expect needs a substring' >&2; exit 2; }
                        expect="$2"; shift 2 ;;
        --session-id)   [[ $# -ge 2 ]] || { echo 'handover-verify: --session-id needs an id' >&2; exit 2; }
                        sid="$2"; shift 2 ;;
        --pid)          [[ $# -ge 2 ]] || { echo 'handover-verify: --pid needs a pid' >&2; exit 2; }
                        pid="$2"; shift 2 ;;
        --timeout)      [[ $# -ge 2 ]] || { echo 'handover-verify: --timeout needs seconds' >&2; exit 2; }
                        tmo="$2"; shift 2 ;;
        --sessions-dir) [[ $# -ge 2 ]] || { echo 'handover-verify: --sessions-dir needs a path' >&2; exit 2; }
                        sdir="$2"; shift 2 ;;
        --projects-dir) [[ $# -ge 2 ]] || { echo 'handover-verify: --projects-dir needs a path' >&2; exit 2; }
                        pdir="$2"; shift 2 ;;
        --rundir)       [[ $# -ge 2 ]] || { echo 'handover-verify: --rundir needs a path' >&2; exit 2; }
                        rundir="$2"; shift 2 ;;
        *)              echo "handover-verify: unknown argument: $1 (try --help)" >&2; exit 2 ;;
    esac
done
[[ -n "$expect" ]] || { echo 'handover-verify: --expect is required' >&2; exit 2; }
[[ -n "$sid" || -n "$pid" ]] || { echo 'handover-verify: one of --session-id / --pid is required' >&2; exit 2; }
sdir="${sdir:-${CLAUDE_CONFIG_DIR:-$HOME/.claude}/sessions}"
pdir="${pdir:-${CLAUDE_CONFIG_DIR:-$HOME/.claude}/projects}"
rdir="${rundir:-${LA_REMOTE_RUNDIR:-${TMPDIR:-/tmp}/local-agents-remote}}"

# 0.67.0: a port-wait record with a LIVE launcher_pid means the launch is queued for a free
# proxy port — report WAITING_FOR_PORT, not a trust-dialog failure. Liveness = kill -0 plus
# a zombie check (a SIGKILLed launcher stays a zombie until its reaper runs) plus a
# start-time compare: a REUSED launcher pid must not make a dead launcher's record read as
# live (the record carries launcher_start for exactly this).
_wait_record_line() { # -> the WAITING_FOR_PORT line for the first live record, empty if none
    local f fields lpid lstart rest since held total backstop
    for f in "$rdir"/port-wait-*.json; do
        [[ -f "$f" ]] || continue
        fields="$(python3 -c 'import json,sys
d = json.load(open(sys.argv[1]))
print(d.get("launcher_pid",""), d.get("launcher_start",""), d.get("since",0), d.get("held",0), d.get("total",0), d.get("backstop_s",0))' "$f" 2>/dev/null || true)"
        lpid="${fields%% *}"; rest="${fields#* }"
        [[ -n "$lpid" ]] || continue
        kill -0 "$lpid" 2>/dev/null || continue
        [[ "$(ps -o stat= -p "$lpid" 2>/dev/null)" == *Z* ]] && continue
        lstart="${rest%% *}"; rest="${rest#* }"
        # pid reuse guard: the live process's start must match the record's launcher_start.
        # ps's lstart format is locale-dependent ("Sat Nov 28…" under LC_ALL=C vs "Sa. 28
        # Nov.…" otherwise), and the record was written by a launcher under ITS locale, so
        # accept a match under either — never a bare pid match.
        live_c="$(LC_ALL=C ps -o lstart= -p "$lpid" 2>/dev/null | tr -s ' ' '_')"
        live_d="$(ps -o lstart= -p "$lpid" 2>/dev/null | tr -s ' ' '_')"
        [[ "$live_c" == "$lstart" || "$live_d" == "$lstart" ]] || continue
        since="${rest%% *}"; rest="${rest#* }"; held="${rest%% *}"; rest="${rest#* }"
        total="${rest%% *}"; backstop="${rest#* }"
        echo "WAITING_FOR_PORT since $(date -r "$since" +%H:%M 2>/dev/null || echo '?') ($held/$total in use; waiting while its launcher lives, backstop ${backstop}s)"
        return 0
    done
    return 1
}
if [[ -z "$sid" ]]; then
    regf="$sdir/$pid.json"
    if [[ ! -r "$regf" ]]; then
        echo "NOT_VERIFIED: no registry entry for pid $pid ($regf)"
        exit 1
    fi
    sid="$(python3 -c 'import json,sys;print(json.load(open(sys.argv[1])).get("sessionId",""))' "$regf" 2>/dev/null || true)"
    if [[ -z "$sid" ]]; then
        echo "NOT_VERIFIED: the registry entry for pid $pid carries no sessionId"
        exit 1
    fi
    # 0.50.0 F5: the registry is keyed by pid — a RECYCLED pid must not verify another
    # session's transcript. Compare the recorded procStart with the live process.
    pstart="$(python3 -c 'import json,sys;print(json.load(open(sys.argv[1])).get("procStart",""))' "$regf" 2>/dev/null || true)"
    startedat="$(python3 -c 'import json,sys;print(json.load(open(sys.argv[1])).get("startedAt",""))' "$regf" 2>/dev/null || true)"
    if [[ -n "$pstart" || -n "$startedat" ]]; then
        # 2026-11-08 route-watcher Task 4: compare EPOCH SECONDS, not strings — the registry's
        # procStart is written in UTC while `ps lstart` prints LOCAL time, so a string compare
        # reports "recycled" for the very same instant (18:44:10 vs 19:44:10 on a CET box).
        # 2026-11-11: procStart (the PROCESS start, UTC) is now PRIMARY — it matches ps lstart
        # across timezones with the tight ±2 s window. startedAt (epoch millis) is the
        # REGISTRATION time and can lag the process start past the folder-trust dialog
        # (measured 2026-11-10: false "recycled" on a correct handover), so as a fallback it
        # gets a wide 300 s window only.
        check="$(python3 - "$pid" "$startedat" "$pstart" <<'PY' 2>/dev/null || true
import calendar, os, subprocess, sys, time
pid, startedat, pstart = sys.argv[1], sys.argv[2], sys.argv[3]
r = subprocess.run(["ps", "-o", "lstart=", "-p", pid], capture_output=True, text=True,
                   env={**os.environ, "LC_ALL": "C"})
live = " ".join(r.stdout.split())
if r.returncode != 0 or not live:
    print("NOT_RUNNING")
    raise SystemExit(0)
live_epoch = time.mktime(time.strptime(live, "%a %b %d %H:%M:%S %Y"))      # lstart is LOCAL
if pstart:
    reg_epoch = calendar.timegm(time.strptime(pstart, "%a %b %d %H:%M:%S %Y")) # procStart: process start, UTC (time.timegm does not exist — 2026-11-11)
    tol = 2
elif startedat:
    reg_epoch = float(startedat) / 1000.0                                 # startedAt: registration time, epoch millis
    tol = 300
else:
    raise SystemExit(0)
print("OK" if abs(live_epoch - reg_epoch) <= tol else "RECYCLED")
PY
)"
        case "$check" in
            OK) ;;
            NOT_RUNNING)
                echo "NOT_VERIFIED: pid $pid is not running (registry procStart '$pstart')"
                exit 1 ;;
            RECYCLED)
                echo "NOT_VERIFIED: pid $pid was recycled (start epochs differ by more than 2s: registry ${startedat:-$pstart})"
                exit 1 ;;
            *)
                echo "NOT_VERIFIED: could not compare the start time of pid $pid"
                exit 1 ;;
        esac
    fi
fi
deadline=$(( $(date +%s) + tmo ))
seen_any=0
last_wait=""
while :; do
    for f in "$pdir"/*/"$sid.jsonl"; do
        if [[ -f "$f" ]]; then
            seen_any=1
            if /usr/bin/grep -q -- "$expect" "$f" 2>/dev/null; then
                echo "VERIFIED: $f contains the expected text"
                exit 0
            fi
        fi
    done
    # 0.67.0: print WAITING_FOR_PORT once per change while a launcher is queued for a port
    wait_line="$(_wait_record_line || true)"
    if [[ -n "$wait_line" && "$wait_line" != "$last_wait" ]]; then
        echo "$wait_line"
        last_wait="$wait_line"
    fi
    [[ $(date +%s) -lt $deadline ]] || {
        if [[ -n "$wait_line" ]]; then
            echo "$wait_line"
            echo "  (the launch is waiting for a free proxy port, not for a trust dialog — it proceeds when one frees)"
            exit 3
        fi
        echo "NOT_VERIFIED: no transcript for session $sid containing the expected text within ${tmo}s"
        echo "  hint: if NO session registered at all, the launched window is probably sitting at the"
        echo "  workspace trust dialog (accept it in that window), or claude exited at startup —"
        echo "  read the window's first 'error:' line (e.g. an unknown option from a newer CLI)"
        # 0.59.0 fallback (pre-trust Task 4, hardened in the Task 6 review): notify ONLY
        # when no session registered at all (seen_any=0) — a session that is registered
        # but slow must not trigger a trust notification. The launcher runs in the NEW
        # window, so its exported FA_PRE_TRUST_TARGET never reaches this process: resolve
        # the launch cwd from the launcher pid via lsof (same as local-watch.sh:141),
        # else this script's cwd.
        if [[ $seen_any -eq 0 ]]; then
            _pt_target="${FA_PRE_TRUST_TARGET:-}"
            if [[ -z "$_pt_target" && -n "$pid" ]]; then
                _pt_target="$(lsof -p "$pid" 2>/dev/null | awk '$4=="cwd"{print $NF; exit}')"
            fi
            [[ -n "$_pt_target" ]] || _pt_target="$PWD"
            python3 "$SCRIPT_DIR/fa_notify.py" "free-agents handover waiting" \
                "Claude Code is asking whether you trust $_pt_target — answer it in the new window to start the handover." \
                --caller "$SCRIPT_DIR/handover-verify.sh" || true
        fi
        exit 1
    }
    sleep 1
done
