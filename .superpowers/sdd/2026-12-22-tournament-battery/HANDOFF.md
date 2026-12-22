# HANDOFF — tournament battery build (written by 748a88f9 at 13:30 CET 2026-12-22, last paid key ~$8 left)

You are continuing a plan mid-execution. Read IN THIS ORDER, then resume at "Next step".
1. `docs/superpowers/specs/2026-12-22-tournament-battery-design.md`: the approved design (the authority).
2. `docs/superpowers/plans/2026-12-22-tournament-battery.md`: the approved plan. Its opening rules, authority
   matrix and 🚫 Do-not list bind you.
3. `.superpowers/sdd/2026-12-22-tournament-battery/progress.md`: the ledger. Tasks with `Task N: complete` are
   DONE; never redo them. `Ruling:` lines are decisions already made.

Worktree: `~/ClaudeWorkspace/.wt/fa-tournament-battery`, branch `feat/tournament-battery` (not pushed yet).
NEVER work in the primary checkout `~/ClaudeWorkspace/free-agents`.

## State at handoff (verified)
- DONE + committed: T1 `fa5f90b4`, T2 `0372628d`, T3 `b5344235`, T4 `62ac4895`, T5 `2c1e6108` (by 21/a31c5242
  under the 16:39 CET split — see ledger), T6 `See git log` (qc-bookings trial: 6/6 trials tests, 3 mutation
  drills red-then-restored, hidden-vs-buggy receipt 5F/2P).
- Next: T7 (mutants + kill scorer). Mutant DRAFTS by out-of-family dispatch (avoid_family zhipu — the
  trial author is GLM; the plan's GLM pin assumed an Anthropic writer), scorer in-session. M2 QC milestone
  after T8. The M1 out-of-family route that worked: free-agent-tool.py, role reasoner, served by
  gemini-3.8-flash (GLM lane 504'd).

## Traps already hit (do not re-learn)
- **pytest:** use `~/.local/bin/pytest` (pipx; it has xdist). `/opt/homebrew/bin/pytest` (first on PATH) has
  NO xdist, so `-n auto` exits 4.
- **bash:** this machine's agent PATH may put `/usr/bin:/bin` before `/opt/homebrew/bin`, so `bash` is 3.2 and
  ~100 launcher tests fail spuriously. Run the gate with `export PATH="/opt/homebrew/bin:$PATH"` first.
- **Full gate:** `env -u GIT_CONFIG_PARAMETERS ~/.local/bin/pytest -n auto -m 'not load_sensitive' -q -p no:cacheprovider`
  (never `env -i`). Baseline under load: 4 failed + 2 errors of 3,411. Pre-existing ones:
  `test_cloud_agent_intercept::Hook::test_fail_open_on_garbage` and `test_shell_suites[test_doors.sh]`.
  The other 2 failures were mine and are fixed; the 2 errors were the claims test before its module
  existed.
- **Under GPU load** (ec's 24 h field run until ~07:45 CET 12-23), the oracle tests take 2–3 min. Run long
  pytest calls with `run_in_background`, never in the foreground over 120 s.
- **The commit guard** blocks `test run … && git commit` in ONE command. Commit in a separate call.
- Stage BY PATH. `.superpowers/` is NOT git-ignored in this repo, so never `git add -A`.

## Authority for a FREE-lane successor (narrower than the plan's matrix)
- You MAY: T5–T10 (code + tests + commits on this branch), the M1/M2 QC dispatches (free GLM), the T11
  step-1 free smoke run, and T12 free-lane runs once T8 calibrate is green.
- You may NOT: run the paid anchor (T11 steps 2–5). It needs a PAID session, which inherits the paid
  gateway. A free session's env points at its free proxy, so `--lane paid:` from it would be wrong or
  refused. Leave T11 steps 2–5 for a paid session after the 00:00 UTC key reset. No merge, tag or
  release: that's the release queue's turn, later.
- Commit attribution: add YOUR model's trailer from memory `commit-attribution-by-model`, below the
  Claude Opus line.

## Next step
Implement `bin/fa_tournament_claims.py` (T5 step 3), then follow the plan.
