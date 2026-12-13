#!/usr/bin/env bash
# Skill-text pins for obs 0134 (builder check on the executor's model) + the 0.82.2 QC
# finding-1 fix: the PREFERRED launch command must carry the caller-chosen --session-id
# (the sudo-in-terminal fallback already did; the preferred line omitted it), and the
# builder-check pointer must exist in SKILL.md with its recipe in operational-notes.md.
set -uo pipefail
HERE="$(cd -P "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
ROOT="$HERE/.."
PASS=0; FAIL=0
check() { if [ "$1" -eq 0 ]; then PASS=$((PASS + 1)); printf 'PASS  %s\n' "$2"; else FAIL=$((FAIL + 1)); printf 'FAIL  %s\n' "$2"; fi; }

HAND="$ROOT/skills/free-session-handover/SKILL.md"
OPS="$ROOT/skills/free-session-handover/references/operational-notes.md"

# 0134: the builder-check pointer exists, is cheap + fail-open, and points at its recipe
grep -q 'builder check once before launch' "$HAND"; check $? "0134: SKILL.md carries the builder-check pointer"
grep -q 'budget-capped' "$HAND" && grep -q 'fail-open' "$HAND"; check $? "0134: pointer names budget-capped + fail-open"
grep -q 'obs 0134' "$HAND"; check $? "0134: pointer cites the observation"
grep -qF '§Builder check' "$HAND"; check $? "0134: SKILL.md points at the operational-notes recipe"
grep -q 'Questions-only' "$OPS" && grep -qi 'fail-open' "$OPS"; check $? "0134: recipe in operational-notes (questions-only, fail-open)"
grep -q 'free-agent-tool.py' "$OPS"; check $? "0134: recipe uses the stateless dispatch tool"
grep -q "successor's own model" "$OPS"; check $? "0134: recipe aims the probe at the successor's model"

# 0.82.2 QC finding 1: the PREFERRED launch command carries the chosen session id
grep -qF -- '-- --session-id $sid`** (0.50.8)' "$HAND"; check $? "QC: preferred launch command ends with -- --session-id \$sid"

printf '\n%d passed, %d failed\n' "$PASS" "$FAIL"
[ "$FAIL" -eq 0 ]
