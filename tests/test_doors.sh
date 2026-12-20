#!/bin/sh
# test_doors.sh — every door at the no-CLT base floor must probe WORKS or REASON (never
# CRASH, never SILENT). Run: sh tests/test_doors.sh   (needs rtc's floor-sandbox.sh on PATH)
# The probe classifier (floor-sandbox.sh macos --probe):
#   WORKS  = exit 0 + non-empty stdout
#   REASON = non-zero + a stderr line naming a dependency or an install command
#   SILENT / CRASH = fail here.
#
# Door map (README "Requirements and floor"): every hooks.json command routes through
# `sh bin/fa-door --hook <entry>`; the Python CLI doors and the bash-4 launchers route
# through `sh bin/fa-door <entry>`; the mod (mods/session-identity) is engine-loaded and
# covered by the floor-story guard at the bottom.
set -u
HERE=$(cd "$(dirname "$0")" && pwd)
ROOT=$(cd "$HERE/.." && pwd)
SANDBOX=$(command -v floor-sandbox.sh 2>/dev/null || true)
fail=0
STEPS=$(mktemp)
T=$(mktemp -d)
trap 'rm -f "$STEPS"; rm -rf "$T"' EXIT
printf 'true\n' > "$STEPS"

if [ -z "$SANDBOX" ]; then
  echo 'FAIL floor-sandbox.sh not on PATH (put run-to-completion bin/ on PATH)' >&2
  exit 1
fi

probe() { # <name> <cmd>  — assert WORKS, or REASON carrying reason text
  name=$1; cmd=$2
  err=$(mktemp)
  out=$("$SANDBOX" macos "$STEPS" --probe "$cmd" 2>"$err" | tail -1)
  [ -n "$out" ] || out="no verdict — sandbox said: $(tail -1 "$err")"
  rm -f "$err"
  case $out in
    WORKS*) printf 'ok   %s: %s\n' "$name" "$out" ;;
    REASON*)
      case $out in
        *needs*|*install*|*run\ *) printf 'ok   %s: %s\n' "$name" "$out" ;;
        *) printf 'FAIL %s: REASON without reason text: %s\n' "$name" "$out"; fail=1 ;;
      esac ;;
    *) printf 'FAIL %s: %s\n' "$name" "$out"; fail=1 ;;
  esac
}

# ---- every hooks.json command, exactly as written (the spawn seam: the real command) ----
# one JSON payload on stdin, memguard guard armed so the door path runs
python3 - "$ROOT" <<'PY' > "$T/hook-cmds.txt"
import json, sys
root = sys.argv[1]
doc = json.load(open(root + "/hooks/hooks.json"))
for evs in doc["hooks"].values():
    for e in evs:
        for h in e.get("hooks", []):
            print(h["command"].replace("${CLAUDE_PLUGIN_ROOT}", root))
PY
n=0
while IFS= read -r cmd; do
  n=$((n+1))
  probe "hook[$n] ${cmd#*fa-door --hook }" \
    "LA_MEMGUARD_SESSION_ID=doors sh -c 'printf %s \"{\\\"session_id\\\":\\\"doors\\\"}\" | $cmd'"
done < "$T/hook-cmds.txt"
printf 'ok   %d hook commands probed\n' "$n"

# ---- the CLI door (Python family) and the bash-4 launcher family ----
probe cli-door "sh '$ROOT/bin/fa-door' '$ROOT/bin/free-agent-tool.py' --help"
# the hardware/OS detector (0.87.0 gap: it had a bash floor declared nowhere) — its --help
# must probe WORKS at the base floor and never run detection as a side effect
probe hw-detect "sh '$ROOT/bin/fa-door' '$ROOT/bin/la-hw-detect.sh' --help"
# bash-4 crashers: with only bash 3.2 offered, ONE reason naming the modern-bash route
for e in council-router.sh local-watch.sh lowkey; do
  probe "bash4-reason[$e]" \
    "DOOR_BASH_CANDIDATES=/bin sh '$ROOT/bin/fa-door' '$ROOT/bin/$e' --help"
done
# with a modern bash present the door re-execs: never the raw config-lib crash
if [ -x /opt/homebrew/bin/bash ]; then
  for e in council-router.sh local-watch.sh lowkey; do
    out=$("$SANDBOX" macos "$STEPS" --probe \
      "DOOR_BASH_CANDIDATES=/opt/homebrew/bin/bash sh '$ROOT/bin/fa-door' '$ROOT/bin/$e' --help" 2>/dev/null | tail -1)
    case $out in
      CRASH*) printf 'FAIL bash4-reexec[%s]: %s\n' "$e" "$out"; fail=1 ;;
      *) printf 'ok   bash4-reexec[%s]: %s\n' "$e" "$out" ;;
    esac
  done
fi

# ---- installed-route probes: via-symlink (readlink-less PATH), broken install, bare rel ----
ln -s "$ROOT/bin/fa-door" "$T/fa-door-link"
probe via-symlink "sh '$T/fa-door-link' '$ROOT/bin/free-agent-tool.py' --help"
mkdir -p "$T/broken"
cp "$ROOT/bin/fa-door" "$T/broken/fa-door"
probe broken-install "sh '$T/broken/fa-door' '$ROOT/bin/free-agent-tool.py' --help"
ln -s fa-door "$ROOT/bin/.t-fa-door-link"
out=$("$SANDBOX" macos "$STEPS" --probe "sh '$ROOT/bin/.t-fa-door-link' '$ROOT/bin/free-agent-tool.py' --help" 2>/dev/null | tail -1)
rm -f "$ROOT/bin/.t-fa-door-link"
case $out in
  REASON*Python*|WORKS*) printf 'ok   bare-rel-link: %s\n' "$out" ;;
  *) printf 'FAIL bare-rel-link: expected the Python reason, got: %s\n' "$out"; fail=1 ;;
esac

# ---- floor-story guard: an engine-loaded mod must not shell out to node directly ----
if grep -R -n -E "from 'node:|require\('node:|child_process" "$ROOT/mods" 2>/dev/null; then
  printf 'FAIL floor story: a mod module imports node/child_process directly\n'
  fail=1
else
  printf 'ok   floor-story: no node:/child_process import in mods/\n'
fi

if [ "$fail" -eq 0 ]; then
  echo 'all doors WORKS/REASON at the base floor'
fi
exit "$fail"