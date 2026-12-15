# shellcheck shell=sh  # a sourced POSIX sh library — no shebang by design
# lib/door/door.sh — the shared POSIX "door" helpers for plugin doors (hooks, bin/* commands,
# menus) that must work on an UNTOUCHED Mac: /bin/sh, /bin/bash 3.2 and dash, and NO python3
# without the Command Line Tools (/usr/bin/python3 is then only Apple's installer shim — run it
# and it opens a dialog). A door either works or prints ONE stderr reason naming a root-free way
# to get what is missing. Vendored copies carry their checksums in lib/door/door-kit.json
# (written by bin/door-kit vendor, verified by bin/door-kit check).
#
# Source this file, then call the helpers. Plain POSIX sh throughout: no [[, no arrays, no
# local — helper variables carry a _dp_/_dv_/_do_/_de_ prefix so they do not clobber callers
# (POSIX sh has no function-local scope).
#
# Env knobs:
#   DOOR_PROG        program name for reason lines            (default: door)
#   DOOR_INTERACTIVE text naming the interactive setup step   (default: the setup command)
#   DOOR_PYTHON      explicit python3 override; SET-but-invalid exits 2 naming the variable
#   DOOR_SHIM_PYTHON the Apple installer-shim path to exclude (default: /usr/bin/python3)
#   DOOR_SESSION     session key for door_once markers        (default: $PPID)
#   DOOR_ASSUME_TTY  TEST-ONLY: "1" makes door_is_tty report a tty. Never set in a real door.

door_is_tty() {  # 0 only when stdin AND stderr are terminals (or DOOR_ASSUME_TTY=1, tests only)
  [ "${DOOR_ASSUME_TTY:-}" = "1" ] && return 0
  [ -t 0 ] && [ -t 2 ]
}

door_version_ge() {  # door_version_ge <have> <need> — numeric dot-separated compare, so
                     # 3.10 > 3.9; a missing field counts as 0; non-numeric tails are cut
  _dv_have=$1 _dv_need=$2
  while [ -n "$_dv_have" ] || [ -n "$_dv_need" ]; do
    _dv_a=${_dv_have%%.*} _dv_b=${_dv_need%%.*}
    case $_dv_have in *.*) _dv_have=${_dv_have#*.} ;; *) _dv_have= ;; esac
    case $_dv_need in *.*) _dv_need=${_dv_need#*.} ;; *) _dv_need= ;; esac
    _dv_a=${_dv_a%%[!0-9]*} _dv_b=${_dv_b%%[!0-9]*}
    _dv_a=${_dv_a:-0} _dv_b=${_dv_b:-0}
    if [ "$_dv_a" -gt "$_dv_b" ]; then return 0; fi
    if [ "$_dv_a" -lt "$_dv_b" ]; then return 1; fi
  done
  return 0
}

_door_python_ok() {  # _door_python_ok <candidate> <min> — 0 when <candidate> runs, reports a
                     # version, and that version is >= <min>; sets _dp_ver to what it printed
  _dp_ver=$("$1" -c 'import sys;print("%d.%d.%d"%sys.version_info[:3])' 2>/dev/null) || return 1
  case $_dp_ver in
    [0-9]*.[0-9]*) ;;
    *) return 1 ;;
  esac
  door_version_ge "$_dp_ver" "$2"
}

door_need_python() {  # door_need_python <MIN> — print the path of a python3 >= MIN, return 0;
                      # return 1 (ONE stderr reason) when none, 2 when DOOR_PYTHON is set but
                      # not an executable Python >= MIN (an explicit override never falls back)
  _dp_min=${1:?door_need_python: MIN is required, e.g. 3.9}
  _dp_prog=${DOOR_PROG:-door}
  _dp_interactive=${DOOR_INTERACTIVE:-the setup command}
  _dp_shim=${DOOR_SHIM_PYTHON:-/usr/bin/python3}

  if [ -n "${DOOR_PYTHON+x}" ]; then
    if _door_python_ok "$DOOR_PYTHON" "$_dp_min"; then
      printf '%s\n' "$DOOR_PYTHON"
      return 0
    fi
    # The reason token (`needs python:`) is what floor-sandbox's classifier matches: a
    # failure without it reads CRASH, never REASON.
    printf '%s\n' \
      "$_dp_prog: needs python: DOOR_PYTHON is set to '$DOOR_PYTHON' but it is not an executable Python >= $_dp_min — unset DOOR_PYTHON or point it at a real python3" >&2
    return 2
  fi

  # On a Mac without the Command Line Tools, /usr/bin/python3 is Apple's installer shim: it
  # must never even be executed (it opens a dialog), so it is excluded from every search
  # unless xcode-select -p says a developer directory exists. Where xcode-select does not
  # exist at all (Linux, ...), /usr/bin/python3 is just a normal python — nothing to exclude.
  if command -v xcode-select >/dev/null 2>&1; then
    if xcode-select -p >/dev/null 2>&1; then _dp_shim_ok=1; else _dp_shim_ok=; fi
  else
    _dp_shim_ok=1
  fi

  _dp_saved_ifs=$IFS
  IFS=:
  # shellcheck disable=SC2086  # intentional: PATH is a colon list and IFS is ':' right here
  set -- $PATH
  IFS=$_dp_saved_ifs
  for _dp_dir in "$@"; do
    [ -n "$_dp_dir" ] || continue
    _dp_cand=$_dp_dir/python3
    if [ -x "$_dp_cand" ] && { [ -n "$_dp_shim_ok" ] || [ "$_dp_cand" != "$_dp_shim" ]; }; then
      if _door_python_ok "$_dp_cand" "$_dp_min"; then
        printf '%s\n' "$_dp_cand"
        return 0
      fi
    fi
  done

  if [ -n "$_dp_shim_ok" ] && [ -x "$_dp_shim" ] && _door_python_ok "$_dp_shim" "$_dp_min"; then
    printf '%s\n' "$_dp_shim"
    return 0
  fi

  printf '%s\n' \
    "$_dp_prog: needs python: Python >= $_dp_min — install the Command Line Tools (xcode-select --install) or run $_dp_interactive to fetch one without admin rights" >&2
  return 1
}

door_once() {  # door_once <KEY> <MESSAGE> — print MESSAGE to stderr ONCE per KEY per session;
               # KEY must be marker-filename-safe (no /). The session key defaults to $PPID,
               # which the OS recycles, so the marker records its write epoch and a marker
               # older than DOOR_ONCE_TTL (default 14400 s) is STALE — a notice a dead
               # session's recycled PID left behind must not silence a live one forever.
               # An empty/unreadable marker (the pre-fix shape) is also stale. Best-effort
               # under concurrency.
  _do_key=$1 _do_msg=$2
  _do_dir=${TMPDIR:-/tmp}/door-once-${DOOR_SESSION:-$PPID}
  _do_mark=$_do_dir/$_do_key
  _do_ttl=${DOOR_ONCE_TTL:-14400}
  if [ -e "$_do_mark" ]; then
    _do_when=$(head -n 1 "$_do_mark" 2>/dev/null)
    case $_do_when in
      ''|*[!0-9]*) ;;  # empty or non-epoch: stale (the old marker shape) — fall through
      *)
        _do_age=$(( $(date +%s) - _do_when ))
        [ "$_do_age" -lt "$_do_ttl" ] && return 0
        ;;
    esac
  fi
  printf '%s\n' "$_do_msg" >&2
  mkdir -p "$_do_dir" 2>/dev/null
  date +%s > "$_do_mark" 2>/dev/null
  return 0
}

door_exec() {  # door_exec <DIR> <CMD> [ARGS…] — run CMD with DIR first on PATH (never touches
               # the caller's PATH: the exec'd process gets it, this shell does not)
  _de_dir=$1
  shift
  PATH="$_de_dir:$PATH" exec "$@"
}

door_chase() {  # door_chase <PATH> — print PATH with every symlink resolved. THE shared
                # implementation every door wrapper uses (a hand-rolled copy per door is how
                # the readlink-only bug shipped): readlink when it is on PATH, else a
                # pure-builtin parse of `ls -l` (ls lives in /bin, so it is floor-available).
                # A bare or relative target joins the LINK'S OWN directory — never the
                # caller's cwd, which silently resolves to the wrong repo. Hop-capped at 10
                # against symlink cycles; the last hop is returned as-is.
  _dc_path=$1
  _dc_hops=0
  while [ -L "$_dc_path" ] && [ "$_dc_hops" -lt 10 ]; do
    _dc_hops=$((_dc_hops+1))
    case $_dc_path in */*) _dc_dir=${_dc_path%/*} ;; *) _dc_dir=. ;; esac
    if command -v readlink >/dev/null 2>&1; then
      _dc_link=$(readlink "$_dc_path" 2>/dev/null) || break
    else
      _dc_out=$(ls -l "$_dc_path" 2>/dev/null) || break
      case $_dc_out in
        *" -> "*) _dc_link=${_dc_out##* -> } ;;
        *) break ;;
      esac
    fi
    case $_dc_link in
      /*) _dc_path=$_dc_link ;;
      *)  _dc_path=$_dc_dir/$_dc_link ;;
    esac
  done
  printf '%s\n' "$_dc_path"
}

door_root() {  # door_root <SELF> — print the repo root for a door wrapper: chase SELF's
               # symlinks, take its directory's parent. On an incomplete install print ONE
               # `needs door-kit:` reason to stderr and return 1, so a partial vendor or a
               # broken symlink degrades to REASON instead of sourcing a half-kit and
               # crashing. Guarded on BOTH kit files. The reason's token matches
               # floor-sandbox's classifier (`needs <token>:`), never CRASH.
  _dr_self=$(door_chase "$1")
  case $_dr_self in */*) _dr_dir=${_dr_self%/*} ;; *) _dr_dir=. ;; esac
  _dr_root=
  if _dr_up=$(cd "$_dr_dir/.." 2>/dev/null && pwd); then _dr_root=$_dr_up; fi
  # an unresolvable or half-installed root is ONE printed reason, never a blank
  if [ -z "$_dr_root" ] || [ ! -f "$_dr_root/lib/door/door.sh" ] || [ ! -f "$_dr_root/lib/door/door-uv.sh" ]; then
    printf '%s\n' "${DOOR_PROG:-door}: needs door-kit: ${_dr_root:-$1}/lib/door is missing or incomplete (install or symlink broken); reinstall the plugin, or run the door from the repo checkout" >&2
    return 1
  fi
  printf '%s\n' "$_dr_root"
}
