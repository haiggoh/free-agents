#!/bin/bash
# shellcheck disable=SC2012  # ls -t is the portable newest-file pick here; BSD find has no -t and GNU's differs
# tournament-reruns.sh — re-run ONLY the `truncated` tasks of every Task 6 entry with a bigger token budget, then merge.
# Usage: tournament-reruns.sh [OUT_DIR]      (-h/--help prints this)
# Env: WT (worktree; default: this script's own repo, i.e. its parent directory), PORT (scratch port, default 8021),
#      MAXTOK (default 49152), TIMEOUT (default 3600).
# For each OUT_DIR/part-<alias>.json that has truncated tasks: runs tournament-dispatch.py --only <alias> --suite
# --tasks <ids> --rerun-max-tokens $MAXTOK --rerun-timeout $TIMEOUT, then copies the written row to
# rerun-<alias>.json ONLY when the row really belongs to that alias, and writes merged-<alias>.json (originals kept
# per task under `rerun.original`). Idempotency keys on the DELIVERABLE (merged-<alias>.json), so a failed merge
# retries on the next run instead of silently dropping the alias. Waits first until no other
# tournament-dispatch.py is running (one scratch port, one model in RAM). Log: OUT_DIR/task6-reruns.log
case "${1:-}" in -h|--help) sed -n '2,11p' "$0" | sed 's/^# \{0,1\}//'; exit 0 ;; esac
# shellcheck disable=SC2012  # ls -t is portable here; BSD find has no -t, GNU find's differs
unset CDPATH 2>/dev/null
HERE="$(dirname -- "${BASH_SOURCE[0]:-$0}")"
if [ -z "${WT:-}" ]; then WT="$(cd -- "$HERE/.." && pwd)"; fi
PORT=${PORT:-8021}; MAXTOK=${MAXTOK:-49152}; TIMEOUT=${TIMEOUT:-3600}
OUT=${1:-$HOME/.claude/logs/tournament-qwen-2026-12}; LOG=$OUT/task6-reruns.log
cd "$WT" || exit 2
while pgrep -f "bin/tournament-dispatch.py" >/dev/null; do sleep 30; done
for f in "$OUT"/part-*.json; do
  a=$(python3 -c "import json,sys;print(json.load(open(sys.argv[1]))[0]['alias'])" "$f") || continue
  [ -e "$OUT/merged-$a.json" ] && { echo "skip $a (done)" >> "$LOG"; continue; }
  ids=$(python3 -c "
import json,sys
r=json.load(open(sys.argv[1]))[0]
print(','.join(t['id'] for t in (r.get('suite') or {}).get('tasks',[]) if t['status']=='truncated'))" "$f")
  [ -n "$ids" ] || continue
  echo "== $a: $ids (budget $MAXTOK tok / ${TIMEOUT}s) $(date '+%F %T')" >> "$LOG"
  PREV=$(ls -t "$HOME"/.claude/logs/tournament-*-suite/results.json 2>/dev/null | head -1)
  [ -n "$PREV" ] && rm -f "$PREV"   # this alias's row must not be mistaken for the previous alias's output
  ./bin/tournament-dispatch.py --only "$a" --suite --include-large --scratch-port "$PORT" --tasks "$ids" \
      --rerun-max-tokens "$MAXTOK" --rerun-timeout "$TIMEOUT" >> "$LOG" 2>&1
  echo "EXIT:$? ($a)" >> "$LOG"
  RES=$(ls -t "$HOME"/.claude/logs/tournament-*-suite/results.json 2>/dev/null | head -1)
  A2=$(python3 -c "import json,sys;print(json.load(open(sys.argv[1]))[0].get('alias',''))" "$RES" 2>/dev/null)
  if [ -z "$RES" ] || [ ! -s "$RES" ] || [ "$A2" != "$a" ]; then
    echo "NO-MATCHING-RESULT for $a (RES=${RES:-no-file} alias=${A2:-none})" >> "$LOG"; continue
  fi
  cp "$RES" "$OUT/rerun-$a.json" && ./bin/tournament_merge.py --base "$f" --rerun "$OUT/rerun-$a.json" --out "$OUT/merged-$a.json" >> "$LOG" 2>&1
  echo "MERGE:$? ($a)" >> "$LOG"
done
echo "RERUNS-DONE $(date '+%F %T')" >> "$LOG"