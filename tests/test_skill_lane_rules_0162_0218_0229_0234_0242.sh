#!/usr/bin/env bash
# Skill-text pins for obs 0162/0218/0229/0234/0242 (fix-wave leftovers 2026-12-11):
# the lane rules must be present AND reachable in the SKILL.md / references the skill loads.
set -uo pipefail
HERE="$(cd -P "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
ROOT="$HERE/.."
PASS=0; FAIL=0
check() { if [ "$1" -eq 0 ]; then PASS=$((PASS + 1)); printf 'PASS  %s\n' "$2"; else FAIL=$((FAIL + 1)); printf 'FAIL  %s\n' "$2"; fi; }

OFF="$ROOT/skills/offload/SKILL.md"
VDW="$ROOT/skills/verify-delegated-work/SKILL.md"
BRIEF="$ROOT/skills/brief-the-delegate/SKILL.md"
HAND="$ROOT/skills/free-session-handover/SKILL.md"
OPS="$ROOT/skills/free-session-handover/references/operational-notes.md"

# 0242.1: offload lists the dispatch roles and refuses others
grep -q 'operator/reasoner/validator/utility' "$OFF"; check $? "0242: offload lists the four dispatch roles"
grep -qi 'refused' "$OFF"; check $? "0242: offload says an unknown role is refused loudly"
# 0242.2: gemini dispatch-only marker
grep -q 'headless session (obs 0242)' "$OFF"; check $? "0242: gemini-3.8-flash marked dispatch-only for sessions"
# 0162: default lane order = roster ∩ role ∩ live, printed before first attempt
grep -q 'roster order ∩ role ∩ live' "$OFF"; check $? "0162: default lanes = roster ∩ role ∩ live availability"
grep -q 'printed before the first attempt' "$OFF"; check $? "0162: resolved order printed before first attempt"
grep -q 'never role-filtered' "$OFF"; check $? "0162: explicit lanes pin is never role-filtered"
# 0234: QC lane from policy, latency only sizes timeouts
grep -q 'Pick the reviewer lane from the QC policy, never from probe latency' "$VDW"; check $? "0234: verify-delegated-work names the QC-policy-first rule"
grep -q "machine's" "$VDW" && grep -q 'tighter only with an explicit flag' "$VDW"; check $? "0234: cap defaults to the machine tier, tighter only via flag"
# 0229: extract, don't retype; count before launch
grep -q 'by extraction, never retyping' "$BRIEF"; check $? "0229: brief built by extraction, never retyping"
grep -q 'count the task headings' "$BRIEF"; check $? "0229: heading count checked before launch"
grep -q 'mechanical extractor plus a classifying dispatch' "$BRIEF"; check $? "0229: big inputs split into extractor + classifying dispatch"
# 0218: peer splits verified on disk first
grep -q 'verify the writer on disk first' "$OPS"; check $? "0218: peer-split rule lives in operational-notes"
grep -q 'git worktree list' "$OPS" && grep -q 'branch log' "$OPS"; check $? "0218: disk verification = sessions + worktrees + branch log + plan"
grep -q '§Peer splits, §New key (0218 0242)' "$HAND"; check $? "0218/0242: SKILL.md points at the new operational-notes sections"
# 0242.4: new-key mode + no-Skill brief line
grep -q -- '--select-key --resume' "$OPS"; check $? "0242: new-key mode launches with --select-key --resume"
grep -q 'Do NOT invoke any Skill' "$OPS"; check $? "0242: default brief gains the no-Skill line for Mistral/GLM sessions"

printf '\n%d passed, %d failed\n' "$PASS" "$FAIL"
[ "$FAIL" -eq 0 ]
