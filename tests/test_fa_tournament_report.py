"""Report + anchors tests for bin/fa_tournament_report.py (plan Task 10)."""
import json
import os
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


def test_real_grade_shape_hidden_and_qc(tmp_path):
    # the REAL grade_run shape: correctness from hidden [p,t], qc_kill from qc.killed/total —
    # the first implementation read visible->correctness and hidden->qc_kill, printing the
    # model's own test pass-rate as its kill score
    anchor = _anchor(tmp_path)
    a = fr.load_anchor("1", tmp_path / "anchors")
    rd = tmp_path / "r1"; rd.mkdir()
    (rd / "grade.json").write_text(json.dumps({
        "visible": [18, 18], "hidden": [7, 8],
        "qc": {"killed": 13, "total": 14, "false_alarms": 0, "flags": []}}))
    (rd / "settings.json").write_text(json.dumps({"effort": "high", "model_used": "m", "rc": 0}))
    text, rep = fr.build_report("1", "invoicer", [rd], a)
    row = rep["rows"][0]
    assert row["correctness_raw"] == 0.875, row          # 7/8 hidden, NOT visible 18/18
    assert row["qc_kill_raw"] == 13 / 14, row            # 13/14 mutants, NOT hidden ratio


def test_spawn_refused_runs_excluded_from_rows(tmp_path):
    anchor = _anchor(tmp_path)
    a = fr.load_anchor("1", tmp_path / "anchors")
    rd = tmp_path / "r1"; rd.mkdir()
    (rd / "grade.json").write_text(json.dumps({"visible": [5, 5], "hidden": [2, 8],
                                               "qc": {"killed": 4, "total": 14}}))
    (rd / "settings.json").write_text(json.dumps({"effort": "high", "model_used": "", "rc": 2}))
    text, rep = fr.build_report("1", "invoicer", [rd], a)
    assert rep["rows"] == [] and len(rep["excluded"]) == 1
    assert "excluded 1 run" in text


def test_the_cli_report_finds_the_anchor_shipped_with_the_plugin(tmp_path):
    """2026-12-29: `fa-tournament report` looked only in <results_root>/anchors, so the anchor shipped in
    the repo's tournament/anchors/<version>.json was never found ("anchor none") — the paid anchor
    run could never reach a report. A local anchor still wins; the shipped one is the fallback."""
    import shutil
    import subprocess
    import sys
    repo = Path(__file__).resolve().parent.parent
    version = (repo / "tournament" / "VERSION").read_text().strip()
    assert (repo / "tournament" / "anchors" / f"{version}.json").exists(), "no shipped anchor to find"
    run = tmp_path / "results" / "invoicer" / "paid-x" / "run-1"
    run.mkdir(parents=True)
    (run / "grade.json").write_text(json.dumps({"trial": "invoicer", "instrument_version": version,
                                                "visible": [1, 1], "hidden": [1, 1]}))
    (run / "settings.json").write_text(json.dumps({"lane": "paid:x", "rc": 0, "model_used": "x"}))
    (run / "rc_wall.txt").write_text("0\n")
    r = subprocess.run([sys.executable, str(repo / "bin" / "fa-tournament"), "report", "--trial", "invoicer"],
                       env={**os.environ, "FA_TOURNAMENT_DIR": str(tmp_path / "results")},
                       capture_output=True, text=True, timeout=60)
    head = r.stdout.splitlines()[0] if r.stdout else r.stderr
    assert "anchor none" not in head and "shipped" in head, head
