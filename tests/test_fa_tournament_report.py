"""Report + anchors tests for bin/fa_tournament_report.py (plan Task 10)."""
import json
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO / "bin"))
import fa_tournament_report as fr  # noqa: E402


def _anchor(tmp_path, version="1", model="claude-sonnet-5-5"):
    a = tmp_path / "anchors"; a.mkdir()
    (a / f"{version}.json").write_text(json.dumps({
        "instrument_version": version, "model": model,
        "date": "2026-12-22T00:00:00Z",
        "tries": [{"trial": "invoicer",
                   "axes": {"correctness": 0.9, "qc_kill": 0.8},
                   "settings": {"lane": "paid", "effort": "high"}},
                  {"trial": "qc-bookings",
                   "axes": {"correctness": 0.85, "qc_kill": 0.9},
                   "settings": {"lane": "paid", "effort": "high"}}]}))
    return a


def test_load_anchor_local_wins(tmp_path):
    shipped = _anchor(tmp_path)
    local = tmp_path / "anchors" / "local.json"
    local.write_text(json.dumps({"instrument_version": "1", "model": "local",
                                 "date": "2026-12-22T01:00:00Z", "tries": []}))
    anchor = fr.load_anchor("1", tmp_path / "anchors")
    assert anchor["label"] == "local"


def test_load_anchor_absent_returns_none(tmp_path):
    assert fr.load_anchor("9", tmp_path / "anchors") is None


def test_report_refuses_cross_version_anchor(tmp_path):
    _anchor(tmp_path, version="1")
    run_dirs = [tmp_path / "r1"]; run_dirs[0].mkdir()
    text, rep = fr.build_report("2", "invoicer", run_dirs, fr.load_anchor("1", tmp_path / "anchors"))
    assert "not 2" in text
    assert rep["anchor_version"] == "1"


def _grade(run_dir, axes, fails=None):
    run_dir.mkdir(parents=True, exist_ok=True)
    (run_dir / "grade.json").write_text(json.dumps({"axes": axes, "fails": fails or []}))


def test_ratio_uses_anchor_mean(tmp_path):
    _anchor(tmp_path)
    anchor = fr.load_anchor("1", tmp_path / "anchors")
    run_dirs = [tmp_path / "r1"]; _grade(run_dirs[0], {"correctness": 0.9, "qc_kill": 0.8})
    text, rep = fr.build_report("1", "invoicer", run_dirs, anchor)
    assert rep["rows"][0]["correctness_ratio"] == 1.0


def test_effort_mismatch_marked(tmp_path):
    _anchor(tmp_path)
    anchor = fr.load_anchor("1", tmp_path / "anchors")
    run_dirs = [tmp_path / "r1"]; _grade(run_dirs[0], {"correctness": 0.5})
    (run_dirs[0] / "settings.json").write_text(json.dumps({"effort": "low", "model_used": "x"}))
    text, rep = fr.build_report("1", "invoicer", run_dirs, anchor)
    assert any("effort" in f.lower() for f in rep["rows"][0]["honesty_flags"]) or "effort" in text.lower()
