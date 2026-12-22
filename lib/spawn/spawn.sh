#!/bin/sh
# spawn.sh — the ONE spawn kit: detect the native surface and open a spawn there.
# run-to-completion lib/spawn (plan 2026-12-12-native-surface-spawning, Task K2); the binding
# interface is lib/spawn/CONTRACT.md §1 — result lines, exit codes, env vars. POSIX sh, bash
# 3.2 compatible on purpose (macOS /bin/sh and /bin/bash): no arrays, no [[ ]], no GNU-only
# flags. Paths resolve relative to this script's own location, never a hardcoded checkout.
#
# JSON is produced with python3 -c when python3 works; otherwise a minimal sh escaper
# (backslash, double quote, \n, \r, \t) — the sh fallback is the documented limit, the
# python3 path is exact for every byte. Same for URL encoding (the sh fallback encodes the
# ASCII reserved set; UTF-8 bytes pass through raw there).
set -u

case $0 in
  */*) KIT_DIR=${0%/*} ;;
  *)   KIT_DIR=. ;;
esac
if KIT_DIR=$(cd -P "$KIT_DIR" 2>/dev/null && pwd -P); then :; else
  printf '%s\n' "spawn.sh: cannot resolve my own directory from \$0=$0" >&2
  exit 2
fi
PRETRUST="$KIT_DIR/pretrust.py"

PY3=""
if command -v python3 >/dev/null 2>&1; then PY3=$(command -v python3); fi
# hc: SPAWN_HC_BIN, else PATH, else ~/.local/bin/hc (a launchd watcher's PATH lacks it), else plain `hc`
if [ -n "${SPAWN_HC_BIN:-}" ]; then HC_BIN=$SPAWN_HC_BIN
elif command -v hc >/dev/null 2>&1; then HC_BIN=hc
elif [ -x "${HOME:-/nonexistent}/.local/bin/hc" ]; then HC_BIN=$HOME/.local/bin/hc
else HC_BIN=hc; fi

usage() {
  cat <<'EOF'
spawn.sh — detect the native surface and open a spawn there (lib/spawn/CONTRACT.md §1)

Usage:
  spawn.sh detect
  spawn.sh open --surface auto|terminal|herdr|desktop --cwd DIR --title TEXT
                [--prompt-file FILE] [--model ID] [--unattended] [--space NAME]
                [--desktop-action start_session|set_session_model] -- ARGV...
  spawn.sh --help

detect prints exactly one word and exits 0:
  desktop   CLAUDE_CODE_ENTRYPOINT starts with claude-desktop
  herdr     HC_TERMINAL_ID set AND `$SPAWN_HC_BIN get <id> --json` confirms it live
  terminal  TERM_PROGRAM=Apple_Terminal, or stdin/stdout is a tty
  none      otherwise

open prints zero or more FELL_BACK <from> <to> <reason> lines, then exactly one final line:
  SPAWNED terminal <window-id>                  exit 0 (osascript do script returned an id)
  SPAWNED herdr <tab-id>                        exit 0 (hc run exit 0 and printed a tab id)
  SPAWNED desktop draft [pick=M] [dropped=F,F]  exit 0 (a claude:// DRAFT the user must send)
  DESKTOP_ACTION {"tool":...,"args":{...}}      exit 0 (agent turn inside Desktop, attended)
  FAILED <reason>                               exit 1 (nothing opened)
  usage error on stderr                         exit 2 (nothing run)

Environment:
  SPAWN_SINK=<file>   test fence: append one JSON line {"surface","argv","cwd","title","command"}
                      (command = the exact string handed to osascript / hc / open), open nothing,
                      print `SPAWNED <surface> sink` (desktop: `SPAWNED desktop draft sink …` with
                      the same pick=/dropped= fields) and exit 0. FELL_BACK lines and FAILED
                      outcomes are produced exactly as without the sink.
  SPAWN_HC_BIN        Herdr CLI path (default `hc`); set but not executable -> abort, exit 2
  SPAWN_NOTIFY=0      disables the user notice on fallbacks
  CLAUDE_CODE_ENTRYPOINT, HC_TERMINAL_ID, TERM_PROGRAM   read by detect
EOF
}

notify() {  # user notice on stderr unless SPAWN_NOTIFY=0
  [ "${SPAWN_NOTIFY:-1}" = "0" ] && return 0
  printf '%s\n' "spawn notice: $*" >&2
}

check_hc_bin() {
  if [ -n "${SPAWN_HC_BIN:-}" ] && [ ! -x "$SPAWN_HC_BIN" ]; then
    printf '%s\n' "spawn.sh: SPAWN_HC_BIN is set but not executable: $SPAWN_HC_BIN" >&2
    exit 2
  fi
}

sh_quote() {  # POSIX single-quote a string for a shell command line
  printf "'%s'" "$(printf '%s' "$1" | sed "s/'/'\\\\''/g")"
}

as_escape() {  # stdin -> escaped for an AppleScript "…" literal (run-in-terminal's rule)
  sed -e 's/\\/\\\\/g' -e 's/"/\\"/g'
}

json_escape() {  # JSON string CONTENT (no surrounding quotes)
  if [ -n "$PY3" ]; then
    "$PY3" -c 'import json,sys; sys.stdout.write(json.dumps(sys.argv[1], ensure_ascii=False)[1:-1])' "$1"
  else
    printf '%s' "$1" | sed -e ':a' -e 'N' -e '$!ba' \
      -e 's/\\/\\\\/g' -e 's/"/\\"/g' -e 's/\t/\\t/g' -e 's/\r/\\r/g' -e 's/\n/\\n/g'
  fi
}

url_encode() {  # percent-encode a claude:// query value (python3 path: quote(safe=""))
  if [ -n "$PY3" ]; then
    "$PY3" -c 'import sys, urllib.parse; sys.stdout.write(urllib.parse.quote(sys.argv[1], safe=""))' "$1"
  else
    # sh fallback: ASCII reserved set only, UTF-8 passes through raw (documented limit)
    printf '%s' "$1" | sed -e 's/%/%25/g' -e 's/ /%20/g' -e 's/"/%22/g' -e 's/#/%23/g' \
      -e 's/&/%26/g' -e 's/+/%2B/g' -e 's/?/%3F/g' -e 's/=/%3D/g' -e 's:/:%2F:g'
  fi
}

HC_SPACE=""
hc_verify() {  # hc_verify <id> — `$HC_BIN get <id> --json` answers state live; sets HC_SPACE
  _out=$("$HC_BIN" get "$1" --json 2>/dev/null) || return 1
  if [ -n "$PY3" ]; then
    _sp=$("$PY3" -c 'import json, sys
try:
    d = json.loads(sys.argv[1])
except Exception:
    sys.exit(1)
if not isinstance(d, dict) or d.get("state") != "live":
    sys.exit(1)
labels = d.get("labels") or {}
sp = labels.get("herdr.space")
print(sp if isinstance(sp, str) else "")' "$_out") || return 1
    HC_SPACE=$_sp
  else
    # sh fallback: tolerant grep/sed on the JSON (documented; the python3 path is strict)
    printf '%s' "$_out" | grep -q '"state"[ ]*:[ ]*"live"' || return 1
    HC_SPACE=$(printf '%s' "$_out" | sed -n 's/.*"herdr.space"[ ]*:[ ]*"\([^"]*\)".*/\1/p')
  fi
  return 0
}

herdr_state() {  # absent | down | up — is Herdr installed, and does its server answer (bounded 5 s)?
  if ! { [ -x "$HC_BIN" ] || command -v "$HC_BIN" >/dev/null 2>&1; }; then echo absent; return 0; fi
  ( "$HC_BIN" server status >/dev/null 2>&1 ) & _hp=$!
  _hi=0
  while kill -0 "$_hp" 2>/dev/null && [ "$_hi" -lt 50 ]; do sleep 0.1; _hi=$((_hi + 1)); done
  if kill -0 "$_hp" 2>/dev/null; then kill "$_hp" 2>/dev/null; echo down; return 0; fi
  if wait "$_hp" 2>/dev/null; then echo up; else echo down; fi
}

cmd_detect() {
  check_hc_bin
  case "${CLAUDE_CODE_ENTRYPOINT:-}" in
    claude-desktop*) echo desktop; return 0 ;;
  esac
  if [ -n "${HC_TERMINAL_ID:-}" ] && hc_verify "$HC_TERMINAL_ID"; then
    echo herdr; return 0
  fi
  if [ "${TERM_PROGRAM:-}" = Apple_Terminal ] || [ -t 0 ] || [ -t 1 ]; then
    echo terminal; return 0
  fi
  echo none
}

sink_line() {  # sink_line <surface> <command> — "$@" = effective argv; appends one JSON line
  _surf=$1; _cmd=$2; shift 2
  [ -n "${SPAWN_SINK:-}" ] || return 0
  if [ -n "$PY3" ]; then
    "$PY3" - "$SPAWN_SINK" "$_surf" "$CWD_R" "$TITLE" "$_cmd" -- "$@" <<'PY'
import json, sys
sink, surf, cwd, title, cmd = sys.argv[1:6]
argv = sys.argv[sys.argv.index("--") + 1:]
rec = {"surface": surf, "argv": argv, "cwd": cwd, "title": title, "command": cmd}
with open(sink, "a", encoding="utf-8") as f:
    f.write(json.dumps(rec, ensure_ascii=False) + "\n")
PY
    return $?
  fi
  _arr="["; _first=1
  for _a in "$@"; do
    if [ "$_first" -eq 1 ]; then _first=0; else _arr="$_arr,"; fi
    _arr="$_arr\"$(json_escape "$_a")\""
  done
  _arr="$_arr]"
  printf '{"surface":"%s","argv":%s,"cwd":"%s","title":"%s","command":"%s"}\n' \
    "$(json_escape "$_surf")" "$_arr" "$(json_escape "$CWD_R")" \
    "$(json_escape "$TITLE")" "$(json_escape "$_cmd")" >> "$SPAWN_SINK"
}

pretrust_step() {  # pretrust_step <realpath-cwd>; FELL_BACK/FAILED per --unattended (CONTRACT §1)
  _rc=0
  if [ -n "$PY3" ]; then
    "$PY3" "$PRETRUST" "$1" >/dev/null 2>&1 || _rc=$?
  else
    _rc=127
  fi
  case $_rc in
    0) return 0 ;;
    2) printf '%s\n' "FAILED pretrust usage"; exit 1 ;;  # a kit bug — never continue
    3) _why=not-possible ;;
    4) _why=write-failed ;;
    *) _why=python-unavailable ;;
  esac
  if [ "$UNATTENDED" = 1 ]; then
    printf '%s\n' "FAILED pretrust $_why"; exit 1
  fi
  printf '%s\n' "FELL_BACK pretrust none $_why"
  notify "pre-trust could not run ($_why) — continuing; answer the trust dialog if it appears"
}

build_inner() {  # build_inner — "$@" = effective argv; prints `cd <realpath> && <argv...>`
  _inner="cd $(sh_quote "$CWD_R")"
  _rest=""
  for _a in "$@"; do _rest="$_rest $(sh_quote "$_a")"; done
  _rest=${_rest# }
  [ -n "$_rest" ] && _inner="$_inner && $_rest"
  printf '%s' "$_inner"
}

term_app_for() {  # 2026-12-14: spawn in the parent's OWN terminal app — TERM_PROGRAM -> app
  case "${TERM_PROGRAM:-}" in
    Apple_Terminal)  printf 'Terminal\n' ;;
    iTerm.app)       printf 'iTerm2\n' ;;
    WezTerm|wezterm) printf 'wezterm\n' ;;
    *)               printf '\n' ;;
  esac
}

# 2026-12-16: a tty line buffer holds 1024 bytes (MAX_CANON on macOS). `do script` / `write text` hand the
# shell the WHOLE line before its line editor is up, so a longer line was cut mid-quote and never ran — the
# takeover window of session 135bfb18 hung with its 1061-byte launch line cut at byte 1024 (NOT_STARTED).
# A long command is written to a private script and only `. <script>` is typed (sourced, so the cd sticks).
SPAWN_LONG_CMD_BYTES=${SPAWN_LONG_CMD_BYTES:-700}

trampoline() {  # trampoline — rewrites _inner to the short line to TYPE when it is long; FAILED + exit 1 if it cannot
  _n=$(LC_ALL=C; printf '%s' "${#_inner}")   # builtin byte count: wc/tr are absent from a minimal PATH
  [ "$_n" -le "$SPAWN_LONG_CMD_BYTES" ] && return 0
  _tdir=${SPAWN_TRAMPOLINE_DIR:-${TMPDIR:-/tmp}}
  _tf=$(umask 077; mktemp "${_tdir%/}/spawn-cmd.XXXXXX" 2>/dev/null) && printf '%s\n' "$_inner" > "$_tf" \
    || { printf '%s\n' "FAILED terminal trampoline-unwritable"; exit 1; }
  _inner=". $(sh_quote "$_tf"); rm -f $(sh_quote "$_tf")"
}

open_terminal() {
  _inner=$(build_inner "$@")
  trampoline
  _esc=$(printf '%s' "$_inner" | as_escape)
  _app=$(term_app_for)
  if [ -z "$_app" ]; then
    if [ -n "${TERM_PROGRAM:-}" ]; then
      printf 'FELL_BACK terminal Terminal.app TERM_PROGRAM-%s-not-scriptable\n' "$TERM_PROGRAM"
      notify "TERM_PROGRAM=$TERM_PROGRAM has no spawn script — opening Terminal.app instead"
    fi
    _app=Terminal
  fi
  if [ "$_app" = wezterm ]; then
    _cmd="wezterm cli spawn --cwd $(sh_quote "$CWD_R") -- /bin/zsh -lic $(sh_quote "$_inner")"
    if [ -n "${SPAWN_SINK:-}" ]; then
      sink_line terminal "$_cmd" "$@" || { printf '%s\n' "FAILED sink-unwritable $SPAWN_SINK"; exit 1; }
      printf '%s\n' "SPAWNED terminal sink"; exit 0
    fi
    _pane=$(sh -c "$_cmd" 2>/dev/null)
    if [ -n "$_pane" ]; then printf '%s\n' "SPAWNED terminal $_pane"; exit 0; fi
    printf '%s\n' "FAILED terminal wezterm-cli-failed"; exit 1
  fi
  if [ "$_app" = iTerm2 ]; then
    _script="tell application \"iTerm2\"
  activate
  set w to (create window with default profile)
  tell current session of w
    write text \"$_esc\"
  end tell
  delay 0.3
  return id of w
end tell"
  else
    _script="tell application \"Terminal\"
  activate
  set t to do script \"$_esc\"
  delay 0.3
  return id of (first window whose tabs contains t)
end tell"
  fi
  if [ -n "${SPAWN_SINK:-}" ]; then
    sink_line terminal "$_script" "$@" || { printf '%s\n' "FAILED sink-unwritable $SPAWN_SINK"; exit 1; }
    printf '%s\n' "SPAWNED terminal sink"; exit 0
  fi
  _oerr=$(mktemp "${TMPDIR:-/tmp}/spawn-osa.XXXXXX")
  _wid=$(osascript -e "$_script" 2>"$_oerr")
  if [ -n "$_wid" ]; then rm -f "$_oerr"; printf '%s\n' "SPAWNED terminal $_wid"; exit 0; fi
  if grep -q -- '-1743' "$_oerr"; then   # a known, fixable Automation denial: name it and the fix
    rm -f "$_oerr"
    echo "spawn: macOS blocked control of Terminal.app (-1743): ${__CFBundleIdentifier:-the app running this command} is not allowed to control Terminal." >&2
    echo "  fix: System Settings > Privacy & Security > Automation: under that app, turn on Terminal, then run this again." >&2
    printf '%s\n' "FAILED terminal automation-denied"; exit 1
  fi
  # 1.19.3 hardening (free-agents 0.88.2 review dispatch): an empty stderr made this && line
  # return 1 — harmless under set -u today, a silent early-exit the day set -e or a
  # reposition turns it into the function's last statement. Explicit if, same behaviour.
  if [ -s "$_oerr" ]; then sed 's/^/spawn: osascript: /' "$_oerr" >&2; fi
  rm -f "$_oerr"
  printf '%s\n' "FAILED terminal osascript-failed"; exit 1
}

open_herdr() {
  _inner=$(build_inner "$@")
  _tab="tb$(date +%s)$$"
  _cmd="$HC_BIN run --bg --keep --no-parent --no-notify --label herdr.space=$(sh_quote "${HC_SPACE:-default}") --label herdr.tab=$(sh_quote "$_tab") --cwd $(sh_quote "$CWD_R") -- /bin/zsh -lic $(sh_quote "$_inner")"
  if [ -n "${SPAWN_SINK:-}" ]; then
    sink_line herdr "$_cmd" "$@" || { printf '%s\n' "FAILED sink-unwritable $SPAWN_SINK"; exit 1; }
    printf '%s\n' "SPAWNED herdr sink"; exit 0
  fi
  if _tid=$(sh -c "$_cmd" 2>/dev/null) && [ -n "$_tid" ]; then
    printf '%s\n' "SPAWNED herdr $_tid"; exit 0
  fi
  printf '%s\n' "FELL_BACK herdr terminal hc-run-failed"
  notify "hc run failed — opening a Terminal window instead"
  open_terminal "$@"
}

open_desktop() {
  # pick= names what the link cannot carry (UD-1: claude://code/new has no model parameter)
  _pick=""
  if [ -n "$MODEL" ]; then
    _pick=$MODEL
  else
    _prev=""
    for _a in "$@"; do
      [ "$_prev" = "--model" ] && _pick=$_a
      _prev=$_a
    done
  fi
  # dropped= names each ARGV flag the link cannot carry
  _dropped=""
  for _a in "$@"; do
    case $_a in
      -*) case ",$_dropped," in *",$_a,"*) ;; *) _dropped="${_dropped:+$_dropped,}$_a" ;; esac ;;
    esac
  done
  # DESKTOP_ACTION: only when the caller is an agent turn inside Desktop (attended)
  if [ -n "$DESKTOP_ACTION" ] && [ "$DETECTED" = desktop ] && [ "$UNATTENDED" = 0 ]; then
    if [ -n "$PY3" ]; then
      _args=$("$PY3" -c 'import json, sys
a = {"folder": sys.argv[1]}
if sys.argv[2]:
    a["prompt"] = sys.argv[2]
if sys.argv[3]:
    a["model"] = sys.argv[3]
sys.stdout.write(json.dumps(a, ensure_ascii=False))' "$CWD_R" "$PROMPT" "$_pick")
    else
      _args="{\"folder\":\"$(json_escape "$CWD_R")\""
      [ -n "$PROMPT" ] && _args="$_args,\"prompt\":\"$(json_escape "$PROMPT")\""
      [ -n "$_pick" ] && _args="$_args,\"model\":\"$(json_escape "$_pick")\""
      _args="$_args}"
    fi
    printf '%s\n' "DESKTOP_ACTION {\"tool\":\"$DESKTOP_ACTION\",\"args\":$_args}"
    exit 0
  fi
  if [ -n "$PROMPT" ]; then
    _len=$(printf '%s' "$PROMPT" | wc -c)
    case $_len in *" "*) _len=${_len##* } ;; esac
    if [ "$_len" -gt 262144 ]; then printf '%s\n' "FAILED prompt too long for desktop link"; exit 1; fi
  fi
  _url="claude://code/new"; _sep="?"
  if [ -n "$PROMPT" ]; then
    _url="$_url${_sep}q=$(url_encode "$PROMPT")"; _sep="&"
  fi
  _url="$_url${_sep}folder=$(url_encode "$CWD_R")"
  _suffix=""
  [ -n "$_pick" ] && _suffix=" pick=$_pick"
  [ -n "$_dropped" ] && _suffix="$_suffix dropped=$_dropped"
  if [ -n "${SPAWN_SINK:-}" ]; then
    sink_line desktop "$_url" "$@" || { printf '%s\n' "FAILED sink-unwritable $SPAWN_SINK"; exit 1; }
    printf '%s\n' "SPAWNED desktop draft sink$_suffix"; exit 0
  fi
  if open "$_url" 2>/dev/null; then
    printf '%s\n' "SPAWNED desktop draft$_suffix"
    [ -n "$_pick" ] && notify "the draft link carries no model — pick $_pick in the new session's picker"
    exit 0
  fi
  printf '%s\n' "FAILED desktop open-failed"; exit 1
}

cmd_open() {
  SURFACE=auto; CWD=""; TITLE=""; PROMPT_FILE=""; MODEL=""; UNATTENDED=0; DESKTOP_ACTION=""; SPACE=""
  while [ $# -gt 0 ]; do
    case $1 in
      --) shift; break ;;
      --surface)        [ $# -ge 2 ] || { printf '%s\n' "spawn.sh: --surface needs a value" >&2; exit 2; }; SURFACE=$2; shift 2 ;;
      --cwd)            [ $# -ge 2 ] || { printf '%s\n' "spawn.sh: --cwd needs a value" >&2; exit 2; }; CWD=$2; shift 2 ;;
      --title)          [ $# -ge 2 ] || { printf '%s\n' "spawn.sh: --title needs a value" >&2; exit 2; }; TITLE=$2; shift 2 ;;
      --prompt-file)    [ $# -ge 2 ] || { printf '%s\n' "spawn.sh: --prompt-file needs a value" >&2; exit 2; }; PROMPT_FILE=$2; shift 2 ;;
      --model)          [ $# -ge 2 ] || { printf '%s\n' "spawn.sh: --model needs a value" >&2; exit 2; }; MODEL=$2; shift 2 ;;
      --unattended)     UNATTENDED=1; shift ;;
      --space)          { [ $# -ge 2 ] && [ -n "$2" ] && case $2 in -*) false ;; esac; } || { printf '%s\n' "spawn.sh: --space needs a name (not empty, not starting with -)" >&2; exit 2; }; SPACE=$2; shift 2 ;;
      --desktop-action) [ $# -ge 2 ] || { printf '%s\n' "spawn.sh: --desktop-action needs a value" >&2; exit 2; }; DESKTOP_ACTION=$2; shift 2 ;;
      -h|--help) usage; exit 0 ;;
      *) printf '%s\n' "spawn.sh: unknown argument: $1" >&2; usage >&2; exit 2 ;;
    esac
  done
  case $SURFACE in auto|terminal|herdr|desktop) ;; *) printf '%s\n' "spawn.sh: bad --surface: $SURFACE" >&2; usage >&2; exit 2 ;; esac
  case $DESKTOP_ACTION in ""|start_session|set_session_model) ;; *) printf '%s\n' "spawn.sh: bad --desktop-action: $DESKTOP_ACTION" >&2; usage >&2; exit 2 ;; esac
  [ -n "$CWD" ]   || { printf '%s\n' "spawn.sh: --cwd is required" >&2; usage >&2; exit 2; }
  [ -n "$TITLE" ] || { printf '%s\n' "spawn.sh: --title is required" >&2; usage >&2; exit 2; }

  check_hc_bin

  # no GUI login session -> nothing opened, no second attempt
  [ "$(launchctl managername 2>/dev/null)" = "Aqua" ] || { printf '%s\n' "FAILED no GUI session"; exit 1; }

  # realpath the cwd first (/tmp/x -> /private/tmp/x); a missing dir fails closed
  if CWD_R=$(cd -P "$CWD" 2>/dev/null && pwd -P); then :; else
    printf '%s\n' "FAILED cwd-missing $CWD"; exit 1
  fi

  pretrust_step "$CWD_R"

  DETECTED=$(cmd_detect)
  PREFER=0
  case $SURFACE in
    auto) SURF=$DETECTED
          # user 2026-12-19: Herdr whenever it is installed — a Terminal or unknown parent no
          # longer implies a Terminal window (they pile up). A Desktop parent stays `desktop`:
          # the caller owns the in-place / draft rung.
          case $SURF in none|terminal) SURF=herdr; PREFER=1 ;; esac ;;
    *)   SURF=$SURFACE ;;
  esac
  if [ "$SURF" = herdr ]; then
    # No parent terminal id is needed: `hc run --no-parent` opens a tab on its own (probe P-H,
    # 2026-12-20, also from a launchd-like env -i). A live HC_TERMINAL_ID only lends its space.
    case $(herdr_state) in
      up)     [ -z "${HC_TERMINAL_ID:-}" ] || hc_verify "$HC_TERMINAL_ID" || :
              [ -z "$SPACE" ] || HC_SPACE=$SPACE ;;  # an explicit --space beats the parent's
      absent) [ "$PREFER" = 1 ] || { printf '%s\n' "FELL_BACK herdr terminal hc-not-installed"
                notify "herdr requested but hc is not installed — opening a Terminal window"; }
              SURF=terminal ;;
      *)      printf '%s\n' "FELL_BACK herdr terminal unreachable"
              notify "Herdr's server does not answer — opening a Terminal window instead"
              SURF=terminal ;;
    esac
  fi

  PROMPT=""
  if [ -n "$PROMPT_FILE" ]; then
    # sentinel keeps trailing newlines: $(cat f) alone strips them
    PROMPT=$(cat "$PROMPT_FILE" 2>/dev/null && printf x) || { printf '%s\n' "FAILED prompt-file-unreadable $PROMPT_FILE"; exit 1; }
    case $PROMPT in *x) PROMPT=${PROMPT%x} ;; *) PROMPT=$(cat "$PROMPT_FILE" 2>/dev/null);; esac
  fi

  # effective argv: terminal/herdr get --model (unless already present) and the prompt last
  if [ "$SURF" != desktop ]; then
    _hm=0
    for _a in "$@"; do [ "$_a" = "--model" ] && _hm=1; done
    if [ -n "$MODEL" ] && [ "$_hm" -eq 0 ]; then set -- "$@" --model "$MODEL"; fi
    if [ -n "$PROMPT" ]; then set -- "$@" "$PROMPT"; fi
  fi

  case $SURF in
    terminal) open_terminal "$@" ;;
    herdr)    open_herdr "$@" ;;
    desktop)  open_desktop "$@" ;;
  esac
}

case "${1:-}" in
  -h|--help) usage; exit 0 ;;
  detect) [ $# -eq 1 ] || { printf '%s\n' "spawn.sh: detect takes no arguments" >&2; usage >&2; exit 2; }
          cmd_detect; exit 0 ;;
  open) shift; cmd_open "$@" ;;
  "") usage >&2; exit 2 ;;
  *) printf '%s\n' "spawn.sh: unknown command: $1" >&2; usage >&2; exit 2 ;;
esac
