"""tests/test_csl_stock_mac.py — csl must work on a stock Mac (PATH=/usr/bin:/bin, bash 3.2)
by re-execing itself under a bash 4+ found via bin/fa-runtime.sh, and must behave the same
when run by ABSOLUTE path from the plugin install dir (the get-haiggoh menu route).
--help/--dry-run/--inventory never install anything.
"""
import os
import shutil
import subprocess
import tarfile
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parent.parent
CSL = REPO / "bin" / "csl"


def _real_bash4():
    cands = [os.environ.get("FA_TEST_BASH4") or "", "/opt/homebrew/bin/bash",
             "/usr/local/bin/bash", shutil.which("bash") or ""]
    for c in cands:
        if not c or not os.path.exists(c):
            continue
        r = subprocess.run([c, "-c", 'echo "${BASH_VERSINFO[0]}"'],
                           capture_output=True, text=True)
        if r.returncode == 0 and r.stdout.strip().isdigit() and int(r.stdout.strip()) >= 4:
            return c
    return None


def _real_python():
    names = ["python3.14", "python3.13", "python3.12", "python3.11", "python3.10", "python3"]
    import re
    for c in [shutil.which(n) for n in names] + \
             ["/opt/homebrew/opt/python@3.13/bin/python3.13"]:
        if not c or not os.path.exists(c):
            continue
        r = subprocess.run([c, "-c", "import sys;print('%d.%d'%sys.version_info[:2])"],
                           capture_output=True, text=True)
        m = re.match(r"^(\d+)\.(\d+)$", r.stdout.strip())
        if m and (3, 10) <= (int(m.group(1)), int(m.group(2))) < (3, 15):
            return c
    return None


BASH4 = _real_bash4()
PY = _real_python()


@pytest.fixture
def stock_env(tmp_path):
    if BASH4 is None:
        pytest.skip("no bash >= 4 found (set FA_TEST_BASH4)")
    home = tmp_path / "home"
    home.mkdir()
    stub = tmp_path / "stub-bin"
    stub.mkdir()
    log = tmp_path / "stub.log"
    env = {
        "PATH": f"{stub}:/usr/bin:/bin",
        "HOME": str(home),
        "TERM": "xterm",
        "STUB_LOG": str(log),
        "STUB_DIR": str(stub),
        "FA_BASH_CANDIDATES": f"{stub}/bash {BASH4}",
        "FA_BREW_CANDIDATES": "/nonexistent",
        "FA_RUNTIME_DIR": str(tmp_path / "runtime"),
        "LA_PICKER_VENV": str(home / "picker-venv"),
    }
    # inert stubs so any install attempt is visible in the log and creates nothing
    (stub / "curl").write_text('#!/bin/sh\necho "curl $*" >> "$STUB_LOG"\nexit 0\n')
    (stub / "tar").write_text('#!/bin/sh\necho "tar $*" >> "$STUB_LOG"\nexit 0\n')
    for p in (stub / "curl", stub / "tar"):
        p.chmod(0o755)
    launcher = tmp_path / "launcher-stub"
    launcher.write_text('#!/bin/sh\necho "LAUNCH $*" >> "$LAUNCHER_LOG"\nexit 0\n')
    launcher.chmod(0o755)
    env["CSL_LAUNCHER"] = str(launcher)
    env["LAUNCHER_LOG"] = str(tmp_path / "launcher.log")
    env["FA_PYTHON_CANDIDATES"] = PY or "/nonexistent"

    def run(args, extra=None, csl=str(CSL)):
        e = dict(env)
        if extra:
            e.update(extra)
        return subprocess.run(["/bin/bash", csl, *args], env=e,
                              capture_output=True, text=True,
                              stdin=subprocess.DEVNULL, timeout=120)

    def stub_log():
        return log.read_text() if log.exists() else ""

    def launcher_log():
        p = tmp_path / "launcher.log"
        return p.read_text() if p.exists() else ""

    return run, stub_log, launcher_log


def test_stock_path_reexecs_under_bash4(stock_env):
    run, log, launcher_log = stock_env
    r = run(["--dry-run-skip-preflight"])
    assert "requires bash 4+" not in r.stdout + r.stderr
    assert r.returncode == 0, r.stdout + r.stderr


def test_menu_route_direct_installed_path(stock_env, tmp_path):
    run, log, launcher_log = stock_env
    # what get-haiggoh resolve_argv returns for the free-agents row when `which csl`
    # misses: <installPath>/bin/csl executed by absolute path
    dest = tmp_path / "plugins" / "cache" / "haiggoh" / "free-agents" / "9.9.9"
    dest.mkdir(parents=True)
    with subprocess.Popen(["git", "-C", str(REPO), "archive", "HEAD"],
                          stdout=subprocess.PIPE) as p:
        with tarfile.open(fileobj=p.stdout, mode="r|") as tf:
            tf.extractall(dest, filter="data")
    p.wait()
    # HEAD carries the committed fa-runtime.sh; overlay the worktree csl under test
    # (the shipped install contains it once this branch merges)
    shutil.copy2(REPO / "bin" / "csl", dest / "bin" / "csl")
    shutil.copy2(REPO / "bin" / "fa-runtime.sh", dest / "bin" / "fa-runtime.sh")
    # csl sources the flag gate at startup and calls fa_resume.py for resume flags
    shutil.copy2(REPO / "bin" / "fa-claude-flags.sh", dest / "bin" / "fa-claude-flags.sh")
    shutil.copy2(REPO / "bin" / "fa_resume.py", dest / "bin" / "fa_resume.py")
    installed_csl = str(dest / "bin" / "csl")
    assert os.access(installed_csl, os.X_OK)
    r = run(["--dry-run-skip-preflight"], csl=installed_csl)
    assert "requires bash 4+" not in r.stdout + r.stderr
    assert r.returncode == 0, r.stdout + r.stderr


def test_no_bash4_noninteractive_launch_exits_3(stock_env):
    run, log, launcher_log = stock_env
    r = run(["remote"], extra={"FA_BASH_CANDIDATES": "/nonexistent"})
    assert r.returncode == 3
    assert "fa-runtime.sh ensure --yes" in r.stderr
    assert log() == ""


def test_help_never_installs_under_bash32(stock_env):
    run, log, launcher_log = stock_env
    r = run(["--help"], extra={"FA_BASH_CANDIDATES": "/nonexistent"})
    assert r.returncode == 0
    assert "bash 4+" in r.stdout + r.stderr
    assert log() == ""


def test_reexec_guard_stops_loop(stock_env):
    run, log, launcher_log = stock_env
    r = run(["--dry-run-skip-preflight"],
            extra={"FA_CSL_REEXEC": "1", "FA_BASH_CANDIDATES": "/bin/bash"})
    assert r.returncode == 1
    assert "did not take" in r.stderr


def test_launch_mode_ensure_blocks_non_tty_when_runtime_missing(stock_env):
    # QC R6: a normal launch mode (alias passthrough) through the SHIPPED entry point must
    # reach the ensure block; with python "missing" and no TTY it exits 3 BEFORE launching
    run, log, launcher_log = stock_env
    r = run(["myalias", "high"], extra={"FA_PYTHON_CANDIDATES": "/nonexistent"})
    assert r.returncode == 3
    assert "fa-runtime.sh ensure --yes" in r.stderr
    assert log() == ""            # nothing installed
    assert launcher_log() == ""   # the launcher was never invoked


def test_launch_mode_proceeds_when_runtime_ok(stock_env):
    # same route, runtime satisfied (bash 4+ via candidates, python via FA_PYTHON_CANDIDATES):
    # ensure is a no-op and the alias reaches the launcher unchanged
    run, log, launcher_log = stock_env
    r = run(["myalias", "high"])
    assert r.returncode == 0, r.stdout + r.stderr
    assert launcher_log().strip() == "LAUNCH myalias high"
    assert log() == ""            # no install attempted
