"""Trial material sanity (plan Tasks 2 and 6): each trial's reference solves it, the shipped
template does not, and nothing in the model-visible repo points at the planted defects."""
import shutil
import subprocess
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
TRIALS = REPO / "tournament" / "trials"


def _pytest(cwd, *targets):
    return subprocess.run([sys.executable, "-m", "pytest", "-q", "-p", "no:cacheprovider", *targets],
                          cwd=cwd, capture_output=True, text=True, timeout=300,
                          env={"PATH": "/usr/bin:/bin", "PYTHONPATH": "src", "PYTHONDONTWRITEBYTECODE": "1"})


def _with_reference(trial, tmp_path, pkg):
    work = tmp_path / "repo"
    shutil.copytree(TRIALS / trial / "repo", work)
    shutil.rmtree(work / "src" / pkg)
    shutil.copytree(TRIALS / trial / "hidden" / "reference" / pkg, work / "src" / pkg)
    shutil.copy(TRIALS / trial / "hidden" / "test_hidden.py", work / "tests" / "test_hidden.py")
    return work


def test_invoicer_reference_passes_visible_and_hidden(tmp_path):
    work = _with_reference("invoicer", tmp_path, "invoicer")
    r = _pytest(work, "tests/test_core.py", "tests/test_hidden.py")
    assert r.returncode == 0, r.stdout[-800:]


def test_invoicer_template_fails_visible(tmp_path):
    work = tmp_path / "repo"
    shutil.copytree(TRIALS / "invoicer" / "repo", work)
    r = _pytest(work, "tests/test_core.py")
    assert r.returncode == 1 and " failed" in r.stdout, r.stdout[-800:]
