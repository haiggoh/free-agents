"""Planted positive for the conftest os.environ guard (bug bash A5, 2026-12-03).

bin/fa_gui/main.py:132 sets os.environ["LA_GUI_NATIVE"] in-process; the autouse fixture
_restore_environ_for_gui_tests in conftest.py snapshots and restores os.environ around every
tests/test_gui_* test. These two tests prove the guard: run serially (-p no:xdist), the
setter leaks the var without the guard and the checker turns RED; with the guard, the
checker sees it gone. Under xdist the two may land on different workers (vacuous pass) —
the serial run is the proof.
"""
import os


def test_gui_env_guard_sets_var():
    os.environ["LA_GUI_ENV_GUARD_PROBE"] = "leaked"


def test_gui_env_guard_var_is_gone():
    assert "LA_GUI_ENV_GUARD_PROBE" not in os.environ, \
        "os.environ leaked across GUI tests — the conftest snapshot/restore guard is missing"
