# Headless free sessions, revived (fa-headless, --background, local hand-back, --resumable) — Plan

**Status:** draft
> **Lasting Plans:** when every task below is done, set the Status line to `completed` by running `lasting-plans complete "docs/superpowers/plans/2026-12-30-headless-revival.md"` as the closing step.

> **For agentic workers:** REQUIRED SUB-SKILL: superpowers:executing-plans (native). Steps use `- [ ]`.

**Goal:** ship the never-released 0.68.0 headless feature on today's launchers: one entry point
`fa-headless <remote|local> <alias>` for both lanes, a run folder with status/result/log/meta on
BOTH lanes, `--background` runs that survive the parent session, and `--resumable`.

**Architecture (unchanged from the 0.68.0 design):** the launchers own headless behaviour behind
one env contract, `LA_HEADLESS_RUNDIR`. `--background` detaches a re-exec of the launcher itself,
which runs the unchanged foreground flow (proxy + EXIT-trap teardown). `bin/fa-headless` is a
thin dispatcher over the two launchers: no second launch implementation.

**Spec:** the original plan `docs/superpowers/plans/2026-11-29-free-agents-0.68.0-headless-sessions.md`
on `feat/0.68.0-headless` (kept for this; bundle backups in `~/ClaudeWorkspace/backups/`). The
user, 2026-12-30: "oh yes, I like all of those features … I want those features".

**Source split (measured 2026-12-30):**
- LIFT verbatim, new files absent on main (~1 160 lines): `bin/fa-headless`,
  `tests/test_fa_headless.sh` (30 cases), `tests/test_headless_remote.sh` (26),
  `tests/test_headless_local.sh` (24), `tests/test_headless_background.sh` (14),
  `tests/test_headless_docs_scan.sh` (4), `tests/lib/pick_band.sh`.
- RE-PORT by hand (14 of 18 commits conflict): the `bin/remote-session.sh` (+208) and
  `bin/launch-claude-agent.sh` (+233) hunks. Use `git diff <base>..feat/0.68.0-headless -- <file>`
  as the guide; port the BEHAVIOUR onto today's code, never paste stale hunks over newer logic.
- Small text: `README.md`, `skills/offload`, `skills/free-session-handover`,
  `skills/brief-the-delegate`.

**Playbooks applied:** `Playbook-milestone-qc-offload-test-proof.md` (mandatory: an out-of-family QC
dispatch at M1 and M2; delivery-shaped receipts). Checked, not applicable: portable-repos (no new
paths; `fa-headless` resolves its siblings through symlinks already), split-monolithic-test-suites.

## Global constraints

- Shipped shell stays **bash 3.2** (`/bin/bash` on macOS): no `declare -A`, no `${var,,}`.
- Never print process argv or key values. The repo is PUBLIC: never name the paid vendor.
- A headless run must never pass for success when nothing ran: the run folder's `status` and
  `result.json` come from the real session exit, never from the launcher's own exit code alone.
- Handovers stay interactive-only (skill free-session-handover). `fa-headless` is offload only.

## Review Focus

1. A `--background` run killed by its parent's exit (the whole point: it must survive).
2. The local lane writing `result.json` while the session failed (false success).
3. `--resumable` resuming a run that already completed, or two resumes racing one run folder.
4. Proxy teardown: a background run's EXIT trap must still stop the proxy it started, and only that one.
5. Today's launcher features the old hunks predate (takeover hooks, port reclaim, fallbacks)
   still working under `LA_HEADLESS_RUNDIR`.

## Authority matrix

| Operation | Status |
|---|---|
| Edit, commit, push on `feat/headless-revival` | allowed now |
| Real free-lane headless runs for the live proof (free models, ≤ 6 runs) | allowed after Task 4 |
| Merge, tag, release | after M2 QC, through the coordinator's ship slot |
| Killing processes or proxies the run did not start; editing user settings | prohibited |

## 🚫 Do-not list

- **DON'T** paste the old launcher hunks over today's code → **INSTEAD** port behaviour, test by
  test → **DETECT** the existing launcher suites (`test_launcher_smoke`, `test_c0_prompt_launch.sh`,
  swap/port suites) stay green after each task → **AT** Tasks 2–4.
- **DON'T** weaken a lifted test to get green → **INSTEAD** fix the launcher; a test that conflicts
  with a deliberate later main behaviour gets a recorded ruling and a minimal, explained edit →
  **DETECT** `git diff feat/0.68.0-headless -- tests/` reviewed at M1 → **AT** Task 1.
- **DON'T** let `--background` stay attached to the caller's process group → **INSTEAD** detach
  (setsid/nohup equivalent available on macOS bash 3.2) → **DETECT** test_headless_background kills
  the parent and asserts the run finishes → **AT** Task 4.
- **DON'T** stop a proxy the run did not start → **INSTEAD** teardown by the run's own recorded port →
  **DETECT** a test with a second, unrelated proxy alive asserts it survives → **AT** Task 4.

**Plan-level false success:** all tests green while a real background run dies with its parent.
Ruled out by the live proof in Task 6 (a real free-lane `--background` run started from a shell
that then exits).

---

## Phase 0 — preflight

- [ ] Three sentences linking Task 1 to the goal. Baseline: run the existing launcher suites on
      `origin/main` and record the counts.

### Task 1 — lift the new files — `cloud: mechanical git work, trivial`

- [ ] `git checkout feat/0.68.0-headless -- bin/fa-headless tests/test_fa_headless.sh tests/test_headless_remote.sh tests/test_headless_local.sh tests/test_headless_background.sh tests/test_headless_docs_scan.sh tests/lib/pick_band.sh`
- [ ] Run each lifted suite against today's launchers and record which cases FAIL (that is the RED
      for Tasks 2–5) and which already pass. A case that fails because main deliberately changed
      behaviour since → a written ruling in the plan's ledger, not a silent edit.

### Task 2 — remote lane: the run-folder contract — `cloud: careful launcher surgery`

- [ ] Port `LA_HEADLESS_RUNDIR` into `bin/remote-session.sh`: `run: <dir>` line, `status`,
      `result.json` from the real session result, `log`, `meta.json`. Reuse today's
      `--result-file` path where it already does this; do not add a second one.
- [ ] `tests/test_headless_remote.sh` green; existing remote suites still green.

### Task 3 — local lane parity — `cloud: careful launcher surgery`

- [ ] The same contract in `bin/launch-claude-agent.sh`. `tests/test_headless_local.sh` green.

### Task 4 — `--background` — `cloud: process-control semantics`

- [ ] Detached re-exec of the launcher; the parent returns at once with the run folder path.
      `tests/test_headless_background.sh` green, plus the do-not tests (parent killed; unrelated
      proxy survives).
- [ ] **M1 QC:** out-of-family dispatch on Tasks 1–4: "does each test prove the behaviour?"

### Task 5 — `--resumable` + the dispatcher — `cloud: small`

- [ ] `bin/fa-headless` passes `--resumable` through; a resume of a completed run refuses with a
      clear message; two resumes cannot share one run folder. `tests/test_fa_headless.sh` green.
- [ ] `fa-headless --help` runs under `PATH=/usr/bin:/bin` (spawn-seam rule).

### Task 6 — docs, skills, live proof — `free:session for the live runs (they ARE free sessions)`

- [ ] README + the three skills point offload users to `fa-headless`; `tests/test_headless_docs_scan.sh` green.
- [ ] Live proof: one remote and one local headless run, and one `--background` run whose
      starting shell exits first. Receipt: each run folder's `status` and `result.json`, served model named.
- [ ] **M2 QC:** out-of-family dispatch on the whole branch. CHANGELOG `[Unreleased]` entry.

### Task 7 — ship — `cloud: release queue`

- [ ] Slot from the coordinator; rtc-ship; release receipt; installed-copy dogfood:
      `fa-headless remote <alias> --prompt T --background` from the installed plugin.
- [ ] Then delete `feat/0.68.0-headless` (its content shipped).
- [ ] `lasting-plans complete "docs/superpowers/plans/2026-12-30-headless-revival.md"`
