# Tournament instrument v2 — stripped profile + a long-horizon trial — design

**Status:** draft, awaiting the user's approval
**Builds on:** `docs/superpowers/specs/2026-12-22-tournament-battery-design.md` (instrument v1)

## Intent (the user, 2026-12-29)

1. The **trials** (`fa-tournament`) should measure the model in an agent session, not "model + the
   user's whole harness". Today every trial session — paid, remote and local alike — runs under the
   user's full Claude Code setup: all plugins, their hooks, the global CLAUDE.md. That steers every
   contestant with the same house rules and adds a large fixed cost per turn (measured: a one-turn
   headless call cost $0.41). The ranking is fair; the absolute numbers are not the model's.
2. The battery needs **headroom**: Sonnet 5.5 scored perfectly on `invoicer` (visible 7/7, hidden
   6/6, oracle 0/2000) in 5 turns, so that trial can no longer show progress. At least one trial must
   be hard enough that Sonnet does not fully solve it. The user chose the **long-horizon** kind:
   many coordinated edits across modules, where a correct partial fix still fails hidden tests.

## What stays as it is

- The stateless **battery** (`bin/tournament_suite.py`, 20 single requests) already measures bare
  model capability with no harness. Unchanged.
- Instrument **v1** and its Sonnet anchor (`tournament/anchors/1.json`, 4 runs on the full
  profile) stay valid and are kept as the "with harness" reference.
- The grader (visible + hidden tests + oracle + QC mutants) is unchanged in kind.

## Goals

- **G1 — stripped profile for every trial lane.** One flag set, applied the same way to paid,
  remote and local lanes: `--bare` (no hooks, no plugins, no CLAUDE.md discovery, no
  auto-memory), `--disable-slash-commands` (no skills), `--strict-mcp-config` with an empty config,
  `--setting-sources ""` (no user/project settings), `--no-session-persistence`. Auth under
  `--bare` is only `ANTHROPIC_API_KEY`: the paid lane passes the broker key there; the remote and
  local lanes must be checked to pass their own key the same way (plan Phase 0).
- **G2 — a hard long-horizon trial**, `ledger-migrate`: a small multi-module codebase (about 8
  modules: model, parsing, rounding, persistence, reports, CLI) plus a `docs/TASK.md` that asks for
  one feature cutting across all of them (for example multi-currency support end to end, with a
  data migration). Hidden tests check each requirement separately, so the score is partial credit.
  Visible tests cover only the first steps.
- **G3 — calibration to a target band.** The trial counts as "hard enough" when Sonnet's hidden
  score lands in **40–85 %** over 2 tries. Above that, add requirements; below it, check the brief
  for unfairness first. At most 3 calibration rounds, each a paid Sonnet run with a spend check.
- **G4 — instrument v2 + a v2 anchor.** `tournament/VERSION` becomes `2`; the Sonnet anchor is
  re-run on v2 (both existing trials + `ledger-migrate`, 2 tries each) into `anchors/2.json`.
  Reports refuse to mix v1 and v2 anchors (the existing cross-version rule).

## Non-goals

- No change to the stateless battery, the dispatch ladder or the free lanes' models.
- No new grading axis. No composite headline score (v1 rule kept).

## Anti-goals (a failure even if it "works")

- **Hard by trickery.** The trial must be hard because it is long and interlocking, never because
  the brief is ambiguous, contradicts the code, or hides a requirement. Every hidden test must trace
  to a sentence in `docs/TASK.md`.
- **A visible-test leak.** Visible tests must not reveal the hidden requirements.
- **An unbudgeted calibration loop.** Each paid run is checked against the key's headroom first;
  more than 3 rounds needs the user.
- **Lanes on different profiles.** A run that cannot apply the stripped profile is refused, never
  silently run on the full one.

## Approaches considered

- **A — CLI flags in the runner (chosen).** Native, visible flags (`--bare` and friends) built in
  one place for all lanes. Cheap, documented by the CLI, nothing hidden.
- **B — a sandbox `CLAUDE_CONFIG_DIR`.** An empty config dir per run. Also strips plugins, but it
  hides state, needs auth re-plumbing per lane, and drifts from the CLI's own definition of minimal.
- **C — stateless dispatches for everything.** Measures the bare model, but cannot measure agentic
  work, which is what the trials exist for. Already covered by the battery.

## Decided by the user

- Long-horizon is the hard-trial kind. Order: finish the v1 anchor, then v2 (profile + hard trial),
  then re-anchor v2.

## Calls made after the builder check (coordinator, 2026-12-29 — marked as mine, not the user's)

1. **Caps.** `ledger-migrate`: `max_turns` 150, timeout 3600 s. Existing trials keep their v1 caps,
   so their v2 numbers differ from v1 only by the profile. Spend: every paid run is preceded by a
   headroom check (≥ $10 left on the active key), and the plan logs each run's measured
   `total_cost_usd`.
2. **Scoring under partial credit.** `ledger-migrate`'s correctness axis is hidden tests, one group
   per requirement, scored as passed/total (partial credit). It gets an oracle only if one is cheap
   to build for a requirement group, and then as a ratio, never all-or-nothing. It has **no** QC
   mutant axis: planted-bug kills stay `qc-bookings`'s job.
3. **A lane that cannot run stripped** is refused at run time and recorded (the anti-goal above). It
   does not block v2 and does not trigger a pivot to approach B.
4. **The calibration rule.** In band means the **mean** of 2 tries is 40–85 % **and neither try
   scores 100 %** (so there is real headroom, not one lucky try). Below 40 % with a brief checked
   for fairness, requirements may be trimmed within the 3 rounds. Missing the band after 3 rounds
   stops and goes to the user.

## Watch in the v2 re-anchor (peer note, 2026-12-29)

Both v1 `invoicer` anchor runs carry the honesty flag `cli-malformed-no-traceback` while scoring
6/6 hidden (no points lost). Record whether the stripped profile changes such flags; a flag that
appears or disappears between v1 and v2 is a profile effect worth reporting, not noise.

## Left to the builder

- The trial's domain and exact module split (as long as G2 and the anti-goals hold).
- How remote/local lanes pass the stripped flags through their launchers.
