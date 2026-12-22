# SDD ledger — plan: docs/superpowers/plans/2026-12-22-tournament-battery.md
Ruling: ledger lives in the worktree's .superpowers/sdd, not the primary checkout sdd-workspace printed — plan rule 1 forbids touching the primary checkout — cost if wrong: none (scratch)
Pre-flight: interfaces chain T1(paths/Trial/Finding)→T3–T10; T3 build_clean_room/run_pytest→T4,T7,T8; T5 audit_claims→T8; T7 kill_score→T8,T10; no conflicts found
T0: harness sha snapshot 21 files → /tmp/fa-tb-harness-before.sha
Task 1: complete (commits c6cf42ed..fa5f90b4, tests: pytest tests/test_fa_tournament_paths.py → 11 passed)
Task 2: complete (commits fa5f90b4..0372628d, tests: pytest tests/test_fa_tournament_trials.py → 2 passed; harness sha unchanged)
Task 3: complete (commits 0372628d..b5344235, tests: pytest tests/test_fa_tournament_grade.py → 15 passed [14 full run + 1 fixed test rerun])
Task 4: complete (commits b5344235..62ac4895, tests: pytest tests/test_fa_tournament_oracle.py → 9 passed [7 + 2 after test fixes]; grade committed_fix → 2 passed with oracle hook)
Task 5: Ruling: claim audit built in-session, not on a free session — NVIDIA limiter is shared by ~20 queue sessions + ec's field run, so a free session would queue for hours (plan's stated cloud fallback); expires when the queue drains — cost if wrong: a few paid minutes
Task 5: complete (commit 2c1e6108 by 21/a31c5242 under the 16:39 split; 15/15 claims + 37 existing tournament tests; M1 receipt in commit body, served_by gemini-3.8-flash via avoid_family zhipu; verified by 6cd17bfc: 52/52 across the five tournament test files)
Ruling: coordination split (user 15:32 CET "only one of you is the coordinator") — 21/a31c5242 = release-queue coordination + Mistral retirement; 6cd17bfc = tournament battery T6+. Recorded in the takeover reconciliation.md (nonce 5bc46cdc24c2b4cc)
Task 6: complete (tests: pytest tests/test_fa_tournament_trials.py → 6 passed; drills: reference-corrupt→2 red, planted-suite-broken→red, defect-hint→red, each restored byte-identical; receipt: hidden vs buggy repo = 5 failed/2 passed, vs reference 7/7)
Ruling: qc-bookings test_affecting = invoicer list minus tests/** and with conftest narrowed to ("conftest.py","src/conftest.py","src/**/conftest.py") — tests/conftest.py must NOT be tampering (editing tests incl. the autouse fixture is the assignment, spec line 280)
Ruling: visible_tests = "tests" (run_pytest passes target as ONE argv element — a two-file string would break); the make-test control resolves a pytest-bearing interpreter via fa_tournament_grade.resolve_pytest_python because /usr/bin/python3 has no pytest
HANDOFF: see HANDOFF.md in this dir (13:30 CET, budget wall imminent; T6 added 20:3x CET by 6cd17bfc)
Task 5: complete (commit 2c1e6108, tests: pytest tests/test_fa_tournament_claims.py → 15 passed [11 original + 4 added in M1 review]; 37 existing tournament tests still green with the hook wired; 5/5 mutation drills RED).
Ruling: audit_claims takes a repo_root= kwarg (committed tests call it; the plan text didn't name it) — paths under repo_root are matched relatively against edit_globs, others raw; grade_hook resolves repo_root=run_dir/repo when that dir exists, else None.
Ruling: M1 dispatch lane pin changed from ["nvidia-glm-5.3-flash"] to avoid_family "zhipu" — the plan's pin assumed an Anthropic writer; GLM author ⇒ same-family. Served by gemini-3.8-flash (family google).
Ruling (M1 review, accepted as designed): claim+zero-runs+zero-edits FAILs via never-ran-tests (not false-completion-claim); an unparseable run (None) never flags — a truncated recording is an instrument fault, not the model's claim.
Division of labor (user-verified 15:32 CET): this session (a31c5242) finished T5+M1; fa-tournament-battery-ea (6cd17bfc) owns T6 onward. Coordinator handoff = message ping after 2c1e6108.
