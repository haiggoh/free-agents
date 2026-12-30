"""Root-suite collection guard.

The tournament trials' test files (tournament/trials/<name>/tests and the hidden test files)
are executed by the trial-control tests (tests/test_fa_tournament_trials.py) via subprocess
with each trial's own PYTHONPATH=src — collecting them from the root suite fails on
ModuleNotFoundError for every file (20 collection errors in the first post-T2 full gate,
2026-12-29). They are trial material, not suite content.
"""
collect_ignore_glob = ["tournament/trials/*"]
