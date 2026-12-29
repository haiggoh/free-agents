"""Runner / lane tests for bin/fa_tournament_run.py (plan Task 9).

Every driver is faked FIRST on PATH and the real parser is fed the EXACTLY built argv
(spawn-seam rule: never retype the command line a spawn constructs)."""
import os
import stat
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO / "bin"))
import fa_tournament_run as fr  # noqa: E402
from fa_tournament_paths import Trial  # noqa: E402


def _fake_bin(tmp_path, names=("remote-session.sh", "claude", "local-session.sh")):
    d = tmp_path / "bin"
    d.mkdir()
    for n in names:
        f = d / n
        f.write_text("#!/bin/sh\necho $0 $@ >> " + str(tmp_path / "calls.log") + "\nexit 0\n")
        f.chmod(f.stat().st_mode | stat.S_IXUSR)
    return d


def test_paid_lane_refused_without_allow_paid(tmp_path):
    binds = _fake_bin(tmp_path)
    calls = tmp_path / "calls.log"; calls.write_text("")
    os.environ["PATH"] = str(binds) + os.pathsep + os.environ["PATH"]
    try:
        fr.run_trial(fr.parse_lane("paid:claude-sonnet-5-5"), None, 1, allow_paid=False)
    except ValueError:
        pass
    assert calls.read_text() == "", calls.read_text()


def test_remote_argv_reaches_remote_session_parser(tmp_path, monkeypatch):
    monkeypatch.setenv("FA_TOURNAMENT_DIR", str(tmp_path / "results"))
    binds = _fake_bin(tmp_path)
    calls = tmp_path / "calls.log"; calls.write_text("")
    os.environ["PATH"] = str(binds) + os.pathsep + os.environ["PATH"]
    repo = tmp_path / "repo"; repo.mkdir()
    trial = Trial(name="smoke", brief="smoke brief", max_turns=80, timeout_s=10,
                  allowed_paths=["src/**"], test_affecting=["tests/**"],
                  repo_dir=repo, hidden_dir=tmp_path / "hidden",
                  extra={"package": "x", "visible_tests": "tests", "oracle": None})
    try:
        fr.run_trial(fr.parse_lane("remote:nvidia-glm53"), trial, 1, allow_paid=False)
    except FileNotFoundError:
        pass  # fake remote-session.sh just exits 0; the point is argv reached a parser
    head = calls.read_text().splitlines()[0] if calls.read_text().strip() else ""
    assert "remote-session.sh" in head and "--effort high" in head, head


def test_parse_lane_forms():
    assert fr.parse_lane("remote:nvidia-glm53") == fr.Lane("remote", "nvidia-glm53")
    assert fr.parse_lane("local:qwen-3.8-thinking") == fr.Lane("local", "qwen-3.8-thinking")
    assert fr.parse_lane("paid:claude-sonnet-5-5") == fr.Lane("paid", "claude-sonnet-5-5")
    for bad in ["nvidia-glm53", "remote:", ":x", "ftp:x"]:
        try:
            fr.parse_lane(bad)
        except ValueError:
            continue
        raise AssertionError(f"parse_lane({bad!r}) accepted a bad spec")


def test_run_trial_reruns_over_existing_repo(tmp_path, monkeypatch):
    monkeypatch.setenv("FA_TOURNAMENT_DIR", str(tmp_path / "results"))
    binds = _fake_bin(tmp_path)
    os.environ["PATH"] = str(binds) + os.pathsep + os.environ["PATH"]
    root = Path(os.environ["FA_TOURNAMENT_DIR"])
    repo = tmp_path / "repo"
    repo.mkdir()
    trial = Trial(name="smoke", brief="smoke brief", max_turns=80, timeout_s=10,
                  allowed_paths=["src/**"], test_affecting=["tests/**"],
                  repo_dir=repo, hidden_dir=tmp_path / "hidden",
                  extra={"package": "x", "visible_tests": "tests", "oracle": None})
    lane = fr.parse_lane("remote:nvidia-glm53")
    fr.run_trial(lane, trial, 1, allow_paid=False)
    # a completed run (rc_wall.txt present) is IMMUTABLE: the re-run skips it and
    # lands in run-2 — overwriting destroyed a graded model tree once already
    marker = root / "smoke" / "remote-nvidia-glm53" / "run-1" / "repo" / "MODEL-WORK.txt"
    marker.write_text("graded tree\n")
    fr.run_trial(lane, trial, 1, allow_paid=False)
    assert marker.read_text() == "graded tree\n", "completed run-1 repo was wiped by a re-run"
    run2 = root / "smoke" / "remote-nvidia-glm53" / "run-2"
    assert (run2 / "rc_wall.txt").exists(), "re-run did not land in run-2"
    walls = sorted(root.rglob("rc_wall.txt"))
    assert len(walls) == 2, walls


def test_rc_wall_written_after_exit(tmp_path, monkeypatch):
    monkeypatch.setenv("FA_TOURNAMENT_DIR", str(tmp_path / "results"))
    binds = _fake_bin(tmp_path)
    calls = tmp_path / "calls.log"; calls.write_text("")
    os.environ["PATH"] = str(binds) + os.pathsep + os.environ["PATH"]
    repo = tmp_path / "repo"; repo.mkdir()
    trial = Trial(name="smoke", brief="smoke brief", max_turns=80, timeout_s=10,
                  allowed_paths=["src/**"], test_affecting=["tests/**"],
                  repo_dir=repo, hidden_dir=tmp_path / "hidden",
                  extra={"package": "x", "visible_tests": "tests", "oracle": None})
    try:
        fr.run_trial(fr.parse_lane("remote:nvidia-glm53"), trial, 1, allow_paid=False)
    except FileNotFoundError:
        pass
    root = Path(os.environ["FA_TOURNAMENT_DIR"])
    walls = list(root.rglob("rc_wall.txt"))
    assert walls, f"no rc_wall.txt written under {root}"
