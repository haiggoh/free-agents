# Headless free sessions, revived (fa-headless, --background, local hand-back, --resumable) — Plan

**Status:** approved (user 2026-12-30: "approve the headless plan, start it")
> **Lasting Plans:** when every task below is done, set the Status line to `completed` by running `lasting-plans complete "docs/superpowers/plans/2026-12-30-headless-revival.md"` as the closing step.

> **For agentic workers:** REQUIRED SUB-SKILL: superpowers:executing-plans (native). Steps use `- [ ]`.
> Hardened with lasting-plans:plan-airtight. **Highest boundary granted: push of `feat/headless-revival`.**
> Merge, tag and release go ONLY through the coordinator's ship slot (Task 7), never by the executor alone.

**Goal:** ship the never-released 0.68.0 headless feature on today's launchers: one entry point
`fa-headless <remote|local> <alias>` for both lanes, a run folder with status/result/log/meta on
BOTH lanes, `--background` runs that survive the session that started them, and `--resumable`.

**Spec:** the original plan `docs/superpowers/plans/2026-11-29-free-agents-0.68.0-headless-sessions.md`
on branch `feat/0.68.0-headless` (kept for this). User, 2026-12-30, verbatim: "oh yes, I like all of
those features … either way, I want those features, please write a plan".

## Standing rules (blunt; you have no chat history)

1. Work only in the worktree `~/ClaudeWorkspace/.wt/fa-headless-revival` on `feat/headless-revival`.
   Never write in the primary checkout `~/ClaudeWorkspace/free-agents`.
2. TDD: a test fails for the right reason first, then passes. Never mark, skip or xfail to go green.
3. Shipped shell stays **bash 3.2** (`/bin/bash` is GNU bash 3.2.57 here): no `declare -A`, no `${v,,}`.
4. Never kill or restart a proxy, broker or session you did not start. Ports 4141–4190 and 8000–8010
   serve LIVE sessions: tests take their ports from `tests/lib/pick_band.sh`, never from that band.
5. Never print process argv or key values. The repo is PUBLIC: never name the paid inference vendor.
6. Stage by path, never `git add -A`. Trailer: `Co-Authored-By: Claude Code <noreply@anthropic.com>`
   (a free-lane executor adds its own model's trailer, see memory commit-attribution-by-model).
7. Full `pytest -n auto` gate or rtc-ship: ask the coordinator session ("Coordinating concurrent
   free-agents release sessions") first and wait for "go". Single test files are fine any time.

## Facts (labelled)

| Fact | Label |
|---|---|
| Branch files ABSENT on main, liftable verbatim (~1 160 lines): `bin/fa-headless` (168), `tests/test_fa_headless.sh` (30 cases), `tests/test_headless_remote.sh` (26), `tests/test_headless_local.sh` (24), `tests/test_headless_background.sh` (14), `tests/test_headless_docs_scan.sh` (4), `tests/lib/pick_band.sh` (91) | confirmed live 2026-12-30 |
| 14 of the branch's 18 commits conflict with main; the conflicts sit in `bin/remote-session.sh` (+208, now 3 404 lines) and `bin/launch-claude-agent.sh` (+233, now 1 092 lines) | confirmed live 2026-12-30 |
| `--background` detaches with a fork + `os.setsid()` + execv of the launcher (Python); macOS has NO `setsid` binary, so this is the portable route | confirmed live (branch diff; `command -v setsid` empty) |
| The lifted tests run the real launcher choreography with a PATH-stubbed `claude` (records argv, prints a result JSON, configurable exit code) and the `LA_LITELLM_CMD` proxy stub; no model is called | confirmed live (test headers) |
| `remote-session.sh --result-file F -- -p --output-format json` already hands back a result on the remote lane | confirmed live (used by the tournament runner) |
| main has R3.7 dead-launcher port reclaim in `_scan_free_port`, which can take a freed port (the ride-along bundle hit it in a swap test) | dated observation 2026-12-30 |
| Whether the branch's remote hunks overlap the existing `--result-file` path, or duplicate it | **unknown — inspect in Task 2** |
| How today's launchers' takeover hooks and fallbacks behave with `LA_HEADLESS_RUNDIR` set | **unknown — inspect in Tasks 2–3** |

## Authority matrix

| Operation | Status |
|---|---|
| Edit, commit, push `feat/headless-revival` | allowed now |
| Lifted tests and launcher suites with stubs | allowed now (stubs only, no model calls) |
| Real free-lane headless runs (live proof, ≤ 6 runs, free models only, no paid lane) | allowed after Task 5 |
| Full gate, merge, tag, release | after M2 QC, ONLY via the coordinator's slot |
| Deleting `feat/0.68.0-headless` | after the release receipt shows the content shipped |
| Killing processes or proxies the run did not start; editing user settings; any paid model run | **prohibited** |

Gate question (if a lifted test contradicts a deliberate later main behaviour and the fix is not
obvious), asked ONCE, then stop: "Test `<name>` expects `<old behaviour>`, but main deliberately does
`<new behaviour>` since `<commit>`. Keep main's behaviour and adapt the test (with a ruling), or
restore the old behaviour?"

## Side effects and how verification avoids them

| Step | Side effect | Routine verification instead |
|---|---|---|
| Launcher tests | start proxies, bind ports | `LA_LITELLM_CMD` stub + `pick_band.sh` ports outside the live band |
| `--background` tests | detached processes outliving the test | suite trap kills only `$T/stubs`-anchored pids; assert `pgrep -f "$T/stubs"` is empty after |
| Live proof (Task 6) | free-lane quota, real proxies on real ports | free models only, ≤ 6 runs, each run folder checked, its own proxy stopped by its own trap |

## 🚫 Do-not list

1. **DON'T** paste the old launcher hunks over today's code → **INSTEAD** port the behaviour one test at
   a time → **DETECT** the existing launcher suites (`tests/test_launcher_smoke*`, `tests/test_c0_prompt_launch.sh`,
   the swap and port suites) stay green after each task → **AT** Tasks 2, 3, 4.
2. **DON'T** weaken a lifted test → **INSTEAD** fix the launcher; a real conflict with deliberate main
   behaviour takes the gate question above → **DETECT** `git diff feat/0.68.0-headless -- tests/` is
   empty or every line has a ledger ruling, reviewed at M1 → **AT** Task 1.
3. **DON'T** let `--background` stay in the caller's process group → **INSTEAD** fork + `os.setsid()` →
   **DETECT** the background test kills the parent's whole group and asserts the run still finishes →
   **AT** Task 4.
4. **DON'T** stop a proxy the run did not start → **INSTEAD** tear down by the run's own recorded pid/port →
   **DETECT** a test with a second, unrelated stub proxy alive asserts it survives → **AT** Task 4.
5. **DON'T** write a success `result.json` when no session ran → **INSTEAD** take `status` from the real
   claude exit → **DETECT** a stub `claude` exiting non-zero must yield `status: failed` → **AT** Tasks 2, 3.

**Plan-level false success:** every suite green while a real `--background` run dies with its parent,
because the stubs never exercised a real parent exit. Ruled out by Task 6's live receipt.

## Adversarial review

- Lift a test, see it pass at once → think "already works" → the case tests nothing on main → a feature
  ships half-done → every lifted case must be RED or carry a ruling explaining why it already passes →
  Task 1 receipt.
- Port remote only → local stays without hand-back → the user's "both lanes" goal unmet → Task 3 has its
  own suite → `test_headless_local.sh` receipt.
- `--resumable` resumes a finished run → overwrites its result → a lost result → refuse a completed run →
  Task 5 test.
- One entry point updated (`fa-headless`), launchers' own `--help` and README not → users miss it →
  `test_headless_docs_scan.sh` → Task 6.
- QC promised in the header but skipped → M1 and M2 are explicit steps in Tasks 4 and 6.

---

## Phase 0 — preflight (read-only)

- [ ] Write exactly three sentences linking Task 1 to the goal.
- [ ] `git -C ~/ClaudeWorkspace/.wt/fa-headless-revival status --porcelain` empty;
      `git merge-base --is-ancestor origin/main HEAD` succeeds. Expected: no output, rc 0.
- [ ] Baseline: `pytest -q -p no:cacheprovider tests/test_launcher_smoke*.py` and `bash tests/test_c0_prompt_launch.sh`
      on this worktree. Record pass counts: every later task must keep them.
- [ ] `bash --version` is 3.2; `python3 -c "import os; os.setsid"` works (the detach needs it).

### Task 1 — lift the new files — `cloud: mechanical git work`

- [ ] `git checkout feat/0.68.0-headless -- bin/fa-headless tests/test_fa_headless.sh tests/test_headless_remote.sh tests/test_headless_local.sh tests/test_headless_background.sh tests/test_headless_docs_scan.sh tests/lib/pick_band.sh`
- [ ] Run each lifted suite. **Receipt:** a table of cases per suite: RED (expected; the target of a later
      task) or PASS-already (each with a one-line reason). Repeat Do-not 2 here.

### Task 2 — remote run folder — `cloud: careful launcher surgery`

- [ ] Resolve the Task-2 unknown first: does `--result-file` already cover part of this? Reuse it; do not add a second result path.
- [ ] Port `LA_HEADLESS_RUNDIR` into `bin/remote-session.sh`: `run: <dir>`, `status`, `result.json`, `log`, `meta.json`.
- [ ] **Receipt:** `bash tests/test_headless_remote.sh` all pass; Phase-0 baseline suites unchanged.
      **Known-bad:** make the stub `claude` exit 1 → `status` must read failed (Do-not 5).

### Task 3 — local lane parity — `cloud: careful launcher surgery`

- [ ] The same contract in `bin/launch-claude-agent.sh`. **Receipt:** `tests/test_headless_local.sh` all
      pass; baseline unchanged. **Known-bad:** stub exit 1 → failed (Do-not 5).

### Task 4 — `--background` — `cloud: process-control semantics`

- [ ] Fork + `os.setsid()` + execv of the launcher without `--background`; the parent prints the run folder and exits.
- [ ] **Receipt:** `tests/test_headless_background.sh` all pass, including: parent group killed → run still
      finishes (Do-not 3); an unrelated stub proxy survives (Do-not 4); `pgrep -f "$T/stubs"` empty after.
      **Known-bad:** drop the `setsid` call → the parent-kill test turns RED.
- [ ] **M1 QC (playbook, mandatory):** an out-of-family `/offload` dispatch on Tasks 1–4 with the diff
      and tests attached: "does each test prove its behaviour?" Fix every real finding test-first.

### Task 5 — `--resumable` and the `fa-headless` dispatcher — `cloud: small`

- [ ] Pass `--resumable` through; a resume of a completed run refuses with a clear message; two resumes
      cannot share one run folder. **Receipt:** `tests/test_fa_headless.sh` all pass.
- [ ] `env PATH=/usr/bin:/bin bin/fa-headless --help` exits 0 (spawn-seam rule).

### Task 6 — docs, live proof — `free:session` for the live runs (they ARE free sessions)

- [ ] README + skills `offload`, `free-session-handover`, `brief-the-delegate` point offload users to
      `fa-headless`. **Receipt:** `tests/test_headless_docs_scan.sh` passes.
- [ ] Live proof, delegated step. **Who:** the executor itself runs `bin/fa-headless`; the "delegates" are
      the free sessions it launches. **Touches:** a scratch run folder under `$TMPDIR` only. **Rejoins:**
      nothing to merge. **Checked by:** reading each run folder, never the launcher's exit alone.
      Runs: (a) remote, foreground; (b) local, foreground; (c) remote `--background` from a subshell that
      then exits. **Receipt:** for each, `status`, the served model in `result.json`, and that the run's
      proxy is gone afterwards.
- [ ] **M2 QC (playbook, mandatory):** an out-of-family dispatch on the whole branch. CHANGELOG
      `[Unreleased]` entry in plain words.

### Task 7 — ship — `cloud: release queue`

- [ ] Ask the coordinator for a slot. On "go": merge origin/main, full gate, rtc-ship.
- [ ] **Receipt:** tag = main, linear, 2 assets, installer `cmp`, CHANGELOG 0 lines removed; installed copy:
      `fa-headless remote <free alias> --prompt "Reply OK" --background` returns a run folder whose
      `status` ends `done`.
- [ ] Delete `feat/0.68.0-headless` (local and remote) once the receipt shows its content shipped.
      Highest boundary reached here: release, granted through the coordinator's slot.

## Final delivery questions (answer each in the closing report)

1. What is implemented, and what is only planned? 2. Which receipts actually ran (paste the counts)?
3. Was user work preserved (no other worktree touched)? 4. Did the run stop at its authority boundary?
5. Did each Do-not DETECT run, and did any fire? 6. Which agent ran each step, and how was it checked?
7. Blockers, stated plainly.

`lasting-plans complete "docs/superpowers/plans/2026-12-30-headless-revival.md"`
