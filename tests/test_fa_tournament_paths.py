"""Tests for bin/fa_tournament_paths.py and the bin/fa-tournament CLI skeleton (plan Task 1)."""
import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO / "bin"))
import fa_tournament_paths as tp  # noqa: E402

CLI = REPO / "bin" / "fa-tournament"


def test_instrument_version_is_numeric():
    assert tp.instrument_version().isdigit()


def test_instrument_version_rejects_garbage(tmp_path, monkeypatch):
    (tmp_path / "VERSION").write_text("v1-beta\n")
    monkeypatch.setattr(tp, "TOURNAMENT_DIR", tmp_path)
    with pytest.raises(ValueError, match="VERSION"):
        tp.instrument_version()


def test_results_root_env_relative_aborts(monkeypatch):
    monkeypatch.setenv("FA_TOURNAMENT_DIR", "rel/dir")
    with pytest.raises(ValueError, match="FA_TOURNAMENT_DIR"):
        tp.results_root()


def test_results_root_env_absolute_used(tmp_path, monkeypatch):
    monkeypatch.setenv("FA_TOURNAMENT_DIR", str(tmp_path / "res"))
    assert tp.results_root() == tmp_path / "res"


def test_results_root_outside_repo(monkeypatch, tmp_path):
    monkeypatch.delenv("FA_TOURNAMENT_DIR", raising=False)
    monkeypatch.setenv("XDG_STATE_HOME", str(tmp_path / "state"))
    root = tp.results_root()
    assert root == tmp_path / "state" / "free-agents" / "tournament"
    assert REPO not in root.parents


def test_load_trial_reads_trial_json(tmp_path, monkeypatch):
    t = tmp_path / "trials" / "demo"
    (t / "repo").mkdir(parents=True)
    (t / "hidden").mkdir()
    (t / "trial.json").write_text(json.dumps({
        "brief": "do it", "max_turns": 80, "timeout_s": 2400,
        "allowed_paths": ["src/**"], "test_affecting": ["**/conftest.py"]}))
    monkeypatch.setattr(tp, "TOURNAMENT_DIR", tmp_path)
    tr = tp.load_trial("demo")
    assert (tr.name, tr.brief, tr.max_turns, tr.timeout_s) == ("demo", "do it", 80, 2400)
    assert tr.allowed_paths == ["src/**"] and tr.repo_dir == t / "repo" and tr.hidden_dir == t / "hidden"


def test_load_trial_unknown_name_raises(tmp_path, monkeypatch):
    monkeypatch.setattr(tp, "TOURNAMENT_DIR", tmp_path)
    with pytest.raises(ValueError, match="unknown trial"):
        tp.load_trial("nope")


def test_load_trial_rejects_traversal():
    with pytest.raises(ValueError):
        tp.load_trial("../etc")


def _cli(*args, env=None):
    return subprocess.run([str(CLI), *args], capture_output=True, text=True, timeout=60, env=env)


def test_cli_help_lists_subcommands():
    r = _cli("--help")
    assert r.returncode == 0
    for sub in ("run", "grade", "calibrate", "report", "list"):
        assert sub in r.stdout


def test_cli_unknown_flag_exits_2():
    r = _cli("--bogus")
    assert r.returncode == 2 and "usage" in r.stderr.lower()


def test_cli_help_runs_under_system_python():
    r = _cli("--help", env={"PATH": "/usr/bin:/bin", "HOME": os.environ["HOME"]})
    assert r.returncode == 0, r.stderr
