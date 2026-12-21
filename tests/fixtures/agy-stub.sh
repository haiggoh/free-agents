#!/bin/sh
# Test stub for the agy binary (Plan A Tasks 2-3). D1: tests never run the real agy.
# Records every run to $AGY_STUB_LOG (cwd, argv, dir contents), then behaves per env:
#   AGY_STUB_USAGE=not_eligible|hang   — usage-mode behaviour (default: the ready line)
#   AGY_STUB_SLEEP=N                   — dispatch mode sleeps N seconds first
# Default dispatch output: a SUCCESS envelope; a prompt containing ECHO-MARKER is echoed
# back as the response (byte-for-byte round-trip check).
log="${AGY_STUB_LOG:?AGY_STUB_LOG required}"
{
  echo "cwd=$PWD"
  for a in "$@"; do printf 'arg:%s\n' "$a"; done
  for f in ./*; do [ -e "$f" ] && echo "file:$f"; done
} >> "$log"
is_usage=0
for a in "$@"; do [ "$a" = "usage" ] && is_usage=1; done
if [ "$is_usage" = 1 ]; then
  case "${AGY_STUB_USAGE:-ready}" in
    not_eligible)
      printf 'Error: Eligibility check failed: Your current account is not eligible for Antigravity. Verify your account to continue.\n\nPlease verify your account in your browser to continue:\nhttps://accounts.google.com/v3/signin/continue?plt=SECRET123&continue=x\n' >&2
      exit 1 ;;
    hang)
      sleep 30
      exit 0 ;;
    *)
      printf 'Gemini Models\tWeekly Limit Remaining\t'"${AGY_STUB_PCT:-98}"'%%\t2026-12-28T00:01:03Z\n'
      exit 0 ;;
  esac
fi
if [ -n "${AGY_STUB_SLEEP:-}" ]; then sleep "$AGY_STUB_SLEEP"; fi
exec python3 - "$@" <<'PYEOF'
import json
import sys

args = sys.argv[1:]
prompt = next((a[len("--print="):] for a in args if a.startswith("--print=")), "")
resp = prompt if "ECHO-MARKER" in prompt else "stub ok answer"
print(json.dumps({"status": "SUCCESS", "response": resp}))
PYEOF
