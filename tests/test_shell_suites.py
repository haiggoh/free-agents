#!/usr/bin/env python3
"""The repo's bash test suites, wired into the pytest gates (0.41.3).

The ~50 tests/*.sh suites predate the pytest gates and were never collected by them, so a
fixture could rot for weeks while every gate stayed green (measured 2026-10-23: six suites
red — one since the memguard phase-1 commit — and the promote flow that runs one of them as
its pin validator had never once executed). This module runs each suite as one pytest test,
so the ship gates exercise the whole fleet on every release.

Each suite is self-contained (its own sandbox, env pins, port guards); failures print the
suite's own output tail.
"""

import subprocess
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent))
import loadscale  # noqa: E402

TESTS = Path(__file__).resolve().parent
SUITES = sorted(str(p) for p in TESTS.glob("test_*.sh"))


def _suite_timeout() -> int:
    """Per-suite wall-clock budget scaled by current load: the fixed 600 s flaked under the
    gate's 12-way parallel load on a shared box (2026-11-22: test_backend_bin_health.sh and
    test_version_consistency.sh hit subprocess timeout). scale_for clamps at 8x."""
    return int(600 * loadscale.current_scale())

# Shell suites and modules that drive real processes / ports / PTY / pbcopy and flaked
# repeatedly in full gate runs on a loaded shared box (2026-11-12: la_evict, la_reboot,
# rapid_backend, la_evict_ports lock, picker right-click-pbcopy — at loadavg 4-7). The gate
# runs -m 'not load_sensitive' (rtc-ship.json test_cmd), so these MUST carry the mark to be
# deselected there; test_heavy_suites_and_modules_are_deselected_by_the_gate_marker pins it.
# 0.57.1: test_csl_menu.sh flaked twice in gate runs as subprocess.TimeoutExpired(600s) — the
# suite passes standalone (75/75, ~8 min) and on pristine origin/main, so it is wall-clock under
# the gate's 12-way parallel load, not a real failure (measured 2026-11-13 0.57.1 gate).
HEAVY_SUITES = ("test_la_evict.sh", "test_la_reboot.sh", "test_rapid_backend.sh", "test_csl_menu.sh",
                "test_backend_bin_health.sh",  # hotswap 60s deadline + --help SIGALRM under gate load (2026-12-03)
                "test_remote_paid_visibility.sh")  # broken-models registry visibility flaked under -n 12 + ~30 live sessions (2026-12-21 ship gate; green serially on the branch and on main)
HEAVY_MODULES = ("test_la_evict_ports.py", "test_picker_hide_toggle_state_0510.py",
                 "test_no_real_notifications_0541.py",  # spawns nested xdist + osascript
                 "test_port_alloc_lock_atomic.py", "test_port_queue_wait.py")  # wall-clock lock/wait races (2026-12-03)
# single test inside an otherwise light module (module-level function, so a mark works):
HEAVY_TESTS = ("test_moespresso_manager.py::test_a_4x_release_never_appears_as_installable",)


_PARAMS = [
    pytest.param(s, id=Path(s).name,
                 marks=pytest.mark.load_sensitive if Path(s).name in HEAVY_SUITES else ())
    for s in SUITES
]


@pytest.mark.parametrize("suite", _PARAMS)
def test_shell_suite(suite: str):
    r = subprocess.run(["bash", suite], capture_output=True, text=True, timeout=_suite_timeout())
    assert r.returncode == 0, (
        f"{Path(suite).name} failed:\n"
        f"{r.stdout[-4000:]}\n{r.stderr[-2000:]}"
    )


def _collect(args, *paths):
    r = subprocess.run([sys.executable, "-m", "pytest", "--collect-only", "-q",
                        "-p", "no:cacheprovider", *args, *paths],
                       capture_output=True, text=True, cwd=TESTS, timeout=300)
    assert r.returncode == 0, r.stderr[-2000:]
    return r.stdout


def test_heavy_suites_and_modules_are_deselected_by_the_gate_marker():
    heavy_ids = ([f"test_shell_suite[{s}]" for s in HEAVY_SUITES] + list(HEAVY_MODULES)
                 + list(HEAVY_TESTS))
    paths = ("test_shell_suites.py", *HEAVY_MODULES, "test_moespresso_manager.py")
    deselected = _collect(["-m", "not load_sensitive"], *paths)
    for hid in heavy_ids:
        assert hid not in deselected, \
            f"{hid} is still collected under -m 'not load_sensitive' — the ship gate would run it"
    everything = _collect([], *paths)
    for hid in heavy_ids:
        assert hid in everything, \
            f"control: {hid} must collect WITHOUT the mark, else the deselect assertion is vacuous"


def test_suite_timeout_scales_with_load(monkeypatch):
    monkeypatch.setattr(loadscale, "load_avg1", lambda: 1.0)
    assert _suite_timeout() == 600
    monkeypatch.setattr(loadscale, "load_avg1", lambda: 16.0)
    assert _suite_timeout() == 600 * 8   # scale_for clamps at 8x
    # M1 dispatch: the value test alone does not prove the runner USES it — pin the wiring
    # so a mutation back to a constant timeout=600 goes red.
    src = Path(__file__).read_text(encoding="utf-8")
    assert "timeout=_suite_timeout()" in src, "test_shell_suite must pass the scaled timeout"
