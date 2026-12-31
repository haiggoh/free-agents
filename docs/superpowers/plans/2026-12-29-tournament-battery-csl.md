# Model tournament battery + csl row Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Make the model-tournament battery exam a first-class, findable instrument: a repo-resident runner, a how-to doc, and a `csl` 🏆 action row.

**Architecture:** Port the live-validated battery driver (proven 2026-12-28/29 on NVIDIA direct AND the fa-broker paid lane) into `harness/tournament/run_battery.py`; document the instrument in `docs/tournament-battery.md`; add a `tool:tournament` screen to the picker with three actions. Receipts stay in `~/.claude/logs/tournament-*/` (machine-local, never in the repo).

**Tech Stack:** Python 3 stdlib + the repo's existing `bin/tournament_suite.py` + `rate_limiter.py`; bash `csl`/picker TUI (`session_picker_model.py`); pytest.

**Spec (approved in conversation 2026-12-29, short design):** instruments move into the repo; receipts stay in the logs tree; csl gets the visible door — harness/tournament runner + docs/tournament-battery.md + csl 🏆 row ("run battery exam on a model…" / "latest results" / "open how-to"). Non-goals: no Stage-A session-trial or probe automation; no new providers; receipts machine-local. NOTE: this file is the machine-local master; the repo copy lands in `docs/superpowers/plans/` in Task 0.

## Global Constraints

- Repo: `~/ClaudeWorkspace/free-agents`, work on a worktree branch (`git worktree add ~/ClaudeWorkspace/la-<topic> -b <branch>`; canonical checkout stays on main).
- COORDINATION GATE: agree file boundaries with the `feat/tournament-battery` (fa-tournament-battery-ea) owner BEFORE creating repo files; message the coordinator (748a88f9) before any full test gate or ship.
- No literal `/Users/…` home paths in shipped content — `Path.home()` / `~` only.
- Every script supports `--help`; unknown flag exits non-zero with a usage line.
- Battery run identity: every result line and receipt embeds the tasks-file sha256 (first 8 chars).
- NVIDIA-bound requests only (`"nvidia" in api_base`) take a `rate_limiter.py acquire` slot first.
- Commits: trailer `Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>` then `Co-Authored-By: GLM 5.3 <noreply@z.ai>`.
- Ship = version bump in every surface + CHANGELOG entry, then coordinator-gated rtc-ship.

## Review Focus

1. Retired/unreachable model id (HTTP 410/404/504): the runner reports the error PER TASK and continues — a lane outage must never abort the remaining tasks. (Test: Task 1 fake `_post` raising HTTPError.)
2. A non-NVIDIA `--api-base` must NOT consume limiter slots. (Test: Task 1 asserts acquire not called.)
3. Missing/unreadable `--api-key-file`: exit non-zero naming the file, never fall through. (Test: Task 1.)
4. csl action-key collision: `check_action_table` fails loudly; the test plants the new rows and asserts no collision.
5. Receipt clobber: a re-run into an existing `<out>/results.json` must not overwrite — timestamped suffix instead. (Test: Task 1.)

---

### Task 0: Coordination + repo docs landing

**Files:** Create: `docs/superpowers/plans/2026-12-29-tournament-battery-csl.md` (copy of this file), `docs/superpowers/specs/2026-12-29-tournament-battery-csl-design.md` (the approved short design).

- [ ] Step 1: Message the fa-tournament-battery-ea owner with this plan's file list (`harness/tournament/run_battery.py`, `docs/tournament-battery.md`, picker rows in `bin/session_picker_model.py`, tests) and agree boundaries — especially whether the streaming battery driver belongs to their branch.
- [ ] Step 2: Create the worktree branch per agreement (own branch `feat/tournament-battery-csl` unless the owner says fold into theirs), copy this plan + a short design doc in, commit ("docs: tournament battery plan + design").

### Task 1: `harness/tournament/run_battery.py`

**Files:** Create: `harness/tournament/run_battery.py`; Test: `tests/test_tournament_battery_runner.py`.

**Interfaces:**
- Consumes: `tournament_suite.run_suite(port, model_id, tasks_path, timeout_s, max_tokens, api_base, api_key, only)` and `tournament_suite.suite_sha(path)`; `rate_limiter.py` via subprocess when `"nvidia" in api_base` (port the `nv_limited` wrapper inline; delete the worktree dependency).
- Produces: `main(argv) -> int`; receipts `<out>/results.json` (the run_suite envelope); summary line `"<alias>: code=… tools=… extract=… longctx=… reason=… sha <sha8> tasks=N"` on stdout; per-task lines with score/status/latency/out_tokens.

- [ ] **Step 1: Write failing tests** — (a) defaults resolve to the frozen `config/tournament-suite/tasks.json` and print its sha8; (b) `_post` wrapper calls limiter acquire iff api_base contains "nvidia" (monkeypatch the limiter runner); (c) HTTPError from `_post` yields a completed run whose tasks carry `status="runtime-error"`; (d) missing key file → SystemExit naming the path; (e) existing `results.json` in `--out` is preserved and a suffixed copy is written.
- [ ] **Step 2: Run** `python3 -m pytest tests/test_tournament_battery_runner.py -q` — Expected: FAIL (module missing).
- [ ] **Step 3: Implement** by porting the working driver `~/.claude/logs/tournament-kimi-2026-12-28/kimi_qc_rerun.py` (validated on both lanes 2026-12-28/29): argparse with `--model --api-base --api-key-file --alias --timeout 2400 --max-tokens 16384 --only --out`; alias defaults to the model id's basename.
- [ ] **Step 4: Run** the test file — Expected: PASS; then `python3 harness/tournament/run_battery.py --help` — Expected: usage text, exit 0.
- [ ] **Step 5: Commit** ("feat(tournament): repo-resident battery runner").

### Task 2: `docs/tournament-battery.md`

**Files:** Create: `docs/tournament-battery.md`. Modify: repo README/docs index if one lists docs (check `ls docs/` at execution).

- [ ] **Step 1: Write the how-to** with exactly these sections: What the battery is (5 dims × 4 frozen tasks; graders pytest/json_exact/exact/contains/tool_chain); run identity = tasks-file sha (current `c816c7cb` for v1; v2 file named); How to run (Task 1 CLI, both lanes: NVIDIA direct with `~/.api_keys/nvidia`, fa-broker paid/free routes with the broker key, generous-budget conventions 900–2400 s / 16384 tokens); Reading results (per-dim means, statuses ok/wrong/parse-error/timeout/truncated/runtime-error, INVALID-as-ranking rule for congestion shapes); Receipts (`~/.claude/logs/tournament-*/`, results.json envelope) + pointer to `docs/tournament-nvidia-2026-12.md` for history and to the machine-local harness scripts still living there.
- [ ] **Step 2: Verify every command in the doc runs** (the --help line, one real invocation against a cheap lane or `--only code-01` dry shape) — Expected: documented flags all exist.
- [ ] **Step 3: Commit** ("docs(tournament): battery how-to").

### Task 3: csl 🏆 row + tournament screen

**Files:** Modify: `bin/session_picker_model.py` (entry row near the existing tools rows, e.g. line 2865's `tool:report` Action; new `Nav("tool:tournament")` handler + screen mirroring the minimal `tool:report` screen); Test: `tests/test_picker_tournament_row.py`.

**Interfaces:**
- Consumes: `Action(key, label, lambda: Nav("tool:<name>"), section="tools")` + `check_action_table(actions)` (line 170) for key-uniqueness validation; the existing tool-screen routing (`Nav("tool:<name>")` dispatch).
- Produces: a `tool:tournament` screen with exactly three actions — `r` Run battery exam on a model… (prompts for model id + lane per the `tool:keys:login` input pattern, then shells out to `harness/tournament/run_battery.py` with limiter defaults and prints the receipt path), `l` Show latest results (newest `~/.claude/logs/tournament-*/results.json`, prints the summary line), `h` Open the how-to doc ($PAGER on `docs/tournament-battery.md`). Entry row: label `🏆 Model tournament — battery exams, results, how-to`, section `"tools"`, key `T` (verify uniqueness; if `check_action_table` rejects, take the next free letter and note it in the commit message).

- [ ] **Step 1: Write failing test** — build the picker's actions table, assert: exactly one action Navigates to `tool:tournament`; its section is `"tools"`; `check_action_table` over the full table raises nothing; the tournament screen exposes exactly the three Nav targets above.
- [ ] **Step 2: Run** `python3 -m pytest tests/test_picker_tournament_row.py -q` — Expected: FAIL.
- [ ] **Step 3: Implement** the entry row + screen (house menu grammar: numbers/letters are actions, `b` back on the sub-screen).
- [ ] **Step 4: Run** the new test + the picker's existing test files — Expected: PASS (no regressions).
- [ ] **Step 5: Commit** ("feat(csl): model tournament action row").

### Task 4: Version + CHANGELOG + coordinator-gated ship

**Files:** Modify: `free-agents` version surfaces (plugin.json + CHANGELOG top entry — `grep -rn` the current version at execution to catch every surface), `CHANGELOG.md`.

- [ ] **Step 1: Bump version everywhere it is stated; CHANGELOG entry "Model tournament battery runner + csl row" saying what changed and why.**
- [ ] **Step 2: Full suite** (`python3 -m pytest -n auto -q` from the worktree; bootstrap venv from lockfile first per repo convention).
- [ ] **Step 3: Message the coordinator** (748a88f9): boundary agreement done, suite green — request the ship slot; then rtc-ship per the repo's release mode; after tag push verify update visibility (get-haiggoh plan), refresh installed copy, dogfood the csl row.

