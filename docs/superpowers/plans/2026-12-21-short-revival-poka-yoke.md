# Short-Revival Poka-Yoke (B+A) Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:executing-plans to implement this plan task-by-task (native execution is the standing decision, 2026-11-05 — never offer the subagent-driven alternative). Steps use checkbox (`- [ ]`) syntax for tracking.

**Status:** in-progress
> **Lasting Plans:** when every task below is done, set the Status line to `completed` by running `lasting-plans complete "<this file>"` as the closing step.

**Goal:** An off-journal stand-down order between takeover lineage members can no longer silently strip the driver role: the successor is armed via its lineage inbox (B), and the message attempt is journaled (A).

**Architecture:** Reuse the recovered-branch machinery — `fa_lineage.deliver()` inbox plus the once-per-wall `.revival-classified` gate in `classify_turn` — for the short-revival branch of `hooks/superseded-notice.py`, and add one new PostToolUse hook (`hooks/lineage-message-log.py`) that appends a `messaged` event to the lineage journal when one member messages another.

**Tech Stack:** Python 3 stdlib only (house pattern), pytest + pytest-xdist, `hooks/hooks.json` (Claude Code hook config), the `fa-door` hook wrapper.

**Spec:** `docs/superpowers/specs/2026-12-21-short-revival-poka-yoke-design.md` (committed `f246479e`; approach B+A approved by the user 2026-12-21).

**Execution route:** native, in this session (free lane — zero cloud steps; the final QC review is a $0 out-of-family dispatch per the milestone-QC playbook).

**Playbooks applied** (`~/.claude/plans/_PLAYBOOKS/` grep matched 8 headers): `Playbook-milestone-qc-offload-test-proof.md` — MANDATORY: RED discriminant per behavior, independent $0 QC dispatch at Task 5, declared≠delivered check; `Playbook-portable-repos.md` — no machine-specific paths (CLAUDE_PLUGIN_ROOT + fa_capture resolver only); `polyglot-parallel-testing-fixture-tools-update.md` — full runs `pytest -n auto`; `Workflow — Feature Branches, Git Checkpoints, and Safe Work Preservation.md` — worktree, staged-by-path commits (already in force). Skipped, no scope match: autopilot-waypoint-cleanup-release (no release run inside this plan), classify-memory-index, seat-aware-pane-mod, split-monolithic-test-suites.

## Global Constraints

- Fail-open: every hook error path exits 0 and prints nothing (house pattern, `superseded-notice.py:22,465`).
- No machine-specific paths: hooks resolve `${CLAUDE_PLUGIN_ROOT}`; the takeover root only via `fa_capture.default_root()`.
- Journal events are single `os.write` lines ≤ MAX_LINE_BYTES 4000 B, ASCII JSON (`bin/fa_lineage.py:30,48`).
- Tests never leak the real key: scrub ANTHROPIC_* tokens, `FA_KEY_IDENTITY=0`, `FA_HOLD_SPAWN=0` (`tests/test_superseded_notice.py:30-38`).
- Version 0.92.0 → 0.93.0 (new hook + behavior change); every stated surface bumped (Task 4).
- All work in the worktree `~/ClaudeWorkspace/la-short-revival-poka-yoke` on `feat/short-revival-poka-yoke`; the canonical checkout and the installed plugin cache are never touched.

## Review Focus

1. SendMessage `to` may be a NAME, not a session id → the hook stays silent unless it resolves (exact or 8-hex prefix) to a lineage member. Test: T2 unresolvable-recipient.
2. A member messaging a NON-member → no journal event, exit 0. Test: T2 non-member-sender.
3. Garbage/empty stdin or missing `tool_input` → exit 0 silent, nothing written. Test: T2 garbage-stdin.
4. A huge message body (10 kB) → event still written, excerpt truncated to 80 chars, journal line < 4000 B, no ValueError. Test: T2 huge-message.
5. short_revival when the driver is this session, dead, or unknown → no deliver, no crash, no inbox file. Test: T1 no-live-driver.

## 🔒 Authority matrix

| Operation | Status | Gate / evidence |
|---|---|---|
| Read-only inspection | allowed now | source check |
| Edit files / run tests in the worktree | allowed now | clean tree at f246479e; staged-by-path commits |
| Commit on `feat/short-revival-poka-yoke` | allowed now | tests green + `git diff --cached --stat` reviewed |
| Push / merge / tag / release / plugin refresh | **STOP — user gate** | Task 5 asks ONE AskUserQuestion: ship mode (backup push / dev push / pre-release / full ship per the repo's rtc-ship), with the test receipts shown; then STOP for the answer |
| Paid subagents | none requested | — |
| Live services / process control | prohibited in-plan | hooks fire in real sessions only after the user's ship-mode choice (post-refresh dogfood) |

## 🤝 Delegated and parallel steps

| Step | Who | May touch | Rejoins | Checked | Fallback |
|---|---|---|---|---|---|
| Task 5 QC review | $0 free dispatch (role validator, `avoid_family: glm`) | read-only — design doc, plan, new tests, `git diff main...HEAD --stat` attached | findings folded as fixes (rerun) or recorded follow-ups | result envelope `model_used`/family + per-finding triage | executor self-reviews and labels the review "not independent" in Final delivery |

## 🛑 Phase 0 — forced preflight

**Strategy (three sentences):** This plan arms the takeover successor through the lineage inbox on short-revival and journals member-to-member SendMessage attempts, all inside the free-agents worktree on `feat/short-revival-poka-yoke`. The canonical checkout and installed plugin cache are read-only from here. Every behavior lands RED-first as a subprocess test against a temp takeover root, then GREEN, then a commit staged by path.

- [ ] 0.1 `git -C ~/ClaudeWorkspace/la-short-revival-poka-yoke status --porcelain` → EMPTY; `git log --oneline -1` → `f246479e` (the design doc).
- [ ] 0.2 Discover the runner: `ls .venv requirements*.txt pyproject.toml setup.py 2>/dev/null`. No `.venv` → create `python3 -m venv .venv` and install per what exists (`pip install -e . pytest pytest-xdist`, or the setup the repo's own docs name). Record the pytest binary used.
- [ ] 0.3 Baseline: `<pytest> -n auto -q tests/` → record pass/fail counts; pre-existing failures are recorded, not fixed. Suite must be understood before Task 1.
- [ ] 0.4 SendMessage tool_input contract: fields `to` and `message` (label: live/schema — this session's harness tool schema). The Task 2 fixture follows the schema as found.

**🧪 Receipt 0:** porcelain empty + HEAD `f246479e`; pytest binary path; baseline `N passed` line quoted verbatim.

---

### Task 1: B — arm the driver via the lineage inbox on short-revival

**Files:**
- Modify: `bin/fa_lineage.py` — add `source_revived_text(...)` near `standdown_text`:356; extend the no-hold kind set in `deliver`:~417
- Modify: `hooks/superseded-notice.py` — `classify_turn` short_revival branch :315-331
- Test: `tests/test_superseded_notice.py` (extend; reuse `env_for`/`run`/`notice`/`silent`)

**Interfaces:**
- Consumes: `fa_lineage.deliver(root, lineage_root: str, to_sid: str, kind: str, body: str) -> str` — writes `<root>/inbox/<to_sid>/<delta_id>.md` (0600), appends a `delta` journal event with `what: kind`, and spawns `takeover-hold.py --await-ack` for kinds NOT in the no-hold set; `fa_lineage.arm_command(sid: str) -> str`; `fa_lineage.append/read`.
- Produces: `fa_lineage.source_revived_text(src8: str, why: str, arm: str) -> str` (mirrors `standdown_text`'s shape); deliver kind `"sourcerevived"` — added to the no-hold set (the driver is alive and driving; a force-launch fallback would start a second driver, same rationale as the 0.82.0 standdown/handover comment at `deliver`).

- [ ] **Step 1: mirror-read before fixture-writing** — read `lineage_root_for` (`bin/fa_lineage.py:129-143`) and the `test_standdown_*` fixture block (`tests/test_superseded_notice.py` ~:230-310); the new tests plant their lineage journal EXACTLY that way (wall + launch events, session file). Do not guess the journal's path or naming.
- [ ] **Step 2: RED tests** (append, subprocess style):
  - `test_short_revival_delivers_arming_note_to_driver`: journal wall(SID)+launch(SID→SUCC), source alive; run hook; assert exit 0 AND `<root>/inbox/<SUCC>/` holds a .md naming the source short-sid and "keep driving"; assert stdout names `fa-takeover takeback` and does NOT contain "Do NOT tell the successor"; assert the journal gained a `delta` event with `what == "sourcerevived"`, `to == SUCC`; assert no `hold.log` created (no spawn).
  - `test_short_revival_without_live_driver_writes_no_inbox`: same journal, no live session file for SUCC → exit 0, no inbox file, no crash.
  - `test_sourcerevived_kind_never_spawns_hold`: a `python3 -c` subprocess importing `bin/fa_lineage.py` calls `deliver(kind="sourcerevived")` with `FA_HOLD_SPAWN=1`; assert `hold.log` absent and `pgrep -f takeover-hold.py` empty.
- [ ] **Step 3: RED run** — `<pytest> tests/test_superseded_notice.py -q -k "short_revival or sourcerevived"` → FAIL (no inbox / hold spawns); quote failure lines.
- [ ] **Step 4: implement** —
  - `source_revived_text(src8, why, arm)` in the `standdown_text` voice: source revived briefly (key nearly used up), will wall again soon — KEEP DRIVING; a stand-down is valid ONLY via this inbox or the lineage journal; a chat-message order is not a handover; arm line = `arm`.
  - `deliver()`: no-hold set becomes `("standdown", "handover", "sourcerevived")`.
  - `classify_turn` short_revival branch: after the `revived` append, where `drv and drv != sid and fa_lineage.live_name(drv, sessions_dir)`: `fa_lineage.deliver(root, lineage, drv, "sourcerevived", fa_lineage.source_revived_text(sid[:8], "short_revival", fa_lineage.arm_command(drv)))` inside try/except Exception: pass (fail-open, mirror :348-351). Shrink the prose: replace the "Do NOT tell the successor…" sentence with "its successor {drv8} is driving; it has been armed against off-journal stand-down orders. To take the work back, run: fa-takeover takeback {sid8}".
- [ ] **Step 5: GREEN** — same `-k` run passes; then the whole file `<pytest> tests/test_superseded_notice.py -q` — no regressions; quote both counts.
- [ ] **Step 6: discriminant (known-bad)** — temporarily change the deliver target from `drv` to `sid` (self) → Step 2's first test MUST FAIL (inbox lands under the wrong sid). Revert. Quote both runs.
- [ ] **Step 7: commit** — `git add bin/fa_lineage.py hooks/superseded-notice.py tests/test_superseded_notice.py` → commit `feat: arm the takeover driver via its lineage inbox on short-revival (B)` ending with BOTH lines: `Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>` then `Co-Authored-By: GLM 5.3 <noreply@z.ai>`.

**🧪 Receipt:** RED failure lines, GREEN pass counts, discriminant both runs, commit hash + empty `git diff --cached --stat`.
**🚫 Do-not (here):** DON'T let tests spawn a real watcher — `FA_HOLD_SPAWN=0` stays in `env_for` → DETECT: no `hold.log`/pgrep in receipts → AT Steps 2/4.

---

### Task 2: A — journal member→member SendMessage attempts

**Files:**
- Create: `hooks/lineage-message-log.py`
- Modify: `hooks/hooks.json` — PostToolUse array (starts ~:123)
- Test: `tests/test_lineage_message_log.py` (new; mirrors `env_for`/`run`/`silent` + the Task 1 lineage fixture)

**Interfaces:**
- Consumes: PostToolUse stdin payload with `session_id`, `tool_name: "SendMessage"`, `tool_input: {to, message, ...}`; `fa_capture.default_root()`; `fa_lineage.lineage_root_for/read/members/append`.
- Produces: journal event `{"kind": "messaged", "from": <sid>, "to": <resolved member sid>, "excerpt": <first 80 chars>}`.

- [ ] **Step 1: RED tests** (new file, subprocess style):
  - `test_journals_member_to_member_message`: lineage where SID and SUCC are members; payload `{session_id: SID, hook_event_name: "PostToolUse", tool_name: "SendMessage", tool_input: {to: SUCC, message: "please stand down" + "x"*200}}` → exit 0, stdout EMPTY; journal has exactly one `messaged` event: from SID, to SUCC, excerpt == first 80 chars, encoded line < 4000 B.
  - `test_unresolvable_recipient_is_silent`: `to: "some-agent-name"` → exit 0, no event.
  - `test_non_member_sender_is_silent`: sender not in members → no event.
  - `test_garbage_stdin_is_silent`: `not json` → exit 0, stdout empty, nothing written.
  - `test_huge_message_is_truncated_not_fatal`: 10_000-char message → event appended, excerpt 80 chars, line parses, len < 4000 B.
  - `test_registered_in_hooks_json` + `test_not_registered_in_portable`: mirror `test_superseded_notice.py:191-205` — a PostToolUse entry with matcher `"SendMessage"` running `fa-door --hook <CLAUDE_PLUGIN_ROOT>/hooks/lineage-message-log.py`; `portable/hooks/hooks.json` has NO such entry.
  - **Seam test** `test_fa_door_seam_delivers`: run the EXACT command hooks.json builds — `sh <repo>/bin/fa-door --hook <repo>/hooks/lineage-message-log.py` — with the member→member payload; assert exit 0 + the journal event (spawn-seam rule: wrapper + parser are part of the contract); assert wall time < 5 s (the registration's timeout).
- [ ] **Step 2: RED run** — quote failures (hook missing).
- [ ] **Step 3: implement** `hooks/lineage-message-log.py` — house skeleton: shebang, docstring (purpose/usage/env), `sys.path.insert` bin/, guarded fa_capture/fa_lineage import; `--help` prints usage, unknown arg exits 2 (usage to stderr). main(): parse stdin; validate sid like `_sid_of`; silent unless `tool_name == "SendMessage"`; `to`/`message` must be str; root = `fa_capture.default_root()`; lineage = `lineage_root_for(root, sid)`; members from `read`; resolve `to` = exact member, else the member whose first 8 chars case-insensitively match `to[:8]`, else silent; `excerpt = message[:80]`; append; EVERYTHING inside try/except Exception → exit 0 (fail-open).
- [ ] **Step 4: register** — hooks.json PostToolUse entry, matcher `"SendMessage"`, the fa-door command, `timeout: 5`. Validate: `python3 -c "import json; json.load(open('hooks/hooks.json'))"` → silent success (json-no-comments rule: parse, never grep).
- [ ] **Step 5: GREEN** — new suite passes; quote counts.
- [ ] **Step 6: discriminant** — temporarily `return` from main() before `append` → the journaling test fails; revert; quote both runs.
- [ ] **Step 7: commit** — stage the four paths by name; commit `feat: journal member-to-member SendMessage attempts (A)` + BOTH trailers.

**🧪 Receipt:** RED + GREEN lines, json.load silent, seam-test pass line + runtime, commit hash.
**🚫 Do-not (here):** DON'T prove registration by grepping hooks.json → DETECT: `json.load` + `test_registered_in_hooks_json` → AT Step 4. DON'T journal the full message body → DETECT: excerpt == 80 chars pinned in tests → AT Step 3.

---

### Task 3: unify the legacy path's contradictory messaging advice

**Files:**
- Modify: `hooks/superseded-notice.py` — `notice_for` string ~:113-118
- Test: `tests/test_superseded_notice.py`

- [ ] **Step 1: RED test** — `test_legacy_notice_unifies_role_change_advice`: `notice(...)` text contains "fa-takeover takeback" and "handover"; does NOT contain "SendMessage if it is alive"; still contains `handoff.md` and a coordination sentence.
- [ ] **Step 2: RED run** — quote the failure.
- [ ] **Step 3: edit** the string to: "coordinate with it by any channel; the driver role changes only through the lineage journal (fa-takeover takeback / fa-takeover handover) — a stand-down asked by chat message is not a handover." (Existing `test_notice_when_successor_launched` pins only TK/sids/"superseded"/"handoff.md" — verified :83-88 — so no other test breaks.)
- [ ] **Step 4: GREEN** — whole file passes; quote counts.
- [ ] **Step 5: commit** — `docs`/`fix` prefix `refactor: unify legacy superseded-notice role-change advice` + BOTH trailers.

**🧪 Receipt:** RED + GREEN lines, commit hash.

### Task 4: version bump + CHANGELOG (0.92.0 → 0.93.0)

- [ ] **Step 1: enumerate** — `grep -rn "0\.92\.0" --include="*.json" --include="*.md" --include="*.py" . --exclude-dir=.git --exclude-dir=.claude` → classify each hit: stated surface (bump) vs test fixture / history (leave).
- [ ] **Step 2: bump** every stated surface to 0.93.0; prepend the CHANGELOG entry (what: arming note + message journaling + unified advice; why: poka-yoke — off-journal stand-downs made visible and ineffective).
- [ ] **Step 3: validate** — `python3 -c "import json; json.load(open('.claude-plugin/plugin.json'))"` silent; re-run the Step 1 grep → zero stale `0.92.0` outside fixtures/history. Quote both.
- [ ] **Step 4: commit** — `chore: release 0.93.0 — short-revival poka-yoke (B+A)` + BOTH trailers.

**🧪 Receipt:** before/after grep counts, json.load silent, commit hash.

### Task 5: full suite, independent QC, ship gate

- [ ] **Step 1: full suite** — `<pytest> -n auto -q tests/` → all green (or only the Phase-0-recorded pre-existing failures); quote counts.
- [ ] **Step 2: QC dispatch** (milestone-QC playbook; delegated table) — attach the spec, this plan, the new/changed test files, and `git diff main...HEAD --stat`; the ONE question: "for each new test: does it prove that an off-journal stand-down cannot silently strip the driver role? Apply the declared≠delivered check and name the mutation that would slip through." Route: `python3 <free-agent-tool> {"role": "validator", "avoid_family": "glm", "files": [...], "prompt": ...}`.
- [ ] **Step 3: fold findings** — fix + rerun the affected tests, or record each as a follow-up waypoint; never silently drop one.
- [ ] **Step 4: SHIP GATE (STOP — user permission)** — AskUserQuestion: "All tasks done, suite green, QC folded (N findings). Which ship mode?" options: backup push / dev push / pre-release / full ship (per `rtc-ship.json`). Evidence shown: receipts list. Do NOT push/merge/tag/release/refresh the plugin before the answer.
- [ ] **Step 5: close** — run the chosen mode's ship loop, then `lasting-plans complete "docs/superpowers/plans/2026-12-21-short-revival-poka-yoke.md"`; set `**Status:** completed`.

**🧪 Receipt:** suite counts, dispatch envelope (`model_used`/family) + findings triage, the gate answer, `lasting-plans complete` output.

## 🧨 Adversarial review

- **Shortcut:** testing the hook by importing its functions → false success (the payload parser and fa-door wrapper never run) → harm: registered hook crashes on real payloads, invisible → rule: subprocess tests + the seam test feed the real command → DETECT: `test_fa_door_seam_delivers`.
- **Wrong checkout:** editing the canonical repo or plugin cache → harm: the user's live tooling changes silently → rule: worktree only → DETECT: `git -C ~/ClaudeWorkspace/free-agents status --porcelain` empty at Task 5.
- **hooks.json hand-edit breaks JSON** → every session using the plugin loses its hooks → rule: parse-validate after edit → DETECT: json.load receipt (T2 Step 4).
- **deliver() spawns a real watcher in tests** → stray processes / hold.log noise → rule: FA_HOLD_SPAWN=0 + the new no-hold kind → DETECT: hold.log absence assertions (T1).
- **Version surface missed** → installers read a stale version → rule: enumerate-by-grep, not memory → DETECT: post-bump grep (T4).
- **Secrets:** the `messaged` excerpt could carry a secret into the journal → accepted, documented: the journal is local 0600 state, same trust as handoff.md; excerpt capped at 80 chars. Reviewer eyes on it in QC.

## 🚫 Do-not list (inversion pass)

- **DON'T** edit `~/ClaudeWorkspace/free-agents` or the installed plugin cache → **INSTEAD** work only in the worktree → **DETECT** canonical `status --porcelain` empty at Task 5 → **AT** every task.
- **DON'T** `git add -A` / `git add .` → **INSTEAD** stage named paths → **DETECT** `git diff --cached --stat` reviewed before each commit → **AT** each commit step.
- **DON'T** verify hooks.json by grep → **INSTEAD** `json.load` + the registration test → **DETECT** parse receipt → **AT** T2 Step 4.
- **DON'T** trust a green suite never seen red → **INSTEAD** every task runs its RED step first, with a mutation discriminant → **DETECT** receipts show failing-then-passing runs → **AT** T1 Step 6, T2 Step 6.
- **DON'T** push/merge/tag before the ship-gate answer → **INSTEAD** ask once at Task 5 Step 4 and stop → **DETECT** the authority-matrix gate → **AT** T5.
- **False success (plan-level):** tests green + hooks registered, yet the arming note never reaches a real successor because the harness never fires the hook → **DETECT** the fa-door seam test now + the honest "not tested live" line below; live firing is verified only in the post-refresh dogfood of the chosen ship mode → **AT** T2, T5, Final.

## 🏁 Final review and delivery

What is implemented vs merely planned; which receipts ran; which tests did not (state "not tested live in a real harness session" explicitly until the ship-mode dogfood); is the canonical checkout untouched; were secrets/global systems touched; did the run stop at the authority boundary; did every Do-not DETECT run and, if one fired, was that phase stopped and fixed; which agent did the QC dispatch and how were its findings checked; was the delivered plan file reread before handover. Then `lasting-plans complete "<this file>"`.
