#!/usr/bin/env bash
# 0.68.0 Task 6: the fa-headless shim is discoverable where the routing block, the
# handover skill and the README speak — and stays that way. Greps the SHIPPED files by
# repo-relative path (never a copy — it must not test its own fixture).
#
# Usage: bash tests/test_headless_docs_scan.sh
set -u
HERE="$(cd "$(dirname "$0")" && pwd)"
ROOT="$(cd "$HERE/.." && pwd)"
passed=0; failed=0
check() {
  local ok=1 label
  if [ "$#" -eq 2 ]; then
    label="$2"; [ "$1" = "0" ] && ok=0
  else
    label="$4"
    if [ "$2" = "-eq" ]; then [ "$1" -eq "$3" ] && ok=0
    elif [ "$2" = "-le" ]; then [ "$1" -le "$3" ] && ok=0
    elif [ "$2" = "-ge" ]; then [ "$1" -ge "$3" ] && ok=0
    fi
  fi
  if [ "$ok" -eq 0 ]; then passed=$((passed + 1)); echo "  PASS: $label";
  else failed=$((failed + 1)); echo "  FAIL: $label"; fi
}
ck_grep() {
  if grep -q -- "$2" "$3" 2>/dev/null; then check 0 "$1"; else check 1 "$1 (pattern '$2' not in $3)"; fi
}

echo "== T6: routing block advertises fa-headless and keeps the raw form =="
block="$(sed -n '/fa:routing:begin/,/fa:routing:end/p' "$ROOT/skills/offload/SKILL.md")"
if printf '%s' "$block" | grep -q 'fa-headless'; then
  check 0 "fa-headless appears between the routing markers"
else
  check 1 "fa-headless appears between the routing markers"
fi
ck_grep "the raw -- -p --output-format json form stays documented" '-p --output-format json' "$ROOT/skills/offload/SKILL.md"
# M2: the EXECUTABLE command the routing block shows for free:session is fa-headless itself
# (a relabel that still shows only the raw launcher would send users around the run folder).
if printf '%s' "$block" | grep -q '`fa-headless remote <alias> --prompt-file'; then
  check 0 "the free:session command in the routing block is an fa-headless invocation"
else
  check 1 "the free:session command in the routing block is an fa-headless invocation"
fi
bytes="$(python3 -c "
import sys
sys.path.insert(0, '$ROOT/bin')
import offload_routing
print(len(offload_routing.routing_block('$ROOT').encode()))
")"
check "$bytes" -le 1500 "routing block is <= 1,500 bytes (got $bytes)"

echo "== T6: handover skill and shim --help say never-for-handovers =="
ck_grep "skills/free-session-handover/SKILL.md says never for handovers" 'never for handovers' \
  "$ROOT/skills/free-session-handover/SKILL.md"
bash "$ROOT/bin/fa-headless" --help > /tmp/fa068-docs-help.txt 2>&1
check "$?" -eq 0 "bash bin/fa-headless --help exits 0"
ck_grep "bin/fa-headless --help says never for handovers" 'never for handovers' /tmp/fa068-docs-help.txt

echo "== T6: README documents fa-headless =="
ck_grep "README.md contains fa-headless" 'fa-headless' "$ROOT/README.md"
ck_grep "README.md names the headless subsection" 'Headless free sessions' "$ROOT/README.md"

echo
echo "$passed passed, $failed failed"
[ "$failed" -eq 0 ]
