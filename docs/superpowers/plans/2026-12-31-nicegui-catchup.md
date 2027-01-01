# NiceGUI frontend catch-up (merge main + CSL parity audit) Implementation Plan

**Status:** completed

> **Lasting Plans:** when every task below is done, set the Status line to `completed` by running `lasting-plans complete "docs/superpowers/plans/2026-12-31-nicegui-catchup.md"` as the closing step.

> **For agentic workers:** REQUIRED SUB-SKILL: superpowers:executing-plans (native: you drive every task yourself, one whole-branch review at the end). Steps use checkbox (`- [ ]`) syntax.

**Goal:** Bring `feat/nicegui-frontend` up to current `origin/main` without losing a single main fix, then measure and report exactly where the GUI still falls short of csl, so the user can decide what to close before it ships.

**Architecture:** Integration branch `feat/nicegui-catchup` (cut from `origin/feat/nicegui-frontend` @ `1835d4ff`) takes `origin/main` by MERGE. Conflict rule: csl behaviour = main wins; the GUI extraction structure (`bin/picker_core.py`, `bin/fa_gui/`) = branch wins; main's later edits to code the branch MOVED into the shared core are ported into `bin/picker_core.py`. Main's own test suite on the merged tree is the proof that main's fixes survived; the branch's csl-parity crawler (`tests/test_gui_parity_crawl.py`) is the parity instrument.

**Tech Stack:** Python 3.9+ (floor), NiceGUI + pywebview (GUI), Playwright/Chromium (browser tests), Textual (csl), bash 3.2-compatible shell.

**Spec:** `docs/superpowers/plans/2026-11-03-nicegui-frontend-and-thin-app.md` (original design) and `docs/gui/PARITY-csl.md` (parity definition), both on this branch. User requirement (2026-12-30, verbatim): "nicegui-frontend will need some very careful updating to resolve merge conflicts. I also think it's not fully on par with CSL just yet".

**Playbooks applied** (`ls ~/.claude/plans/_PLAYBOOKS/` + header grep for merge/branch/qc/portable/gui, 3 hits):
- `~/.claude/plans/_PLAYBOOKS/Playbook-milestone-qc-offload-test-proof.md` — mandatory: out-of-family `free:dispatch` review at M1 and M2, every proposed mutation RED, delivery-shaped receipts (Tasks 3 and 6).
- "Workflow — Feature Branches, Git Checkpoints, and Safe Work Preservation.md" (same folder) — backup bundle before the merge, never a rewrite of a pushed branch (Task 1).
- `~/.claude/plans/_PLAYBOOKS/Playbook-portable-repos.md` — NEW code only: no `~/ClaudeWorkspace/...` or cache-version paths in anything this plan adds (rule 6). Existing debt becomes a recorded follow-up, not a task.

## Facts (labelled)

- *confirmed live 2026-12-31:* branch tip `1835d4ff` (2026-12-05); merge-base with main `ca0261a4` (2026-11-30); branch 189 commits ahead, main 1,275 ahead; 160 files changed on the branch (+13,066/−466).
- *confirmed live:* `git merge-tree --write-tree --name-only origin/main origin/feat/nicegui-frontend` exits 1 with 9 conflicted paths: `.rtc/pre-flight.sh`, `CHANGELOG.md`, `bin/launch-claude-agent.sh`, `bin/local-watch.sh`, `bin/remote-session.sh`, `bin/session_picker.py`, `bin/session_picker_model.py`, `tests/test_rapid_backend.sh`, `tests/test_setup_shortcuts.sh`. git prints GERMAN messages here (`KONFLIKT`): never count conflicts by grepping `CONFLICT`; use `--name-only` plus the exit code, or prefix `LC_ALL=C`.
- *confirmed live:* main commits since the merge-base per conflicted file: session_picker_model.py 55, remote-session.sh 38, session_picker.py 33, pre-flight.sh 4, launch-claude-agent.sh 3, local-watch.sh 2, the two test files 1 each.
- *confirmed live:* main added one csl screen since the fork: `TournamentScreen` (tool:tournament, shift-letter fixes, 'x' key).
- *confirmed live:* the launch hand-off WAS built (`37cf968e`, 2026-12-01, `bin/fa_gui/terminal_host.py`, wired in `bin/fa_gui/app.py` around lines 97-108). `docs/gui/PARITY-csl.md`'s "Launch boundary … never built" note is STALE. Whether a real (non-stub) launch was ever proven: *unknown to inspect*.
- *confirmed live:* `docs/superpowers/plans/2026-12-05-nicegui-theme-renderer.md` is `proposed`, never approved — OUT of scope here.
- *confirmed live:* `nicegui` and `playwright` are NOT importable from the system python3; GUI deps are in `install/gui-requirements.txt` and `install/gui-dev-requirements.txt`.
- *dated observation 2026-12-04:* the crawler passed 88/88 params over 22 targets on the old base.
- *decision (user, 2026-12-30):* the branch is excluded from all pruning; `feat/nicegui-frontend` and its pre-rebase backup branches stay untouched.

## Global Constraints

1. Python floor 3.9; shipped shell stays bash 3.2-compatible (`/bin/bash -n`).
2. Never name the gateway vendor in docs, code or notes (public repo).
3. Commit trailer: the running model's trailer (memory `commit-attribution-by-model`); on a Claude session `Co-Authored-By: Claude Code <noreply@anthropic.com>`.
4. Write paths as `~/…` / `$HOME/…`, never the expanded home.

## Standing rules for the executor (blunt: you have no chat history)

1. Work ONLY in `~/ClaudeWorkspace/.wt/fa-nicegui-catchup` on `feat/nicegui-catchup`. Never write in `~/ClaudeWorkspace/free-agents` (the primary checkout other tooling resolves through).
2. NEVER rebase, force-push, or move `feat/nicegui-frontend`, its backups, or any tag. Take main in by `git merge origin/main` only.
3. Stage by path, never `git add -A`. Never stage a file that still has conflict markers (`git diff --cached --check` after staging).
4. Never kill or restart anything on ports 4141–4190, 8000–8010 or 8060. GUI tests use their own scratch ports.
5. One full gate or ship at a time on this machine: ask the free-agents release coordinator (Desktop session "Coordinating concurrent free-agents release sessions") for a "go" before ANY full-suite run, and say when it ends.
6. New code: no hardcoded checkout or plugin-cache paths (portable playbook).
7. TDD for every code change; every new guard gets a mutation drill that turns it RED (`PYTHONDONTWRITEBYTECODE=1`, restore and `cmp` after). Never mark, skip or xfail a test to get green.
8. When in doubt about intent, ask the user ONE question and keep doing independent work.

## Authority matrix

| Operation | Status |
|---|---|
| Read anything; create a venv in the worktree; pip-install `install/gui-requirements.txt` and `install/gui-dev-requirements.txt` into it; download Playwright's Chromium (~150 MB) | allowed now |
| `git merge origin/main`, resolve, commit, push `feat/nicegui-catchup` | allowed now |
| Targeted test runs (single files) | allowed now |
| Full suite / gate run | allowed after the coordinator's "go" (rule 5) |
| A REAL (non-stub) GUI launch of a remote free session | needs separate user permission — ask: "May I run one real GUI launch of a remote free session to prove the Terminal hand-off? It spends free-lane quota only." Options: Yes / No (stub proof only) |
| Pointing `feat/nicegui-frontend` at the catch-up result | needs separate user permission (gate G-adopt, Task 7) |
| Merge into main, tag, release | needs separate user permission AND a coordinator slot — NOT granted by this plan |
| Rebase/force-push/tag move; editing the primary checkout; touching oMLX/8060 | prohibited |

**Highest boundary granted by this plan: push of `feat/nicegui-catchup`.** Restated in Task 7.

## Review Focus

1. A main fix silently lost in an AUTO-merged file (not only the 9 conflicted ones), because the branch MOVED code into `picker_core.py` and main edited the old location. Expected: main's behaviour, proven by main's own tests (Task 2 step 4, Task 4).
2. The retired-alias launch guard, the local-effort `LAUNCH_DIR` fix and the tournament shift-letter dispatch survive (they live in conflicted files; fixed 12-30/31) — Task 3 drills.
3. The new `TournamentScreen` appears in the GUI through the shared core, or is listed as a parity gap — Task 5 target count.
4. A stale parity doc claiming a gap that is closed (launch boundary) or ✅ for a screen main changed — Task 6.
5. GUI tests that "pass" because browser deps are missing (skips read as passes) — Tasks 1 and 5 skip-reason receipts.

## 🚫 Do-not list (premortem: a week later the catch-up "worked" but csl lost a fix, or the GUI looks on par and is not)

- **DON'T** resolve `bin/session_picker*.py` by taking the branch side wholesale → **INSTEAD** start each hunk from main's text and re-apply only the branch's extraction edits → **DETECT** main's suite on the merged tree (Task 4) + the Task 2 step 3 pins → **AT** Task 2.
- **DON'T** count conflicts or failures by grepping English git words → **INSTEAD** `merge-tree --name-only` + exit code, `LC_ALL=C`, pytest's own summary line → **DETECT** Task 2 receipt lists the conflicted paths by name → **AT** Task 2.
- **DON'T** accept "N skipped" in GUI suites as green → **INSTEAD** run with `-rs` and require zero dependency-missing skip reasons → **DETECT** Task 1/5 receipts quote that count = 0 → **AT** Tasks 1 and 5.
- **DON'T** trust auto-merged files because git did not stop → **INSTEAD** list functions defined in BOTH `picker_core.py` and `session_picker*.py` and check each pair against main's history → **DETECT** Task 2 step 4 receipt (pair list + verdict per pair) → **AT** Task 2.
- **DON'T** update `PARITY-csl.md` from memory or the old table → **INSTEAD** regenerate every row from a fresh crawler run on the merged tree → **DETECT** every ✅ row cites a crawl param id from the Task 5 log; M2 review checks it → **AT** Task 6.
- **DON'T** push to or reset `feat/nicegui-frontend` → **INSTEAD** push only `feat/nicegui-catchup` → **DETECT** `git ls-remote origin refs/heads/feat/nicegui-frontend` still `1835d4ff` at the end → **AT** Tasks 1 and 7.

**Plan-level false success:** the suite is green and the crawler passes, but the crawler never derived `TournamentScreen` (target count stays 22). Ruled out by Task 5's receipt: target count ≥ 23 and a tournament param present — or Tournament listed as a gap.

## Delegated steps (who / may touch / rejoin / check)

The integrator is this plan's executor; it owns `feat/nicegui-catchup`. Resolve each route and model when the step starts, from `python3 bin/free-agent-tool.py --list` (dispatch) or the session launcher's `--list` (session). Never copy a model name from this plan. Announce the route before launching, and report `model_used` after.

| Step | Pattern | May touch | Rejoins by | Checked by (integrator) |
|---|---|---|---|---|
| Task 1 (preflight) | A, one writer | the worktree's venv, its local exclude file and the bundle file only; no tracked file | nothing to merge; `git status --porcelain` stays empty (proves .venv is excluded) | reruns the import probe and `git bundle verify` itself |
| Task 3 M1 review | D, read-only dispatch | nothing (inputs passed as `files`) | report only | triages every finding against the code. A "no issues" verdict counts only after the same lane flagged a planted positive (a copy of `bin/remote-session.sh` with the EOL block deleted) |
| Task 4 gate | A, one writer (a headless free session in this worktree) | `/tmp` logs only; no edits | report only | reads the log's own summary line and `EXIT:` itself; reruns every reported failure serially |
| Task 5 crawl | A, one writer (same) | `/tmp` logs only | report only | reruns one crawl param that passed and one that failed itself |
| Task 6 M2 review | D, read-only dispatch | nothing | report only | same as M1, with a planted ✅ row that cites no crawl id |

Delegate briefs are self-contained. Each carries the task text, Global Constraints, standing rules 1–4 and 7, the exact test command, and "stop and report instead of guessing". Payloads carry no argv, env dumps or key files; secret-scan each payload before sending (audit-loose-ends' redact-secret.py with --scan-only, run by its plugin-cache path). Fallback: dispatch → session → integrator does it inline ("done by the integrator: <reason>"). Never relaunch a killed delegate in parallel with its half-applied state.

**Shared runtime:** the NiceGUI test servers and Playwright's browser are owned by whichever single agent runs the GUI tests at that moment. Tasks 1, 4 and 5 run one after another, never in parallel. The integrator stops only the test processes it or its delegate started, by their own port. It lists them in the close-out.

## Side effects

- Downloads: pip packages into the worktree venv; Chromium for Playwright (~150 MB) — once, Task 1.
- Network: `git push` of `feat/nicegui-catchup` only.
- GUI tests start local NiceGUI servers on scratch ports; after each run verify none of the test's own ports still listens (`lsof -iTCP:<port> -sTCP:LISTEN`).
- No live inference unless the user grants the real-launch question.

---

### Task 1: Preflight and safety net  `free:session`

**Files:** none modified.

- [ ] Write three sentences connecting this task to the goal (forced preflight).
- [ ] `git rev-parse --show-toplevel` → the worktree; `git status --porcelain` → empty; `git merge-base --is-ancestor 1835d4ff HEAD` exits 0 (HEAD is this plan's own docs commits on top of the fork point); `git ls-remote origin refs/heads/feat/nicegui-frontend` → `1835d4ff`.
- [ ] Backup (the bundle file does not exist yet; this step creates it): `git bundle create "$HOME/ClaudeWorkspace/backups/fa-nicegui-frontend-2026-12-31.bundle" origin/feat/nicegui-frontend`, then `git bundle verify` on it → "is okay".
- [ ] Bootstrap (the venv does not exist yet; every venv tool below is created here): run python3's venv module to make .venv in the worktree (*confirmed live:* .venv is NOT git-ignored here, so add it to `.git/info/exclude` in the worktree's git dir first — never to the tracked .gitignore — and confirm with `git check-ignore -v`), then the venv's pip with `-r install/gui-requirements.txt -r install/gui-dev-requirements.txt`, then the venv's playwright with the arguments install chromium. Expected: the venv python imports `nicegui` and `playwright` with exit 0.
- [ ] Baseline on the UNMERGED branch (targeted, not a full gate), with the venv's pytest: `pytest -q -rs tests/test_gui_parity_crawl.py tests/test_gui_browser.py > /tmp/nicegui-baseline.log 2>&1; echo EXIT:$?` → record pass/fail/skip counts and skip reasons. This is the before-snapshot; failures here are pre-existing, not merge damage.
- [ ] Receipt: commands, outputs, exit codes appended to the Receipts section.

### Task 2: Merge main and resolve the conflicts  `cloud:judgement` — semantic merge across 88+ main commits to csl's core; a wrong side silently drops a shipped fix

**Files:** the 9 conflicted paths; possibly `bin/picker_core.py`.

- [ ] Step 1: `git fetch origin && LC_ALL=C git merge origin/main`. Record `git diff --name-only --diff-filter=U` → must contain the 9 paths above (list any extra ones main gained since 12-31).
- [ ] Step 2, per file, in this order: `CHANGELOG.md` (main's released sections byte-identical; branch notes under the single `[Unreleased]`; `git diff origin/main -- CHANGELOG.md | grep -c '^-[^-]'` = 0), the 2 test files, `.rtc/pre-flight.sh`, `bin/local-watch.sh`, `bin/launch-claude-agent.sh`, `bin/remote-session.sh`, `bin/session_picker.py`, `bin/session_picker_model.py`. For each hunk: take MAIN's text, then re-apply the branch's intent (GUI hooks, picker_core imports).
- [ ] Step 3: pins that MUST hold after resolution (grep each in the merged file; each is a 12-30/31 main fix):
  - `bin/remote-session.sh`: the block that calls `_eol_reason` on the model and exits 2, placed directly after the `_valid_model` check.
  - `bin/launch-claude-agent.sh`: `"$LAUNCH_DIR/effort_resolve.py"` (never `$SCRIPT_DIR`).
  - `bin/session_picker_model.py`: the TournamentScreen class and its 'x' shortcut.
  - `bin/session_picker.py`: the shift-letter dispatch fix and the `tool:tournament` routes in `run_tool()`.
- [ ] Step 4: moved-code audit. List every function/class name defined in BOTH `bin/picker_core.py` and `bin/session_picker_model.py` / `bin/session_picker.py` on the merged tree. For each name, `git log --oneline ca0261a4..origin/main -L:<name>:<old file>` — every main commit touching the old copy must be ported into the `bin/picker_core.py` copy (or the duplicate removed in favour of one shared definition, with a test). Receipt: the pair list with a verdict per pair.
- [ ] Step 5: `/bin/bash -n` on every shell file touched; `git diff --cached --check` clean; commit the merge; push `feat/nicegui-catchup`.

### Task 3: M1 milestone QC — merge correctness  `free:dispatch`

- [ ] Out-of-family review dispatch (`bin/free-agent-tool.py`, pin a strong lane, NOT the family that resolved the merge) with `files`: the 9 merged files + `bin/picker_core.py` + the Task 2 receipts. Brief: "find any main behaviour from `ca0261a4..origin/main` that the merge dropped or altered". Report `model_used`.
- [ ] Verify each finding against the code (reviewers invent file names); fix real ones TDD-first, each fix's test RED then GREEN.
- [ ] *Dated observation 2026-12-31:* the test file test_launch_agent_path_vars.py (absent from this branch and from main today) and the `LAUNCH_DIR` fix reach main only with v0.105.56 (its first ship attempt failed). If `git cat-file -e` on that file at origin/main fails, run Task 2 after .56 is tagged, or skip that one pin and drill and say so in the receipt.
- [ ] Mutation drills (one at a time, restore + `cmp`): delete the EOL block → `tests/test_glm53_retired_0493.py` RED; revert `LAUNCH_DIR`→`SCRIPT_DIR` → test_launch_agent_path_vars.py RED; drop the tournament route → `tests/test_hotkey_shift_0540.py` RED. A drill that stays green means the test is inert: stop and fix the test.

### Task 4: Main's suite on the merged tree  `free:session` (after the coordinator's "go")

- [ ] Ask the coordinator for a go (rule 5). Then the repo gate: the `test_cmd` from `rtc-ship.json`, verbatim, and `.rtc/pre-flight.sh`, output to a file, read `EXIT:`. Expected: 0 failed. Compare with main's last green (4698 passed at v0.105.54, 2026-12-30): a test that passes on main and fails here is merge damage → back to Task 2.
- [ ] Load flakes: rerun a failure serially before calling it a defect; name every rerun in the receipt.

### Task 5: Parity measurement on the merged tree  `free:session`

- [ ] With the venv's pytest: `pytest -q -rs tests/test_gui_parity_crawl.py` (output to a file). Expected: target count ≥ 23 (22 + tournament), both sandboxes per target, zero dependency-missing skip reasons.
- [ ] Every crawl failure is a parity GAP, not a test to loosen: record it (target, sandbox, missing label or dead row).
- [ ] The other GUI suites (`tests/test_gui_*.py`): record pass/fail per file against the Task 1 baseline.
- [ ] Launch hand-off: run the terminal-host tests (stub). Ask the authority-matrix real-launch question ONCE; only on Yes run one real remote free launch from the GUI and record that the Terminal opened and the session started.

### Task 6: Parity report + M2 QC  `free:dispatch` (review) + `cloud:spec` — gap triage needs the user's parity bar

**Files:** `docs/gui/PARITY-csl.md`, and docs/gui/GAPS-2026-12-31.md (new; created in this task).

- [ ] Rewrite `docs/gui/PARITY-csl.md` rows from the Task 5 log only (each ✅ cites a crawl param id; replace the stale launch-boundary note with what Task 5 proved).
- [ ] The new GAPS file: one line per gap — screen, what csl does, what the GUI does, rough size (S/M/L), and whether it blocks "on par". Include Tournament if uncovered, `warn:*` crawl coverage, and the unapproved theme-renderer plan as a separate decision.
- [ ] M2 out-of-family review dispatch over the two docs + the crawl log: "is any ✅ unproven or any gap missing?" Verify findings; fix the docs.
- [ ] Commit + push `feat/nicegui-catchup`.

### Task 7: Hand back to the user (gate G-adopt)  `cloud:gate` — a user decision; nothing to delegate

Highest boundary granted: push of `feat/nicegui-catchup`.

- [ ] Re-verify shared-state receipts: `git ls-remote origin refs/heads/feat/nicegui-frontend` = `1835d4ff` (untouched); pushed `feat/nicegui-catchup` = local HEAD; no GUI test server still listening.
- [ ] Ask the user ONE question (AskUserQuestion): "The catch-up branch has main merged with main's suite green; the GUI has <N> parity gaps (see the new GAPS file in docs/gui). What next?" Options: (a) close the blocking gaps on `feat/nicegui-catchup` under a follow-up plan, (b) adopt it as `feat/nicegui-frontend` now (fast-forward, no force), (c) stop here. STOP after asking.
- [ ] Final whole-branch review (header promise; executing-plans' final review) BEFORE the question above is asked: run the review package over the range from `1835d4ff` to HEAD, and dispatch it to a strong out-of-family lane with this plan's Review Focus verbatim. Verify each finding, fix Critical/Important TDD-first, and record minors as deferred. Then ask.
- [ ] Final delivery answers (below).
- [ ] Closing step: `lasting-plans complete "docs/superpowers/plans/2026-12-31-nicegui-catchup.md"`.

## Offload distribution (plan level)

Tasks 1, 4, 5 `free:session`; Task 3 and Task 6's review `free:dispatch`; Task 2 stays `cloud:judgement` (one wrong hunk drops a shipped fix; the 55/38/33-commit files need careful semantic reading); Task 6's triage `cloud:spec`; Task 7 is a user gate. Four of seven tasks run free.

## Adversarial review (risk → false success → harm → rule → detector)

- Wrong checkout → edits land in the primary checkout → breaks every live launcher → rule 1 → `git rev-parse --show-toplevel` in each receipt.
- Ours-wins merge → suite green on branch tests only → csl loses the EOL guard → Task 2 step 2 + pins → Task 3 drills + Task 4 suite.
- Moved code → auto-merge "clean" → picker_core runs pre-fix logic in the GUI only → Task 2 step 4 → pair-list receipt.
- Missing deps → GUI suites "pass" as skips → parity looks complete → `-rs` skip-reason count = 0.
- Stale doc → user decides on wrong gaps → Task 6 rewrite from the crawl log → M2 review.
- Pipeline hides exit → `pytest | tail` reports tail's 0 → redirect to a file, read `EXIT:$?`.
- Secrets in receipts → a dispatch payload carries keys → never attach key files or env dumps; key NAMES only.
- Review promised but skipped → header says "one whole-branch review" yet no step runs it → merge damage reaches the user's decision → Task 7 review step → its receipt names the dispatch `model_used`.
- Lower permission read as higher → "push allowed" read as "adopt/merge allowed" → authority matrix + Task 7 stop → `feat/nicegui-frontend` ls-remote receipt.

## Receipts (append per task: command, expected, exit, invariant)

- **Approval:** 2026-12-31 10:10 CET, the user said "all approved, keep going /run-to-completion" (session 748a88f9). Executor: this session (native).
- **Task 1 (10:12-10:48 CET):** toplevel = the worktree; status porcelain empty; `1835d4ff` is an ancestor of HEAD; origin `feat/nicegui-frontend` = `1835d4ff`. Bundle created; bundle verify says "is okay", rc 0. `.venv/` added to the repo's local info/exclude, confirmed by check-ignore. venv on Python 3.15: pip rc 0, playwright chromium rc 0 (99 MiB), nicegui 3.19.0 + playwright import OK. Baseline (unmerged) over test_gui_parity_crawl.py + test_gui_browser.py: **128 passed, 0 skipped, 0 failed** in 32 min, EXIT 0. Dependency-missing skips: 0.

- **Task 2 (10:50-11:05 CET):** `LC_ALL=C git merge origin/main` (main = v0.105.58, 9eae68eb) → rc 1, conflicted = exactly the 9 planned paths (15 hunks). Resolutions: CHANGELOG main byte-identical (removed lines vs main = 0, new `## ` heads = 0; branch notes under the single top `[Unreleased]`; the second `[Unreleased]` heading at line ~2434 is main's own, pre-existing). launcher / remote-session / local-watch / test_rapid_backend / test_setup_shortcuts = main's side (local-watch now byte-identical to main; the two test scripts keep only the branch's equivalent if/then restyle). pre-flight = main's PICKER_TESTS + the branch's GUI_TESTS. model = main's rows + the branch's metadata (`nav_target`, `put`, `name`, `choice_label`, `id`). session_picker.py = the branch's build_settings/build_screen + main's TUI side effects re-added after build (la-evict callbacks on home, R5 sweeper on remote).
  Step 4 moved-code audit: picker_core shares 20 top-level defs with session_picker.py. A 3-way `git merge-file` (fork ca0261a4 / core / main) shows main changed only `command_for` (resume passthrough); merged clean, rc 0. Constants: none changed by main. Settings kwargs: main had `auto_takeover` + `on_auto_takeover_saved`, which the core lacked. That was a pre-existing branch defect, now ported, plus a `Savers.auto_takeover`. The `local_capable_shown` default is now SHOWN (main 0.75.1). The `tool:tournament` route was added to build_screen. **Ruling:** the 20 duplicate defs stay as the branch had them (the TUI runs its own copies, the GUI the core's). Removing them is a refactor outside this plan; recorded as waypoint `nicegui-picker-duplicate-defs`. Cost if wrong: future main edits again reach only the TUI copy. Pins after the merge: EOL block present (remote-session ~2760), `$LAUNCH_DIR/effort_resolve.py` 1 / `$SCRIPT_DIR` 0. Every merged shell file passes `/bin/bash -n`, every merged py file passes py_compile. Targeted runs: system pytest, 10 files → 183 passed, 31 skipped (textual missing; rerun below); picker venv, 5 files → **170 passed, 0 skipped**, 122,601 subtests. Merge commit 7c9624d9, pushed.
- **Task 3 drills (11:05-11:20):** (1) EOL block deleted → test_glm53_retired_0493 **RED** (1 failed); (2) `LAUNCH_DIR`→`SCRIPT_DIR` → test_launch_agent_path_vars **RED**; (3) core `tool:tournament` route removed → test_hotkey_shift_0540 **RED** (2 failed: RemoteScreen + every-screen). That also proves the TUI's goto runs the core's build_screen. Each file restored and `cmp`-checked; tree clean afterwards.

- **Task 3 M1 review (free:dispatch, `model_used` nvidia-qwen4-35b, family alibaba; route validator):** payload = `git diff origin/main` of the 8 merged files (no CHANGELOG) + `bin/picker_core.py`, plus a **planted positive**: a fake hunk deleting the EOL guard. The reviewer flagged the plant as LOST #1, so its verdicts count. Its other findings, verified against the code by the integrator:
  - #2 store load warnings dropped: **real** (main: `state_warnings = list(state.warnings)`; core discarded them). Fixed: build_settings feeds them into `Savers._warn`.
  - #3 `Savers.memguard` never warned: **real**. Fixed.
  - #4 the unwired remote-filter fallback wrote to `REPO_CONFIG_DIR`: **real**. It led to a wider loss: the branch's frontends built the config dir from `LA_SESSION_MENU_CONFIG_DIR or REPO_CONFIG_DIR` and skipped main's R1-A resolver `sms.config_dir()` (3d52bd0f: `FREE_AGENTS_CONFIG_DIR` canonical, alias conflict check). Fixed in session_picker.py, fa_gui/app.py ×2 and the model fallback. app.py:1232's theme-overlay path keeps its own env read (theme store, out of scope).
  - #5 home catalog total: **equivalent** (main's `_home_catalog_total` unchanged since the fork, same logic inline in build_screen).
  - #6 MemoryGuard `_cycle` stepping with `i * d`: **Ruling:** keep the branch's fix (0d7734f0). Main's d=-1 walked forward, a real bug; no main test pins the old behaviour. Cost if wrong: csl's memguard backward step changes.
  - #7 `_alloc_lock` mv-failure path changed by the branch's repo-wide lint commit 23eebd94: **real**. **Ruling:** all 53 files whose only branch change is 23eebd94 are reset to main's text (50 differed, now 0). A GUI branch must not carry csl-side lint rewrites. Cost if wrong: those check-code lint findings come back (cosmetic).
  - TDD: 4 new tests in tests/test_picker_core.py::CatchupMergeFindings, **RED** first (4 failed, each with its own reason) → **GREEN** (10/10 in the file). Picker venv rerun: 7 files → **183 passed**, 122,601 subtests.

## Final delivery questions

What is implemented vs only measured? Which receipts actually ran? Is `feat/nicegui-frontend` untouched? Did the run stop at G-adopt? Did every Do-not DETECT run, and did any fire? Which agent did each delegated step and how was it checked?

`lasting-plans complete "docs/superpowers/plans/2026-12-31-nicegui-catchup.md"`
- **Final review (2027-01-01, free dispatch nvidia-qwen4-35b / alibaba, out of the M2 family):** 6 findings. (1) Important, FIXED: GUI-lane files could skip green in pre-flight — `tests/lib/gui_deps.require` + `FA_REQUIRE_GUI=1` on the lane; `tests/test_gui_require_deps.py` RED (5 failed) → GREEN 5/5, lane 42 passed. (2) Important, Ruling: heavy GUI suites stay out of the gate — GAPS #7, a gate GUI lane is the user's cost call. (3) Important, FIXED: `test_tournament_reachable_from_remote` pins reachability in the gate (mutation drill RED). (4) Important, Ruling: evict orphan count/escalation not wired in the GUI — recorded in GAPS #2, closing it is parity work under G-adopt (a). (5) Minor, REJECTED: `dispatch_argv` strips the "tool" lane token. (6) Minor, deferred: `acts[-1].run_only` is positional in APIKeysScreen. Focus 1–2 not reviewable from --cc diffs; covered by main's own suite in the gate (only the 21 pre-existing typed-settings subtests red, GAPS #5).
- **G-adopt (2027-01-01 ~19:10 CET):** user chose "Close gaps first (Recommended)" — a follow-up plan on feat/nicegui-catchup closes the 21 typed-settings rows (GAPS #5) and the 3 on-par blockers (GAPS #1 real launch, #2 evict count/escalation, #3 meta.ai consent install) before adoption. Receipts re-verified: origin feat/nicegui-frontend = 1835d4ff (untouched), origin feat/nicegui-catchup = local HEAD cb66a0e5, no GUI server listening.
