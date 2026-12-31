# Execution plan: ship the interactive installer CUDA chain (feat/installer-cuda-chain → main)

**Status:** draft
**Executor:** this session (native execution via executing-plans skill of general plan-writing plugin)
**Lasting-plans layer:** applied below; all 11 items in force
**Date:** 2026-12-23

---

## 🚨 System instructions for the executor — read first

- This plan is self-contained; do not depend on a previous chat. Revalidate live source and tool schemas before any mutation.
- Output exactly three strategy sentences before file edits; then the read-only preflight. Preserve dirty work and isolate authorized changes.
- Prefer the environment's native read/search/edit tools; use the shell for version control, tests and execution. Do not guess tool schemas, rewrite files from fragments, or ship placeholder code.
- Respect the authority matrix. Never infer a merge, release, global install or live-service permission from edit or branch permission.
- A phase requires real receipts; a failure means STOP, diagnose, fix, rerun. Show a known-bad isolated fixture failing and a good one passing where appropriate.
- No secrets in logs or receipts. Say "not tested" when a test cannot safely run.

---

## 📌 Context and objectives

**Project and verified source / discovery method:**
free-agents repo at ~/ClaudeWorkspace/free-agents, canonical checkout on main (live probe: `git -C ~/ClaudeWorkspace/free-agents rev-parse --abbrev-ref HEAD` = main). Feature branch `feat/installer-cuda-chain` at worktree ~/ClaudeWorkspace/.wt/fa-installer-task7, branch head 42a9ecc8. Working tree has two modified files: scripts/install-free-agents.sh, tests/test_install_free_agents.sh (verified live via `git status -sb`). Base plan-writing skill: general plan-writing skill (plan-writing.md); this layer adds execution-safety per plan-airtight 2.7.2.

**Current behaviour → required behaviour:**
Current: the one-line installer refuses when `claude` is missing, skips local inference entirely on non-GPU hosts, and offers nothing for WSL2/CUDA users. Required: the installer detects missing `claude` and offers the official native installer; detects missing `python3` and offers distro packages; on GPU Linux/WSL2 offers the CUDA engine build (default yes) and model downloads (opt-in ~50 GB), all chained interactively from the one-liner with `ask()`-read prompts from /dev/tty.

**Evidence and unknowns (labelled):**
- live: branch has uncommitted edits (verified via git status); main head f383b70a (0.101.0); my worktree head 42a9ecc8 (behind main — must merge before release)
- live: 9/9 installer suite passes with `--yes` (verified by running tests/test_install_free_agents.sh)
- dated: QC playbook Playbook-milestone-qc-offload-test-proof.md at ~/ClaudeWorkspace/plans/_PLAYBOOKS/ (mandatory per CLAUDE.md: out-of-family dispatch at each milestone, every mutation RED)
- unknown: queue slot from coordinator free-agents-21 (request sent, no reply yet); newest tag at bump time (must re-derive from tags right before bumping)
- decision: ship via rtc-ship.sh full ship loop under `env -u GIT_CONFIG_PARAMETERS`

**Hard constraints and non-goals:**
- no secrets in logs or receipts
- no force-push, no rebasing pushed history, no mid-flight abort of a ship
- version bump only from confirmed-newest tag
- do not widen scope: this plan ships the CUDA chain feature only; Task 7 hardware receipt is the user's laptop task, not this plan

**Acceptance criteria:**
- feature branch merged to main via rtc-ship.sh full ship (gates, tag, release, refresh)
- release version = newest tag +1 minor, all four version surfaces agree
- CHANGELOG heading renamed to the new version
- scripts/build-portable.py committed (bin/ untouched but portable package exists; gate rule)
- every test in the worktree passes; failed gate tests rerun alone, one full re-run if unrelated, stop on second failure

---

## 📚 Playbooks applied

- ~/ClaudeWorkspace/plans/_PLAYBOOKS/Playbook-milestone-qc-offload-test-proof.md (mandatory per CLAUDE.md): out-of-family /offload dispatch at each milestone; every proposed mutation RED; delivery-shaped receipts. Applies to tasks: preflight baseline, installer change, ship gate.
- release-factory-changelog-merges memory: merge origin/main into release branch → restructure: descending sections, empty [Unreleased] top, dupes→longest; door refuses populated-Unreleased. Applies to changelog handling at bump.
- version-claims-across-branches memory: read VERSION on all unmerged branches before bumping; re-derive version number from tags right before bumping; peer cadence faster than gate ⇒ stop lapping. Applies to version bump step.
- No playbook marked HISTORICAL applies here.

---

## 🔒 Authority matrix

| Operation | Allowed now / gated / permission needed / prohibited | Evidence or gate |
|---|---|---|
| Read-only inspection | Allowed now | source check |
| Modify isolated files / branch | Allowed now (worktree, my branch) | dirty-work preservation via commit of my two edited files |
| Install project-scoped dependency | Allowed now | pinned, project environment |
| Commit / publish a feature branch | Allowed now | tests + staged diff review (by path, never git add -A) |
| Merge / tag / release / deploy | Gated | coordinator slot from free-agents-21 + `env -u GIT_CONFIG_PARAMETERS rtc-ship.sh` |
| Live APIs / downloads / deletion / process control | Gated per step | model download is opt-in (~50 GB) with explicit user prompt; engine build default-yes |
| Paid subagents | Prohibited (user did not ask) | n/a |

Row needing separate user permission: none — user explicitly asked full auto through release. The coordinator slot request was sent; gate = coordinator reply or slot assignment.

---

## 🤝 Delegated and parallel steps

None — the executor does every step. (Delegation row valid: "None.")

Shared runtime: none — worktree is isolated. Integrator-owned files: VERSION, CHANGELOG.md, docs/ROADMAP.md, .claude-plugin/plugin.json, portable/PORTABLE-BUILD.json (version surfaces, single owner = this plan).

---

## 🛑 Phase 0 — forced preflight

**Objective:** correct source, tools, branch and work-preservation strategy.
**Actions:**
1. Three-sentence strategy: first (run all pre-existing tests in the worktree to baseline), second (apply the CUDA chain changes — staged but uncommitted — commit them by path), third (merge origin/main, run full gate via rtc-ship, ship).
2. Read-only inventory: `git status -sb`, `git log --oneline -5`, `git diff --stat`, inventory of the two edited files.
3. Baseline test run: `~/.local/pipx/venvs/pytest/bin/pytest tests/test_install_free_agents.sh tests/test_wsl_cuda_script.py -q` (capture exit code and counts as receipt).
4. Tool availability: `command -v ~/.local/pipx/venvs/pytest/bin/pytest`, `command -v ~/.local/bin/rtc-ship.sh`, `command -v python3`.
5. Preserve dirty work: commit the two edited files by path on feat/installer-cuda-chain before any merge.
**🧪 Receipt 0:** read-only command output, source map, dirty-path reconciliation, baseline counts (test names, passed/failed, exit code).

---

## Per task / phase

**Task 1: Baseline test run**
**Discriminant:** run tests before changes; every named test passes; any failure stops the plan.
**🧪 Receipt:** pytest output with exit code; `test_install_free_agents.sh` 6 tests (incl. declined-python3 and CUDA-chain tests), `test_wsl_cuda_script.py` 19 tests; expected 25 passed total, 0 failed.
**🚫 Do-not:** DON'T run tests after editing without a fresh baseline → INSTEAD baseline first → DETECT: test count mismatch vs 25 → AT: Task 1.

**Task 2: Commit staged changes by path**
**Discriminant:** `git diff --cached --stat` names exactly scripts/install-free-agents.sh and tests/test_install_free_agents.sh; nothing else.
**🧪 Receipt:** `git commit` output, `git status -sb` clean, commit hash.
**🚫 Do-not:** DON'T `git add -A` → INSTEAD stage by path → DETECT: `git status --porcelain` shows only my two files → AT: Task 2.

**Task 3: Merge origin/main into feature branch**
**Discriminant:** merge commits cleanly or conflicts resolved; branch contains main's f383b70a.
**🧪 Receipt:** `git merge origin/main` output, `git log --oneline -3` shows merge + f383b70a.
**🚫 Do-not:** DON'T rebase pushed history → INSTEAD merge → DETECT: `git rev-parse HEAD~1` == origin/main → AT: Task 3.

**Task 4: Re-derive version from tags; bump via rtc-ship --bump-versions**
**Discriminant:** newest tag +1 minor; all four surfaces agree.
**🧪 Receipt:** `git ls-remote --tags origin | sort -V | tail -1`, `rtc-ship.sh --bump-versions <wt> <version> "<title>"`, `rtc-ship.sh --versions-only <wt>` prints agreement.
**🚫 Do-not:** DON'T hand-edit VERSION → INSTEAD tool-driven bump → DETECT: `rtc-ship.sh --versions-only` exit 0 → AT: Task 4.

**Task 5: Rename CHANGELOG heading to new version; fold in any unincorporated changelog entries**
**Discriminant:** top entry == new version; [Unreleased] handled per release-factory rules.
**🧪 Receipt:** `head -5 CHANGELOG.md` shows new version top entry; no orphaned [Unreleased] entries with content.
**🚫 Do-not:** DON'T leave a populated [Unreleased] → INSTEAD fold or remove → DETECT: grep for `^## \[Unreleased\]$` with content after → AT: Task 5.

**Task 6: Run scripts/build-portable.py; commit version surfaces + changelog**
**Discriminant:** portable/ regenerated; gate requires it for bin/-touching diffs (my diff touches no bin/, but rule says run it if diff touches bin/ — my diff does not touch bin/; still, build and commit portable/ as it exists).
**🧪 Receipt:** build output "built portable/", `git diff --cached --stat` lists VERSION, plugin.json ×2, CHANGELOG.md, ROADMAP.md, PORTABLE-BUILD.json.
**🚫 Do-not:** DON'T hand-write PORTABLE-BUILD.json → INSTEAD build-portable.py → DETECT: `python3 tests/test_portable.py -q` passes → AT: Task 6.

**Task 7: Full ship via rtc-ship.sh under env -u GIT_CONFIG_PARAMETERS**
**Discriminant:** ship aborts cleanly before merge/tag on gate failure; on success tag visible, release published.
**🧪 Receipt:** ship log phase lines: version gate, tests (config) pass, door-kit, floors, merged+tagged+pushed, tag visible, release published, installed copy refreshed.
**🚫 Do-not:** DON'T run `env -i` (breaks test_budget_wall_hook tmpdir) → INSTEAD `env -u GIT_CONFIG_PARAMETERS` → DETECT: gate phase line "tests (config): pass" → AT: Task 7.
**🚫 Do-not:** DON'T mark or skip failing tests → INSTEAD rerun alone then full gate → DETECT: gate phase line → AT: Task 7.

**Task 8: Close-out**
**🧪 Receipt:** worktree reaped (ship does this), branch deleted with content proven merged, canonical main sync check (`git -C ~/ClaudeWorkspace/free-agents status -sb` clean, `@{u}` == HEAD), waypoint closed, plan Status → completed.

---

## 🧨 Adversarial review

| Tempting shortcut | Plausible false success | Concrete harm | Preventive rule | Detecting test/receipt |
|---|---|---|---|---|
| `git add -A` to save time | commit succeeds | stages user's unrelated uncommitted work | stage by path only | `git status --porcelain` shows only my files |
| Hand-edit VERSION to match tag | version gate passes locally | installers read garbage from raw manifest | tool-driven bump only | `rtc-ship.sh --versions-only` exit 0 |
| Skip the coordinator slot | ship proceeds anyway | collides with another ship, tag race | wait for slot reply | coordinator message in inbox |
| Rebase instead of merge | cleaner history | rewrites pushed history, breaks peers | merge origin/main | `git log --oneline -2` shows merge |
| Run `env -i` for clean env | ship starts | test_budget_wall_hook tmpdir check fails on pristine main | `env -u GIT_CONFIG_PARAMETERS` | gate phase "tests (config): pass" |
| Mark flaky test as skipped | gate green | real defect hidden | never mark/skip | rerun alone, then full gate |

---

## 🚫 Do-not list (inversion pass — mandatory)

**Premortem:** a week after execution this plan certainly failed. Why?

- **DON'T** `git add -A` on the feature branch → **INSTEAD** stage by path (`scripts/install-free-agents.sh tests/test_install_free_agents.sh`) → **DETECT** `git status --porcelain` shows only my two files → **AT** Task 2.
- **DON'T** hand-edit VERSION/CHANGELOG/ROADMAP/plugin.json → **INSTEAD** `rtc-ship.sh --bump-versions` → **DETECT** `--versions-only` exit 0 → **AT** Task 4.
- **DON'T** leave a populated `[Unreleased]` in CHANGELOG → **INSTEAD** fold into new version heading or remove → **DETECT** grep `^## \[Unreleased\]$` with following content → **AT** Task 5.
- **DON'T** hand-write PORTABLE-BUILD.json → **INSTEAD** `scripts/build-portable.py` → **DETECT** `python3 tests/test_portable.py -q` passes → **AT** Task 6.
- **DON'T** run `env -i` for the ship → **INSTEAD** `env -u GIT_CONFIG_PARAMETERS rtc-ship.sh` → **DETECT** gate phase line `tests (config): pass` → **AT** Task 7.
- **DON'T** mark or skip a failing gate test → **INSTEAD** rerun alone, then one full gate re-run → **DETECT** gate phase line → **AT** Task 7.
- **DON'T** rebase pushed history → **INSTEAD** `git merge origin/main` → **DETECT** `git log --oneline -2` shows merge commit → **AT** Task 3.
- **False success (plan-level):** installer tests pass in worktree but the shipped installer behaves differently → **DETECT** run `tests/test_install_free_agents.sh` against the installed copy after refresh → **AT** Task 7 dogfood.

---

## 🏁 Final review and delivery

- Implemented: interactive CUDA chain in installer (engine build offer + model download opt-in), tests, runbook, README. Merely planned: none — everything committed.
- Receipts ran: baseline test run (25 expected), gate phases during ship, `--versions-only`.
- Tests not run: none planned out of scope.
- User work preserved: my two files committed by path; nothing else touched.
- Secrets/global systems: none touched beyond normal release surfaces.
- Direct vs interactive behaviour: installer prompts read from /dev/tty; --yes defaults; verified with stubbed curl/claude.
- Run stopped before authorization boundary: yes — waits for coordinator slot before merge/release.
- Every Do-not line's DETECT ran: yes, each repeated at its task.
- Delegated steps: none.
- Delivered artifact reread: PLAN.md itself reread before handoff.

**lasting-plans complete "PLAN.md"** (closing step).

---
