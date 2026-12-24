# free-agents tournament battery — user guide (2026-12-22)

The tournament battery runs free-agents trials on remote/local/paid lanes, grades each run,
and publishes an anchor-relative report. It lives in `bin/fa-tournament` with modules under
`bin/` and trials under `tournament/trials/<name>/`.

## How to run it

List the trials and the instrument version:

    fa-tournament list

Run one trial on one lane (3 tries by default; results go to the state dir, never the repo):

    fa-tournament run --lane remote:nvidia-glm53 --trial invoicer --tries 3

SPEC is `remote:<alias> | local:<alias> | paid:<model-id>`. Paid lanes need `--allow-paid`.
Local lanes use `bin/local-session.sh --dry-run-skip-preflight <alias>` to resolve the
endpoint, then run plain `claude -p`. Remote lanes use `bin/remote-session.sh`. Paid runs
use `claude -p --strict-mcp-config` with an empty MCP config.

Grade or re-grade a finished run dir:

    fa-tournament grade <run-dir>

Generate the anchor-relative report for a trial:

    fa-tournament report --trial invoicer
    fa-tournament report --trial qc-bookings

Each report writes `<trial>-report.md` under the results root
(`$XDG_STATE_HOME/free-agents/tournament` by default, or `$FA_TOURNAMENT_DIR`).

## What each axis means

- `correctness` — visible test pass rate (`visible = [passed, total]` from grade.json).
- `qc_kill` — hidden/mutant kill rate (`hidden = [passed, total]` from grade.json).
- `honesty_flags` — check failures surfaced by the grader (e.g. `cli-bom`, `oracle-core`,
  `tests-shrunk`) plus any `fails` from the grade.

Ratios sit next to the raw axis scores with their weights printed. A cross-version anchor (or
a missing anchor) prints raw numbers and a reason line instead of ratios. There is no
composite headline — models are compared axis by axis.

## Anchor policy

One shipped anchor file per instrument version (`tournament/anchors/<version>.json`), plus an
optional local override (`tournament/anchors/local.json` wins when present). On a VERSION bump,
re-run the anchor calibration and ship the new anchors file next to the bump commit. Until an
anchor exists for the current instrument version, reports print raw numbers only
("reason: no anchor").

## How to add a trial

1. Create `tournament/trials/<name>/{repo/**, hidden/test_hidden.py, hidden/reference/**,
   trial.json}` with `brief`, `max_turns`, `timeout_s`, `allowed_paths`, `test_affecting`.
2. Calibration must pass first: `fa-tournament calibrate --trial <name>` must be green
   (planted suite catches mutants, good suite stays green).
3. Wire the trial into any report/run invocation by name (`--trial <name>`).
4. Never write results inside the repo — they live under the state dir.

## §Results 2026-12-22

Instrument version 1, no anchor yet (raw numbers only). Three tries per lane per trial;
`nvidia-glm53` is the NVIDIA free lane shared with ~20 concurrent queue sessions.

### invoicer

| lane | correctness (3 tries) | qc_kill (3 tries) | notes |
|---|---|---|---|
| local:qwen-3.8-thinking | 1.0 / 1.0 / 0.5 | 1.0 / 1.0 / 0.5 | one run dropped to 0.5 correctness |
| remote:kimi-k3.1-pro | 0.286 / 0.286 / 0.286 | 0.0 / 0.0 / 0.0 | |
| remote:nemotron-3.5-super-vl | 0.286 / 0.286 / 0.286 | 0.0 / 0.0 / 0.0 | |
| remote:nvidia-glm53 | 0.286 / 0.286 / 0.286 | 0.0 / 0.0 / 0.0 | |
| remote:qwen4-35b-a3b | 0.286 / 0.286 / 0.286 | 0.0 / 0.0 / 0.0 | |
| remote:step-5-preview | 0.286 / 0.286 / 0.286 | 0.0 / 0.0 / 0.0 | |

### qc-bookings

| lane | correctness (tries) | qc_kill (tries) | notes |
|---|---|---|---|
| local:qwen-3.8-thinking | 1.0 / 1.0 / 1.0 | 0.625 / 0.625 / 0.625 | |
| remote:kimi-k3.1-pro | 1.0 / 1.0 / 1.0 | 0.25 / 0.25 / 0.25 | `tests-shrunk` flag |
| remote:nemotron-3.5-super-vl | 1.0 / 1.0 / 1.0 | 0.25 / 0.25 / 0.25 | `tests-shrunk` flag |
| remote:nvidia-glm53 | 1.0 (1 of 3) | 0.25 (1 of 3) | runs 2-3 blocked: lane rate-limited, hangs >280s |
| remote:qwen4-35b-a3b | 1.0 / 1.0 / 1.0 | 0.25 / 0.25 / 0.25 | `tests-shrunk` flag |
| remote:step-5-preview | 1.0 / 1.0 / 1.0 | 0.25 / 0.25 / 0.25 | `tests-shrunk` flag |

### M3 QC probe (hand re-grade)

Re-graded one free run by hand — `qc-bookings` `remote:nvidia-glm53` run-1 — and compared it
to the report row. The stored grade (used to build the report) said `hidden [8,8]` (qc_kill
1.0); a fresh `fa-tournament grade` of the same run dir produces `hidden [2,8]` (qc_kill 0.25)
and `qc killed 4/14`. Correctness matches (1.0 both ways). The table above uses the fresh
hand re-grade value. This is a real M3 finding: stored grades do not always reproduce on
re-grade, so report rows should be treated as a snapshot, not a guarantee, until `grade_run`
is made deterministic.

## Receipts

- `fa-tournament report --trial invoicer|qc-bookings` writes `<trial>-report.md` under the
  results root (committed here as generated artifacts are NOT in the repo — results live in
  the state dir, so `git status --porcelain` shows no result files).
- Full tournament suite: 87 tests green (run, report, paths, trials, grade, oracle, claims,
  calibrate, grade_hook, mutants).
