# Tournament instrument v2 — stripped profile + long-horizon trial — Implementation Plan

**Status:** approved
> **Lasting Plans:** when every task below is done, set the Status line to `completed` by running `lasting-plans complete "docs/superpowers/plans/2026-12-29-tournament-v2.md"` as the closing step.

> **For agentic workers:** REQUIRED SUB-SKILL: superpowers:executing-plans (native). Steps use `- [ ]`.

**Goal:** Instrument v2: every trial lane runs a stripped Claude Code profile, a new long-horizon
trial `ledger-migrate` gives Sonnet headroom (mean hidden 40–85 %, no try at 100 %), and a v2 Sonnet
anchor ships in `tournament/anchors/2.json`.

**Architecture:** one flag builder in `bin/fa_tournament_run.py` applies the stripped profile to the
paid, remote and local lanes; `tournament/trials/ledger-migrate/` follows the existing trial layout
(`trial.json`, `repo/`, `hidden/`); `tournament/VERSION` goes 1 → 2.

**Tech stack:** Python 3.9+ (spawn floor), pytest, `claude -p` (Claude Code 2.1.358), bash 3.2.

**Spec:** `docs/superpowers/specs/2026-12-29-tournament-v2-design.md` (approved by the user 2026-12-29).

**Playbooks applied:** `~/.claude/plans/_PLAYBOOKS/Playbook-milestone-qc-offload-test-proof.md`
(mandatory: an out-of-family QC dispatch at M1 and M2, every mutation RED, delivery-shaped receipts).
Checked and not applicable: autopilot-waypoint-cleanup-release, classify-memory-index,
portable-repos (no new paths), seat-aware-pane-mod, split-monolithic-test-suites.

## Global constraints

- Repo haiggoh/free-agents is PUBLIC: never name the inference vendor in code, tests or docs.
- Spawned Python runs under `PATH=/usr/bin:/bin` (3.9): `from __future__ import annotations`.
- Shipped shell stays bash 3.2. Never print process argv or key values.
- `--bare` accepts auth only through `ANTHROPIC_API_KEY`.
- Paid runs: a headroom check (≥ $10 left on the active key, `cost-tracker statusline --fast --json`,
  field `by_key_gateway[current_key]`) before EACH run; log each run's `total_cost_usd`.

## Review Focus

1. A lane that silently runs on the FULL profile (flags dropped by a wrapper) → refuse, never run.
2. The remote lane's flags reaching `claude` through `remote-session.sh … --` (the seam).
3. A hidden test that no sentence of `docs/TASK.md` justifies (unfair hardness).
4. A reference solution that does NOT pass every hidden test (an unsolvable trial).
5. v1 and v2 anchors mixed in one report.

## Authority matrix

| Operation | Status |
|---|---|
| Edit/commit/push on `feat/tournament-v2` and the delegate's branch | allowed now |
| Paid runs on `paid:claude-sonnet` | allowed after the headroom check; calibration ≤ 3 rounds × 2 tries, re-anchor 6 runs; anything more → ask the user |
| Merge, tag, release (rtc-ship) | allowed after M2 QC passes, through the coordinator's ship slot |
| Killing processes, editing user settings, restarting the broker | prohibited |

At a gate that needs the user, ask ONE question naming the gate, the evidence, and the options; stop.

## 🚫 Do-not list

- **DON'T** let any lane fall back to the full profile → **INSTEAD** build the flags in one function
  and refuse a lane whose launcher cannot take them → **DETECT** Task 1 seam test (fake `claude`
  records argv: `--bare` present on every lane) → **AT** Task 1.
- **DON'T** make the trial hard by ambiguity → **INSTEAD** map every hidden test to a TASK.md
  sentence in `hidden/TRACE.md` → **DETECT** Task 2 receipt: a script fails on any test id missing
  from TRACE.md → **AT** Task 2.
- **DON'T** accept a trial whose reference solution fails a hidden test → **INSTEAD** grade the
  reference first → **DETECT** `reference/` graded 100 % and the untouched starter graded < 40 % →
  **AT** Task 2.
- **DON'T** count a run where no model worked → **INSTEAD** require `rc == 0` (or 124) AND a
  non-empty `model_used` → **DETECT** the anchor builder asserts both → **AT** Tasks 3, 4.
- **DON'T** exceed the paid caps → **INSTEAD** stop and ask → **DETECT** the per-run headroom check
  and a run counter in the ledger → **AT** Tasks 3, 4.

**Plan-level false success:** everything green, but Sonnet still scores 100 % (no headroom) or a
lane ran unstripped. Ruled out by Task 3's band receipt and Task 1's per-lane argv receipt.

---

## Phase 0 — preflight (executor, read-only)

- [ ] Write three sentences linking Task 1 to the goal.
- [ ] `git status --porcelain` clean on `feat/tournament-v2`; `git merge-base --is-ancestor origin/main HEAD`.
- [ ] Baseline: `pytest -q -p no:cacheprovider tests/test_fa_tournament*.py` → expect all pass (91 at 0.105.50).
- [ ] Confirm the local lane's auth: today `_build_cmd` for `local:` runs bare `claude -p` with no
      key. Record whether a local trial can authenticate at all; if not, the local lane is refused in
      v2 (spec call 3), noted in the CHANGELOG.

### Task 1 — stripped profile for every lane — `cloud: needs the paid lane for the live proof`

**Files:** `bin/fa_tournament_run.py`, `tests/test_fa_tournament_run.py`

- [ ] RED: `test_every_lane_runs_the_stripped_profile` — fake `claude` and fake `remote-session.sh`
      on PATH record argv; run paid, remote and local lanes; assert each `claude` argv contains
      `--bare`, `--disable-slash-commands`, `--strict-mcp-config`, `--setting-sources` with an
      empty value, `--no-session-persistence`, and that remote passes them after `--`.
- [ ] RED: `test_the_paid_lane_authenticates_through_api_key` — the paid lane's env carries
      `ANTHROPIC_API_KEY` (bare mode ignores `ANTHROPIC_AUTH_TOKEN`); value never printed.
- [ ] Implement `_profile_flags() -> list[str]`, used by all three lane builders.
- [ ] Seam check against the REAL parser (spawn-seam rule): `claude <the built flags> --help` exits 0
      (catches a flag the CLI rejects, e.g. an empty `--setting-sources`), before the live proof.
- [ ] Mutation drill: drop `--bare` from one lane → RED.
- [ ] Live proof (paid, ~$1): one `invoicer` try on `paid:claude-sonnet` under v2 flags; receipt =
      rc 0, model_used set, `total_cost_usd` logged and compared with the v1 runs (~$0.63–0.75).

### Task 2 — the `ledger-migrate` trial — `free:session` (Mistral Large 4 or GLM 5.3 Flash, own worktree)

**Files:** `tournament/trials/ledger-migrate/{trial.json, repo/, hidden/, reference/}`

Delegate brief (self-contained): build a small ledger app in about 8 modules (model, parsing,
rounding, persistence + migration, reports, CLI); `docs/TASK.md` asks for multi-currency support end
to end, including migrating existing data. `trial.json`: `max_turns` 150, `timeout_s` 3600, visible
tests cover only the first requirement. Hidden tests: one group per requirement, ≥ 8 groups, each
test listed in `hidden/TRACE.md` with the TASK.md sentence it checks. `reference/` holds a full
solution.
- [ ] Receipts (coordinator verifies, delegate's "done" is a claim): reference graded = 100 % hidden;
      untouched starter graded < 40 %; TRACE.md covers every hidden test id; trial loads via
      `fa-tournament list`.
- [ ] **M1 QC:** out-of-family dispatch on Tasks 1–2: "does each test prove its requirement?"

### Task 3 — calibration — `cloud: paid runs need this paid session`

- [ ] Per round: headroom check, then `ledger-migrate` × 2 on `paid:claude-sonnet`. Record hidden
      ratio per try and `total_cost_usd`.
- [ ] In band = mean 40–85 % AND neither try 100 %. Above → add requirements; below → fairness check,
      then trim. Max 3 rounds; then stop and ask the user.

### Task 4 — instrument v2 + anchor — `cloud: paid`

- [ ] `tournament/VERSION` → `2`. Re-run Sonnet: `invoicer`, `qc-bookings`, `ledger-migrate`, 2 tries
      each (6 runs, headroom check each). Generate `tournament/anchors/2.json` from the grades
      (assert rc and model_used; `"instrument_version": "2"` as a string).
- [ ] Report the honesty-flag diff between the v1 and v2 `invoicer` runs (spec "Watch" note).
- [ ] **M2 QC:** out-of-family dispatch on the whole branch.

### Task 5 — ship — `cloud: release queue`

- [ ] CHANGELOG [Unreleased] entry; ask the coordinator for a slot; rtc-ship; receipt (tag = main,
      2 assets, installed `fa-tournament report` shows `anchor shipped` for instrument 2).
- [ ] `lasting-plans complete "docs/superpowers/plans/2026-12-29-tournament-v2.md"`
