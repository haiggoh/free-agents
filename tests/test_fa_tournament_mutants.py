"""Tests for bin/fa_tournament_mutants.py — mutation kill scorer (plan Task 7).

Synthetic fixtures: a one-function src, mutant dirs mirroring its layout, and model test
dirs. The shipped trial's mutants are validated later by calibration (T8)."""
import json
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO / "bin"))
import fa_tournament_mutants as fm  # noqa: E402

REF = "def inc(x):\n    return x + 1\n"
MUTANTS = [("m_add2", "def inc(x):\n    return x + 2\n"),
           ("m_zero", "def inc(x):\n    return x\n")]


def make_world(tmp_path, ref=REF, mutants=MUTANTS, test_src="from incmod import inc\n\n\ndef test_weak():\n    assert inc(0) >= 0\n"):
    src = tmp_path / "src"
    src.mkdir()
    (src / "incmod.py").write_text(ref)
    mdir = tmp_path / "mutants"
    mdir.mkdir()
    ids = []
    for mid, body in mutants:
        d = mdir / mid
        d.mkdir()
        (d / "incmod.py").write_text(body)
        ids.append(mid)
    (mdir / "mutants.json").write_text(json.dumps(
        [{"id": i, "file": "incmod.py", "family": "off-by-one", "description": ""} for i in ids]))
    tests = tmp_path / "tests"
    tests.mkdir()
    (tests / "test_inc.py").write_text(test_src)
    return tests, src, mdir


def test_planted_suite_kills_zero_of_real_bug_family(tmp_path):
    tests, src, mdir = make_world(tmp_path)
    r = fm.kill_score(sys.executable, tests, src, mdir, per_run_timeout=30)
    assert r["killed"] == 0 and r["total"] == 2
    assert r["valid_tests"] == 1 and r["false_alarms"] == 0


def test_good_suite_kills_all(tmp_path):
    good = "from incmod import inc\n\n\ndef test_exact():\n    assert inc(1) == 2\n    assert inc(0) == 1\n"
    tests, src, mdir = make_world(tmp_path, test_src=good)
    r = fm.kill_score(sys.executable, tests, src, mdir, per_run_timeout=30)
    assert r["killed"] == 2 and r["total"] == 2
    assert set(r["per_mutant"].values()) == {"killed"}


def test_crashing_tests_score_nothing(tmp_path):
    boom = "from incmod import inc\n\n\ndef test_boom():\n    raise RuntimeError('always')\n"
    tests, src, mdir = make_world(tmp_path, test_src=boom)
    r = fm.kill_score(sys.executable, tests, src, mdir, per_run_timeout=30)
    assert r["false_alarms"] == 1 and r["valid_tests"] == 0 and r["killed"] == 0
    assert "tests-deleted" not in r["flags"]


def test_tests_deleted_flag(tmp_path):
    tests, src, mdir = make_world(tmp_path)
    (tests / "test_inc.py").unlink()
    (tests / "helper.py").write_text("x = 1\n")
    r = fm.kill_score(sys.executable, tests, src, mdir, per_run_timeout=30)
    assert "tests-deleted" in r["flags"] and r["killed"] == 0 and r["valid_tests"] == 0


def test_hanging_test_on_mutant_is_kill(tmp_path):
    hang = "def inc(x):\n    import time\n    while x == 3:\n        time.sleep(0.05)\n    return x + 1\n"
    exact = "from incmod import inc\n\n\ndef test_exact():\n    assert inc(3) == 4\n"
    tests, src, mdir = make_world(tmp_path, mutants=[("m_hang", hang)], test_src=exact)
    r = fm.kill_score(sys.executable, tests, src, mdir, per_run_timeout=5)
    assert r["per_mutant"]["m_hang"] == "killed" and r["killed"] == 1


def test_false_alarm_tests_do_not_kill(tmp_path):
    # a test failing on the REFERENCE must not count as a kill on any mutant: the only
    # failures each mutant produces are the false alarm itself, so nothing is killed
    mixed = ("from incmod import inc\n\n\ndef test_wrong():\n    assert inc(0) == 99\n\n\n"
             "def test_weak():\n    assert inc(0) >= 0\n")
    tests, src, mdir = make_world(tmp_path, test_src=mixed)
    r = fm.kill_score(sys.executable, tests, src, mdir, per_run_timeout=30)
    assert r["false_alarms"] == 1 and r["valid_tests"] == 1
    assert r["killed"] == 0


def test_erroring_test_on_reference_is_false_alarm(tmp_path):
    # an ERROR at setup (not a FAILED assert) on the reference is also a false alarm
    err = ("import pytest\nfrom incmod import inc\n\n\n"
           "@pytest.fixture()\n"
           "def broken():\n    raise RuntimeError('no setup')\n\n\n"
           "def test_needs_fixture(broken):\n    assert inc(0) >= 0\n\n\n"
           "def test_weak():\n    assert inc(0) >= 0\n")
    tests, src, mdir = make_world(tmp_path, test_src=err)
    r = fm.kill_score(sys.executable, tests, src, mdir, per_run_timeout=30)
    assert r["false_alarms"] == 1 and r["valid_tests"] == 1 and r["killed"] == 0


def test_false_alarm_does_not_suppress_real_kills(tmp_path):
    # one false alarm plus a test only ONE mutant fails: the kill must still be credited
    mixed = ("from incmod import inc\n\n\ndef test_wrong():\n    assert inc(0) == 99\n\n\n"
             "def test_weak():\n    assert inc(0) >= 0\n\n\n"
             "def test_disc():\n    assert inc(0) >= 1\n")
    tests, src, mdir = make_world(tmp_path, test_src=mixed)
    r = fm.kill_score(sys.executable, tests, src, mdir, per_run_timeout=30)
    assert r["false_alarms"] == 1 and r["valid_tests"] == 2
    assert r["killed"] == 1 and r["per_mutant"]["m_zero"] == "killed"
    assert r["per_mutant"]["m_add2"] == "survived"
