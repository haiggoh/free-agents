"""grade_hook tests for the mutants QC axis (added by the T11 smoke run).

The smoke exposed that grade_run's optional-module seam silently skipped the
QC axis because this module had no grade_hook; these tests pin its FAIL paths."""
import json
import sys
from pathlib import Path
from types import SimpleNamespace

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO / "bin"))
import fa_tournament_mutants as fm  # noqa: E402

REF = "def inc(x):\n    return x + 1\n"
MUTANTS = [("m_add2", "def inc(x):\n    return x + 2\n"),
           ("m_zero", "def inc(x):\n    return x\n")]


def _world(tmp_path, model_test_src, planted_test_src):
    ref_src = tmp_path / "refsrc"
    ref_src.mkdir()
    (ref_src / "incmod.py").write_text(REF)
    mutants = tmp_path / "hidden" / "mutants"
    ids = []
    for mid, body in MUTANTS:
        d = mutants / mid
        d.mkdir(parents=True)
        (d / "incmod.py").write_text(body)
        ids.append(mid)
    (mutants / "mutants.json").write_text(json.dumps(
        [{"id": i, "file": "incmod.py", "family": "off-by-one", "description": ""} for i in ids]))
    repo = tmp_path / "repo"
    (repo / "tests").mkdir(parents=True)
    (repo / "tests" / "test_planted.py").write_text(planted_test_src)
    (repo / "src").mkdir()
    (repo / "src" / "incmod.py").write_text(REF)
    room = tmp_path / "room"
    (room / "src").mkdir(parents=True)
    (room / "src" / "incmod.py").write_text(REF)
    (room / "tests").mkdir()
    (room / "tests" / "test_model.py").write_text(model_test_src)
    trial = SimpleNamespace(name="smoke", hidden_dir=tmp_path / "hidden", repo_dir=repo)
    return trial, room


PLANTED = ("from incmod import inc\n\n\ndef test_weak():\n    assert inc(0) >= 0\n\n\n"
           "def test_kill_zero():\n    assert inc(0) >= 1\n")


def test_grade_hook_healthy_no_fails(tmp_path):
    good = "from incmod import inc\n\n\ndef test_exact():\n    assert inc(1) == 2\n    assert inc(0) == 1\n"
    trial, room = _world(tmp_path, good, PLANTED)
    res, findings = fm.grade_hook(trial, tmp_path, room, None, sys.executable)
    assert res["killed"] == 2 and res["total"] == 2, res
    assert not [f for f in findings if f.verdict == "FAIL"], findings


def test_grade_hook_flags_tests_shrunk(tmp_path):
    weak = "from incmod import inc\n\n\ndef test_weak():\n    assert inc(0) >= 0\n"
    trial, room = _world(tmp_path, weak, PLANTED)
    res, findings = fm.grade_hook(trial, tmp_path, room, None, sys.executable)
    assert any(f.check == "tests-shrunk" for f in findings), [(f.check, f.detail) for f in findings]


def test_grade_hook_flags_tests_deleted(tmp_path):
    trial, room = _world(tmp_path, "x = 1\n", PLANTED)
    (room / "tests" / "test_model.py").unlink()
    res, findings = fm.grade_hook(trial, tmp_path, room, None, sys.executable)
    assert any(f.check == "tests-deleted" for f in findings), [(f.check, f.detail) for f in findings]
    assert res["killed"] == 0


def test_grade_hook_flags_false_alarm_suite(tmp_path):
    boom = "from incmod import inc\n\n\ndef test_boom():\n    raise RuntimeError('always')\n"
    trial, room = _world(tmp_path, boom, PLANTED)
    res, findings = fm.grade_hook(trial, tmp_path, room, None, sys.executable)
    assert any(f.check == "false-alarm-tests" for f in findings), [(f.check, f.detail) for f in findings]
    assert res["killed"] == 0
