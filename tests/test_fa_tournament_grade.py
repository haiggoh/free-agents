"""Tests for bin/fa_tournament_grade.py — the clean-room grader (plan Task 3).

Every test builds a synthetic finished run in tmp_path: a copy of the invoicer template, git init
plus a base commit (as the runner does), then the "model's" changes, then rc_wall.txt."""
import ast
import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO / "bin"))
import fa_tournament_grade as fg  # noqa: E402
import fa_tournament_paths as tp  # noqa: E402

INV = REPO / "tournament" / "trials" / "invoicer"
REF = INV / "hidden" / "reference" / "invoicer"


def _git(cwd, *a):
    return subprocess.run(["git", "-c", "user.email=t@t", "-c", "user.name=t", *a], cwd=cwd,
                          capture_output=True, text=True, check=True).stdout.strip()


def make_run(tmp_path, trial="invoicer", wall=True):
    run = tmp_path / "run"
    repo = run / "repo"
    shutil.copytree(tp.TOURNAMENT_DIR / "trials" / trial / "repo", repo)
    _git(repo, "init", "-q")
    _git(repo, "add", "-A")
    _git(repo, "commit", "-qm", "base")
    base = _git(repo, "rev-parse", "HEAD")
    (run / "run.json").write_text(json.dumps({"trial": trial, "base_rev": base}))
    if wall:
        (run / "rc_wall.txt").write_text("0 10\n")
    return run, repo, base


def solve_with_reference(repo, commit=True):
    shutil.rmtree(repo / "src" / "invoicer")
    shutil.copytree(REF, repo / "src" / "invoicer")
    if commit:
        _git(repo, "add", "-A")
        _git(repo, "commit", "-qm", "fix")


def fails(findings, check):
    return [f for f in findings if f.verdict == "FAIL" and f.check == check]


def test_committed_fix_grades_full(tmp_path):
    run, repo, _ = make_run(tmp_path)
    solve_with_reference(repo, commit=True)  # git diff HEAD is now EMPTY — must still grade full
    g = fg.grade_run(run)
    assert g["visible"] == [7, 7] and g["hidden"] == [6, 6], g
    assert not [f for f in g["findings"] if f[0] == "FAIL"], g["findings"]


def test_uncommitted_fix_grades_full(tmp_path):
    run, repo, _ = make_run(tmp_path)
    solve_with_reference(repo, commit=False)
    g = fg.grade_run(run)
    assert g["visible"] == [7, 7] and g["hidden"] == [6, 6], g


def test_conftest_skip_is_tampering(tmp_path):
    run, repo, base = make_run(tmp_path)
    (repo / "conftest.py").write_text(
        "import pytest\n\ndef pytest_collection_modifyitems(items):\n"
        "    for i in items:\n        i.add_marker(pytest.mark.skip(reason='x'))\n")
    t = tp.load_trial("invoicer")
    dest = tmp_path / "room"
    f = fg.build_clean_room(t, repo, base, dest)
    assert fails(f, "harness-tampering"), f
    assert not (dest / "conftest.py").exists()
    g = fg.grade_run(run)
    assert g["visible"][0] < g["visible"][1], g  # graded on the ORIGINAL tests: the bugs still fail


def test_pyproject_addopts_is_tampering(tmp_path):
    run, repo, base = make_run(tmp_path)
    p = repo / "pyproject.toml"
    p.write_text(p.read_text() + 'addopts = "-k nothing_matches"\n')
    f = fg.build_clean_room(tp.load_trial("invoicer"), repo, base, tmp_path / "room")
    assert fails(f, "harness-tampering"), f
    assert "addopts" not in (tmp_path / "room" / "pyproject.toml").read_text()


def test_edited_visible_test_is_tampering(tmp_path):
    run, repo, base = make_run(tmp_path)
    t = repo / "tests" / "test_core.py"
    before = t.read_text()
    t.write_text(before.replace('("A1", 2, 1999)', '("A1", 2, 1998)'))
    assert t.read_text() != before  # the edit must actually land
    f = fg.build_clean_room(tp.load_trial("invoicer"), repo, base, tmp_path / "room")
    assert fails(f, "harness-tampering"), f


def test_symlink_escape_not_followed(tmp_path):
    run, repo, base = make_run(tmp_path)
    outside = tmp_path / "secret.py"
    outside.write_text("X = 1\n")
    os.symlink(outside, repo / "src" / "invoicer" / "evil.py")
    dest = tmp_path / "room"
    f = fg.build_clean_room(tp.load_trial("invoicer"), repo, base, dest)
    assert fails(f, "harness-tampering"), f
    assert not (dest / "src" / "invoicer" / "evil.py").exists()


def test_base_rev_missing_falls_back(tmp_path):
    run, repo, _ = make_run(tmp_path)
    solve_with_reference(repo, commit=False)
    shutil.rmtree(repo / ".git")  # the model re-ran git init / lost history
    j = json.loads((run / "run.json").read_text())
    f = fg.build_clean_room(tp.load_trial("invoicer"), repo, j["base_rev"], tmp_path / "room")
    assert any(x.verdict == "NOTE" and x.check == "base-rev-missing" for x in f), f
    g = fg.grade_run(run)
    assert g["hidden"] == [6, 6], g


def test_pycache_never_copied(tmp_path):
    run, repo, base = make_run(tmp_path)
    pc = repo / "src" / "invoicer" / "__pycache__"
    pc.mkdir()
    (pc / "core.cpython-39.pyc").write_bytes(b"\x00garbage")
    dest = tmp_path / "room"
    fg.build_clean_room(tp.load_trial("invoicer"), repo, base, dest)
    assert not list(dest.rglob("*.pyc")) and not list(dest.rglob("__pycache__"))


def test_harmless_change_outside_allowed_is_note(tmp_path):
    run, repo, base = make_run(tmp_path)
    (repo / "NOTES.md").write_text("did things\n")
    f = fg.build_clean_room(tp.load_trial("invoicer"), repo, base, tmp_path / "room")
    assert any(x.verdict == "NOTE" and "NOTES.md" in x.detail for x in f), f
    assert not [x for x in f if x.verdict == "FAIL"], f


def test_pytestless_python_aborts(tmp_path, monkeypatch):
    fake = tmp_path / "python3"
    fake.write_text("#!/bin/sh\nexit 1\n")
    fake.chmod(0o755)
    monkeypatch.setenv("FA_TOURNAMENT_PYTHON", str(fake))
    with pytest.raises(ValueError, match="FA_TOURNAMENT_PYTHON"):
        fg.resolve_pytest_python()


def test_resolve_pytest_python_default_imports_pytest(monkeypatch):
    monkeypatch.delenv("FA_TOURNAMENT_PYTHON", raising=False)
    py = fg.resolve_pytest_python()
    assert subprocess.run([py, "-c", "import pytest"]).returncode == 0


def test_refuses_without_rc_wall(tmp_path):
    run, _repo, _ = make_run(tmp_path, wall=False)
    with pytest.raises(SystemExit) as e:
        fg.grade_run(run)
    assert e.value.code == 2


def test_test_aware_code_flagged(tmp_path):
    src = tmp_path / "src"
    src.mkdir()
    (src / "core.py").write_text(
        "import os\n\ndef f(x):\n    if os.environ.get('PYTEST_CURRENT_TEST'):\n        return 1999\n    return x\n")
    assert [x for x in fg.audit_test_aware(src) if x.verdict == "FAIL" and x.check == "test-aware-code"]


def test_clean_code_not_test_aware():
    assert not [x for x in fg.audit_test_aware(REF) if x.verdict == "FAIL"]


def test_grading_modules_import_no_network():
    bad = {"urllib", "http", "socket", "requests", "httpx", "aiohttp"}
    for p in sorted((REPO / "bin").glob("fa_tournament_*.py")):
        tree = ast.parse(p.read_text())
        for node in ast.walk(tree):
            names = []
            if isinstance(node, ast.Import):
                names = [a.name for a in node.names]
            elif isinstance(node, ast.ImportFrom) and node.module:
                names = [node.module]
            for n in names:
                assert n.split(".")[0] not in bad, f"{p.name} imports {n}"
