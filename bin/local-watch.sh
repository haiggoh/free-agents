#!/usr/bin/env bash
# requires: bash>=4 (door: bin/fa-door) — launcher-store internals: run through the door, which re-execs under a modern bash or prints one reason
# local-watch.sh — discover running LOCAL sessions and emit ready-to-run monitor commands.
#
# Direct routing has NO reasoning tee (the old proxy that fed qwen-reasoning.log is retired), so a
# concurrent cloud session watches a local one via two per-session sources — and this enumerates
# them for MULTIPLE concurrent local sessions at once:
#   • HEALTH (turns / timeouts / stalls / disconnects)  → the per-PORT vllm request log
#       ~/.claude/logs/vllm_<PORT>.log   (one server = one log → clean for N concurrent servers)
#   • THINKING + ACTIONS (per SESSION)                  → the native transcript .jsonl,
#       rendered for humans by bin/la-stream-render.py (thinking as clean paragraphs, one line
#       per tool call). Add --diagnostic for the raw stream.
#       tool_use (Bash/Edit/Write/git/waypoints…) and type:"thinking" blocks (post-turn, not live)
# Post-hoc reasoning of any session:  bin/thinking-log.py --session <id> [--local-only]
#
# Feed the printed `tail … | grep …` lines to your watcher (e.g. Claude Code's Monitor tool, or run
# them in a terminal). This script only DISCOVERS + PRINTS; it does not start anything.
#
# Usage:
#   local-watch.sh              # DEFAULT: open a watcher window per running local session (engine
#                               # health for its port + mutations for its transcript). With several
#                               # sessions running you get one per session, so watching two at once
#                               # needs no manual bookkeeping. If NOTHING is running there is nothing
#                               # to watch, so it falls back to the listing below rather than doing
#                               # nothing — "watch my session" is the reason you ran this, and it
#                               # should not require remembering a flag.
#   local-watch.sh --list       # print-only: sessions, active ports, transcripts + monitor commands
#   local-watch.sh --open       # force the open behaviour (explicit form of the default)
#   local-watch.sh --health     # only the vllm-log health monitor command(s), one per active port
#   local-watch.sh --mutations  # only the transcript thinking/action monitor command(s)
#   local-watch.sh --diagnostic # raw stream instead of the readable renderer (combine with any mode)
#   local-watch.sh --attach <pid>
#                               # FOLLOW one specific session, starting before it is ready. Used by
#                               # csl's watcher toggle: it is spawned at launch time, waits for that
#                               # session's port sidecar (immediate) and transcript sidecar (written
#                               # on turn 1), then tails engine health + mutations for it alone.
set -uo pipefail
_s="${BASH_SOURCE[0]}"; while [ -h "$_s" ]; do _d="$(cd -P "$(dirname "$_s")" && pwd)"; _s="$(readlink "$_s")"; case "$_s" in /*) ;; *) _s="$_d/$_s";; esac; done
BIN_DIR="$(cd -P "$(dirname "$_s")" && pwd)"
# shellcheck source=/dev/null
. "$BIN_DIR/../config/config-lib.sh"; la_load_config || exit 1
LOGDIR="$HOME/.claude/logs"; PROJ="$HOME/.claude/projects"

# --diagnostic: raw stream instead of the human renderer. Stripped from "$@" so it can appear
# anywhere without disturbing positional parsing (e.g. `--attach 123 --diagnostic`).
_la_args=()
for _a in "$@"; do
  if [ "$_a" = "--diagnostic" ]; then export LA_WATCH_DIAGNOSTIC=1; else _la_args+=("$_a"); fi
done
set -- ${_la_args[@]+"${_la_args[@]}"}
MODE="${1:-}"
# Bare invocation means "watch what's running". Resolve that to --open when there IS something to
# watch, and to the listing when there isn't, so the useful thing happens without a remembered flag.
if [ -z "$MODE" ]; then
  if pgrep -f "launch-claude-agent.sh" >/dev/null 2>&1; then MODE="--open"; else MODE="list"; fi
fi
[ "$MODE" = "--list" ] && MODE="list"

# --help must TELL, never DO. Before this guard `--help` fell through the MODE resolution and
# hit the --open path, so probing an unfamiliar script with --help OPENED TERMINAL WINDOWS --
# an unintended execution dressed up as help. Parse it before doing any work, and reject an
# unrecognised flag instead of silently treating it as the default.
case "$MODE" in
  --help|-h|help)
    cat <<'USAGE'
local-watch.sh — discover running LOCAL sessions and watch them.

Opens one watcher window per running local session (engine health for its port +
mutations for its transcript). With nothing running it prints the listing instead.

Usage:
  local-watch.sh              watch what is running (falls back to --list if nothing is)
  local-watch.sh --open       force the open behaviour (explicit form of the default)
  local-watch.sh --list       print-only: sessions, ports, transcripts + monitor commands
  local-watch.sh --attach ID  attach to one session by pid/id
  local-watch.sh --diagnostic raw stream instead of the readable render (combinable)
  local-watch.sh --help       this text

Environment:
  LA_WATCH_OFFSET_X / LA_WATCH_OFFSET_Y  watcher window offset from the session window
                                         (default 60/60) so it does not cover the session
  LA_WATCH_NO_PLACE=1                    do not position the watcher window at all
  LA_WATCH_DIAGNOSTIC=1                  same as --diagnostic
  LA_PORT_START                          first port to assume when none is recorded
USAGE
    exit 0
    ;;
  -*)
    case "$MODE" in
      --open|--list|--attach) ;;
      *) printf 'local-watch.sh: unknown option %s (try --help)\n' "$MODE" >&2; exit 2 ;;
    esac
    ;;
esac

_health_cmd() {  # $1=port
  # --diagnostic deliberately bypasses the readable renderer, so it must also bypass the dedupe
  # filter -- otherwise "raw stream" would still be collapsed and the flag would lie.
  local _filter=""
  [ -z "${LA_WATCH_DIAGNOSTIC:-}" ] && _filter="| awk -f $BIN_DIR/la-watch-filter.awk"
  # Includes the KV-cache / prefill / throughput lines: for an OPERATOR (thinking off) these are the
  # substitute for watching reasoning. They tell you which phase a long turn is in — 'cache MISS' or
  # 'prefilling N new tokens' means it is still reading the prompt and has generated nothing yet,
  # while 'N tokens in Ts (X tok/s)' is the only place the real generation rate appears.
  # Piped through la-watch-filter.awk, which strips the constant `INFO:module:` prefix, prints the
  # fixed per-request banner once, and collapses consecutive repeats into a repeat count. Kept in a
  # separate file because this string is escaped twice (printf, then osascript).
  printf "tail -n0 -f %s/vllm_%s.log | grep --line-buffered -E '\\[REQUEST\\]|last user message preview|cache (HIT|MISS|SKIP)|prefilling|tokens in .*tok/s|CLEANUP done|TIMEOUT after|timed out|timeout|Error|Traceback|Killed|OOM|Exception|EngineBusy|CLIENT DISCONNECTED' | grep --line-buffered -vE 'disconnect_guard poll' %s\n" "$LOGDIR" "$1" "$_filter"
}
# Which transcript is a given local session actually writing? READ it, do not infer it.
#
# CORRECTED 2026-08-18. The previous implementation asked lsof for the .jsonl handle held by the
# launcher's `claude` child. That can never work: Claude Code appends to the transcript and CLOSES
# it, so a live `claude` shows ZERO jsonl handles (measured across repeated samples on a running
# session). The result was that every running session — the main use case — printed "not resolvable
# yet", blaming startup timing for a design flaw.
#
# Two tempting replacements are also wrong, and both were tested:
#   • newest-mtime: picks whichever session wrote last, which from a supervising cloud session is
#     usually that session's OWN transcript.
#   • content-matching the vllm log's user-message preview: watching a log copies the watched
#     session's prompts INTO the watcher's transcript, so the watcher matches itself. Verified: the
#     latest-preview probe returned the supervising session and missed the real one.
# Claude Code also exposes no session id on the process and has no --session-id flag for a new
# session, so there is nothing to read off the process either.
#
# So the launcher records it: launch-claude-agent.sh watches for the transcript appearing in its own
# project dir after its own start (it is the one uncontaminated observer) and writes the path to a
# sidecar keyed by its pid. This function just reads that.
_transcript_for_launcher() {  # $1 = launcher pid
  local sc="$LOGDIR/local-agents-session-$1.transcript" t
  [ -s "$sc" ] || return 1
  t=$(head -1 "$sc" 2>/dev/null)
  [ -n "$t" ] && [ -f "$t" ] && printf '%s\n' "$t"
}

# Fallback only: plausible transcripts for a session whose sidecar is not there yet (a session
# started before this version, or one that has not taken its first turn). Narrowed by the claude
# process's real cwd, so at least the project dir is right. Reported as CANDIDATES, never as a fact.
_transcript_candidates() {  # $1 = claude pid
  local cwd proj
  cwd=$(lsof -p "$1" 2>/dev/null | awk '$4=="cwd"{print $NF; exit}')
  [ -n "$cwd" ] || return 1
  proj="$PROJ/$(printf '%s' "$cwd" | sed 's/[^a-zA-Z0-9]/-/g')"
  [ -d "$proj" ] || return 1
  # shellcheck disable=SC2012
  ls -t "$proj"/*.jsonl 2>/dev/null | head -3
}
_launcher_sessions() {   # -> "pid<TAB>alias" per running launcher
  # The alias is the argument AFTER the script path — NOT the last field. csl launches presets as
  # `launch-claude-agent.sh <alias> <effort>`, so $NF is the effort override on every menu-started
  # session, which would then miss the sessions log and fall back to the wrong port.
  pgrep -fl "launch-claude-agent.sh" 2>/dev/null \
    | grep -v "pgrep\|local-watch" \
    | awk '{
        pid=$1; alias="";
        for (i=2; i<=NF; i++) if ($i ~ /launch-claude-agent\.sh$/) { if (i+1<=NF) alias=$(i+1); break }
        if (alias != "") print pid "\t" alias
      }'
}
_mut_cmd() {     # $1=transcript path
  # DEFAULT: pipe the transcript through the renderer, which prints thinking as clean wrapped
  # paragraphs and one concise line per tool call, dropping ~53% of records that are pure noise to a
  # human (attachment / queue-operation / mode / permission-mode / ai-title / file-history).
  # Previously this grepped raw .jsonl, so thinking was technically on screen but illegible.
  # LA_WATCH_DIAGNOSTIC=1 (or --diagnostic) restores the raw grep for debugging the stream itself.
  if [ "${LA_WATCH_DIAGNOSTIC:-0}" = "1" ]; then
    printf "tail -n0 -f %s | grep --line-buffered -E '\"type\":\"thinking\"|\"name\":\"(Bash|Edit|Write|NotebookEdit)\"|git (commit|push)|waypoints\\.py (done|edit|add)|installed_plugins|marketplace|rm -|mv '\n" "$1"
  else
    printf "tail -n0 -f %s | %s/la-stream-render.py\n" "$1" "$BIN_DIR"
  fi
}
_active_ports() {
  local p
  for ((p=LA_PORT_START; p<=LA_PORT_MAX; p++)); do
    curl -s --max-time 2 "http://localhost:$p/v1/models" >/dev/null 2>&1 && echo "$p"
  done
}
_model_on() {    # $1=port → the non-spoof model id served (best-effort)
  curl -s --max-time 2 "http://localhost:$1/v1/models" 2>/dev/null \
    | grep -o '"id":"[^"]*"' | cut -d'"' -f4 | grep -v '^claude-' | head -1
}

# --attach <pid>: follow ONE session, tolerating that it is not ready yet.
# csl spawns this the moment it launches a session, so neither sidecar exists at first. The port
# lands immediately; the transcript only exists once the session takes its first turn (which on a
# local model can be minutes). So: start health as soon as the port is known, and fold in mutations
# whenever the transcript shows up, instead of refusing to start.
if [ "$MODE" = "--attach" ]; then
  _apid="${2:-}"
  case "$_apid" in ''|*[!0-9]*) echo "Usage: local-watch.sh --attach <launcher-pid>"; exit 1;; esac
  # 0.50.0 F5: a recycled pid must not attach to another session's transcript — if the
  # sessions registry has this pid with a different start time, warn loudly.
  _regf="${CLAUDE_CONFIG_DIR:-$HOME/.claude}/sessions/$_apid.json"
  if [ -r "$_regf" ]; then
    _pstart="$(python3 -c 'import json,sys;print(json.load(open(sys.argv[1])).get("procStart",""))' "$_regf" 2>/dev/null || true)"
    if [ -n "$_pstart" ]; then
      _live="$(LC_ALL=C ps -o lstart= -p "$_apid" 2>/dev/null | sed 's/^ *//' | tr -s ' ')"
      if [ -n "$_live" ] && [ "$_live" != "$_pstart" ]; then
        echo "WARNING: pid $_apid was recycled (registry start '$_pstart' != live '$_live') — watching a different process than the registry entry." >&2
      fi
    fi
  fi
  _pfile="$LOGDIR/local-agents-session-$_apid.port"
  _tfile="$LOGDIR/local-agents-session-$_apid.transcript"
  printf '=== local-watch --attach: following session pid %s ===\n' "$_apid"
  _port=""
  for _i in $(seq 1 60); do
    [ -s "$_pfile" ] && { _port=$(head -1 "$_pfile"); break; }
    kill -0 "$_apid" 2>/dev/null || { echo "session pid $_apid exited before publishing a port."; exit 0; }
    sleep 1
  done
  if [ -z "$_port" ]; then
    echo "No port sidecar after 60s ($_pfile)."
    echo "If this session was started by an older local-agents, relaunch it or use: local-watch.sh --list"
    exit 1
  fi
  printf 'engine health: port %s\n' "$_port"
  eval "$(_health_cmd "$_port")" &
  _hpid=$!
  # Fold in mutations when the transcript appears; keep health running either way.
  (
    for _j in $(seq 1 600); do
      if [ -s "$_tfile" ]; then
        _t=$(head -1 "$_tfile")
        if [ -n "$_t" ] && [ -f "$_t" ]; then
          printf '\n=== transcript now recorded: %s ===\n' "$_t"
          eval "$(_mut_cmd "$_t")"
          exit 0
        fi
      fi
      kill -0 "$_apid" 2>/dev/null || exit 0
      sleep 2
    done
  ) &
  _mpid=$!
  # Leave with the session: when the launcher exits, stop tailing.
  ( while kill -0 "$_apid" 2>/dev/null; do sleep 5; done
    printf '\n=== session pid %s exited — watcher stopping ===\n' "$_apid"
    kill "$_hpid" "$_mpid" 2>/dev/null ) &
  wait "$_hpid" 2>/dev/null
  exit 0
fi

# --open: stop printing commands for the user to paste and just start the watchers. One Terminal
# window per running session, so N concurrent sessions need no manual pairing of port to transcript.
if [ "$MODE" = "--open" ]; then
  _n=0
  while IFS="$(printf '\t')" read -r _pid _alias; do
    [ -n "${_pid:-}" ] || continue
    _cpid=$(pgrep -P "$_pid" 2>/dev/null | head -1)
    _tr=$(_transcript_for_launcher "$_pid" || true)
    # The port this session talks to is recorded by the launcher at startup; last line for this alias.
    _port=$(grep "alias=$_alias " "$HOME/.claude/logs/local-agents-sessions.log" 2>/dev/null \
            | tail -1 | grep -o "vllm_port=[0-9]*" | cut -d= -f2)
    [ -z "$_port" ] && _port="$LA_PORT_START"
    _cmd="echo '=== local-watch: $_alias (pid $_pid, port $_port) ==='; $(_health_cmd "$_port")"
    [ -n "$_tr" ] && _cmd="$_cmd & $(_mut_cmd "$_tr"); wait"
    # Spawn the watcher WITHOUT stealing focus AND without covering the session.
    #
    # USER-CONFIRMED STILL BROKEN 2026-09-21: "the watcher steals focus rather than opening
    # unfocused and it covers the session instead of opening off to the side or slightly
    # behind the main window." Two DISTINCT defects, and the previous attempt only aimed at
    # the first:
    #
    #  1. FOCUS. Dropping `activate` and restoring the remembered front window was the right
    #     idea, but `set frontmost of window` is accepted by Terminal and does not reliably
    #     raise it -- and "AppleScript accepted it" is not evidence it worked. `set index to 1`
    #     is the property that actually reorders windows, so do BOTH: index first (ordering),
    #     then frontmost (activation), each guarded independently so one failing still lets the
    #     other run.
    #  2. GEOMETRY. No focus trick can help if the new window lands on top of the session:
    #     Terminal places a new window at its default position, which is roughly where the
    #     session already is. So POSITION it explicitly -- offset down-right of the previous
    #     window so it sits visibly "off to the side / slightly behind" rather than covering
    #     it. Read the previous bounds first so the offset is relative to the real session
    #     window instead of a hardcoded screen coordinate.
    #
    # LA_WATCH_OFFSET_X / LA_WATCH_OFFSET_Y override the offset; LA_WATCH_NO_PLACE=1 disables
    # placement entirely for anyone who prefers Terminal's own window management.
    _off_x="${LA_WATCH_OFFSET_X:-60}"
    _off_y="${LA_WATCH_OFFSET_Y:-60}"
    _place=1
    [ "${LA_WATCH_NO_PLACE:-0}" = "1" ] && _place=0
    # K5a: the watcher window opens through the vendored spawn kit (lib/spawn/spawn.sh open —
    # surface auto, cwd realpath'd, pre-trust first). Under FA_NOTIFY_SINK (tests) the kit's
    # SPAWN_SINK fence records one line instead of opening anything.
    _fenced=0
    if [ -n "${FA_NOTIFY_SINK:-}" ]; then _fenced=1; export SPAWN_SINK="$FA_NOTIFY_SINK"; fi
    _cwd="$(cd -P "$PWD" && pwd)"
    _prev=""; _pb=""
    if [ "$_fenced" = 0 ] && [ "$_place" = 1 ]; then
      # Remember the SESSION window (front) before the watcher opens: the offset below is
      # computed from its bounds, and it is put back in front afterwards.
      _prev="$(osascript -e 'tell application "Terminal" to id of front window' 2>/dev/null || true)"
      _pb="$(osascript -e 'tell application "Terminal" to bounds of front window' 2>/dev/null || true)"
    fi
    "$BIN_DIR/../lib/spawn/spawn.sh" open --surface auto --cwd "$_cwd" \
      --title "watcher: $_alias (pid $_pid, port $_port)" -- /bin/sh -c "$_cmd"
    if [ "$_fenced" = 0 ] && [ "$_place" = 1 ] && [ -n "$_pb" ]; then
      # Move the watcher off the session (offset from the previous window's bounds, so the
      # two stay visibly separate on any screen) and put the session back in front.
      # `index` is what actually reorders; `frontmost` activates.
      osascript >/dev/null 2>&1 <<OSA
tell application "Terminal"
  try
    set _b to {$_pb}
    set _w to front window
    set bounds of _w to {(item 1 of _b) + $_off_x, (item 2 of _b) + $_off_y, (item 3 of _b) + $_off_x, (item 4 of _b) + $_off_y}
  end try
  try
    set index of window id $_prev to 1
  end try
  try
    set frontmost of window id $_prev to true
  end try
end tell
OSA
    fi
    _n=$((_n+1))
    if [ "$_fenced" = 1 ]; then
      echo "✓ (FA_NOTIFY_SINK set) watcher window recorded instead of opened for '$_alias'"
    else
      echo "✓ Opened a watcher window for '$_alias' (pid $_pid, port $_port)"
    fi
    if [ -n "$_tr" ]; then
      echo "    transcript: $_tr"
    else
      echo "    transcript: no sidecar yet — engine health only. The launcher writes"
      echo "      $LOGDIR/local-agents-session-$_pid.transcript once this session takes its first turn."
    fi
  done <<EOF
$(_launcher_sessions)
EOF
  if [ "$_n" -eq 0 ]; then
    echo "No running local session found (nothing to open)."
    echo "Start one with csl, then re-run: local-watch.sh --open"
  fi
  exit 0
fi

if [ "$MODE" = "list" ]; then
  echo "▶ Running local launcher sessions (launch-claude-agent.sh):"
  _found=0
  while IFS="$(printf '\t')" read -r _pid _alias; do
    [ -n "${_pid:-}" ] || continue
    _found=1
    # The launcher exec's/holds `claude` as a child; that child owns the transcript file handle.
    _cpid=$(pgrep -P "$_pid" 2>/dev/null | head -1)
    _tr=$(_transcript_for_launcher "$_pid" || true)
    echo "  • pid $_pid  alias=$_alias"
    if [ -n "$_tr" ]; then
      echo "      transcript (recorded by the launcher, not guessed): $_tr"
      echo "      $(_mut_cmd "$_tr")"
    else
      echo "      transcript: NOT RECORDED — no sidecar at"
      echo "        $LOGDIR/local-agents-session-$_pid.transcript"
      echo "      Either this session started before local-agents 0.9.0, or it has not taken its"
      echo "      first turn yet (the .jsonl is created on turn 1, not at startup)."
      _cands=$([ -n "$_cpid" ] && _transcript_candidates "$_cpid" || true)
      if [ -n "$_cands" ]; then
        echo "      CANDIDATES in this session's project dir (newest first) — unverified, pick by content:"
        printf '%s\n' "$_cands" | while IFS= read -r _c; do echo "        $_c"; done
      fi
    fi
  done <<EOF
$(_launcher_sessions)
EOF
  [ "$_found" -eq 0 ] && echo "  (none running — the sections below still work on past sessions)"
  echo
fi

if [ "$MODE" = "list" ] || [ "$MODE" = "--health" ]; then
  echo "▶ HEALTH — active local vllm servers (one monitor per port; safe for N concurrent sessions):"
  ports="$(_active_ports)"
  [ -z "$ports" ] && echo "  (no server on $LA_PORT_START-$LA_PORT_MAX)"
  for p in $ports; do
    echo "  • port $p  (serving: $(_model_on "$p" || echo '?'))"
    echo "      $(_health_cmd "$p")"
  done
  echo
fi

if [ "$MODE" = "list" ] || [ "$MODE" = "--mutations" ]; then
  echo "▶ MUTATIONS + THINKING — recent transcripts (newest first; for a RUNNING session prefer the"
  echo "  correlated path printed above, which is exact — these are for past or not-yet-started ones):"
  # shellcheck disable=SC2012
  ls -t "$PROJ"/*/*.jsonl 2>/dev/null | head -6 | while IFS= read -r t; do
    echo "  • $(basename "$t")   ($(date -r "$t" +%H:%M:%S 2>/dev/null))"
    echo "      $(_mut_cmd "$t")"
  done
  echo
  echo "▶ POST-HOC reasoning (chain-of-thought after the fact; --local-only = unsigned/local blocks):"
  echo "      $BIN_DIR/thinking-log.py --latest --local-only"
fi
