#!/usr/bin/env python3
"""The pre-flight GUI lane must not go green on skips (final review finding 1, 2027-01-01).

The GUI-lane files skip when nicegui/playwright are missing, which is right for the main gate
(its interpreter has no GUI deps) and wrong for pre-flight's GUI lane: a broken GUI venv would
pass that lane with every assertion unexecuted. pre-flight sets FA_REQUIRE_GUI=1 for the lane,
and tests/lib/gui_deps.require() then raises instead of skipping. Runs with the main gate's
interpreter, which has no nicegui — exactly the broken-venv case.
"""
import importlib.util
import os
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
LANE_FILES = ["tests/test_gui_browser.py", "tests/test_gui_main_args.py"]


def _run(path, require):
    env = {k: v for k, v in os.environ.items() if not k.startswith("PYTEST_")}
    env.pop("FA_REQUIRE_GUI", None)
    if require:
        env["FA_REQUIRE_GUI"] = "1"
    return subprocess.run([sys.executable, "-m", "pytest", "-q", "-p", "no:cacheprovider", path],
                          cwd=ROOT, env=env, capture_output=True, text=True, timeout=120)


@pytest.mark.skipif(importlib.util.find_spec("nicegui") is not None,
                    reason="needs an interpreter WITHOUT nicegui (the broken-venv case)")
@pytest.mark.parametrize("path", LANE_FILES)
def test_lane_file_errors_instead_of_skipping_when_required(path):
    r = _run(path, require=True)
    assert r.returncode != 0, f"{path} passed with FA_REQUIRE_GUI=1 and no nicegui:\n{r.stdout[-800:]}"
    assert "FA_REQUIRE_GUI" in r.stdout + r.stderr


@pytest.mark.skipif(importlib.util.find_spec("nicegui") is not None,
                    reason="needs an interpreter WITHOUT nicegui")
@pytest.mark.parametrize("path", LANE_FILES)
def test_lane_file_still_skips_in_the_main_gate(path):
    r = _run(path, require=False)
    # a module-level skip collects nothing: pytest exits 5 ("no tests ran"), still not a failure
    assert r.returncode in (0, 5) and "skipped" in r.stdout, r.stdout[-800:]


def test_preflight_sets_require_for_the_gui_lane():
    src = (ROOT / ".rtc" / "pre-flight.sh").read_text()
    line = next(ln for ln in src.splitlines() if "run_gate gui" in ln)
    assert "FA_REQUIRE_GUI=1" in line, line
