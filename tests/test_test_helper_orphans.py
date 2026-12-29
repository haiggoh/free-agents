"""Test helpers never outlive the run that started them (orphan sweep 2026-12-29: 22 helpers had sat at
PPID 1 for 3-9 days, in triples — the three fake upstreams of one _make_broker call)."""
from __future__ import annotations

import importlib.util
import os
import socket
import subprocess
import sys
import time
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parent.parent
FAKE = REPO / "tests" / "fixtures" / "fake_anthropic_upstream.py"


def _free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def _alive(pid: int) -> bool:
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    # a zombie is not running; ps prints Z for it
    st = subprocess.run(["ps", "-o", "stat=", "-p", str(pid)], capture_output=True, text=True).stdout.strip()
    return bool(st) and not st.startswith("Z")


def _listening(port: int) -> bool:
    with socket.socket() as s:
        s.settimeout(0.5)
        return s.connect_ex(("127.0.0.1", port)) == 0


def _wait(pred, timeout: float) -> bool:
    end = time.time() + timeout
    while time.time() < end:
        if pred():
            return True
        time.sleep(0.2)
    return pred()


def test_a_fake_upstream_whose_parent_dies_exits_by_itself(tmp_path):
    """A SIGKILLed pytest runs no teardown: the helper must notice it was orphaned and leave."""
    port = _free_port()
    # the shell is the fake's parent: it stays 2 s (proving the fake serves while its parent lives), then exits
    out = subprocess.run(["/bin/sh", "-c", f'"{sys.executable}" "{FAKE}" {port} "{tmp_path / "log"}" '
                          '>/dev/null 2>&1 & echo $!; sleep 2; kill -0 $! && echo ALIVE'],
                         capture_output=True, text=True, timeout=15)
    pid = int(out.stdout.split()[0])
    try:
        assert "ALIVE" in out.stdout, "the fake did not stay up while its parent lived"
        assert _wait(lambda: not _alive(pid), 5), "an orphaned fake upstream kept running"
    finally:
        if _alive(pid):
            os.kill(pid, 9)


def _load_e2e():
    spec = importlib.util.spec_from_file_location("e2e_for_orphans", REPO / "tests" / "test_broker_e2e.py")
    assert spec is not None and spec.loader is not None
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def test_a_failed_broker_start_leaves_no_fake_running(tmp_path_factory, monkeypatch):
    """Setup raising before `yield` must still stop the fakes it already started (12-22: e2e ERRORs)."""
    e2e = _load_e2e()
    ports: list[int] = []
    real_free_port = e2e.free_port
    monkeypatch.setattr(e2e, "free_port", lambda: ports.append(real_free_port()) or ports[-1])
    real_run = subprocess.run

    def failing_start(argv, *a, **kw):
        if len(argv) > 1 and str(argv[0]).endswith("fa-broker") and argv[1] == "start":
            return subprocess.CompletedProcess(argv, 1, "", "planted start failure")
        if len(argv) > 1 and str(argv[0]).endswith("fa-broker") and argv[1] == "stop":
            return subprocess.CompletedProcess(argv, 0, "", "")
        return real_run(argv, *a, **kw)

    monkeypatch.setattr(e2e.subprocess, "run", failing_start)
    gen = e2e._make_broker(tmp_path_factory, strict=False)
    with pytest.raises(AssertionError, match="planted start failure"):
        next(gen)
    assert len(ports) == 3
    assert _wait(lambda: not any(_listening(p) for p in ports), 5), \
        f"fakes still listening after a failed setup: {[p for p in ports if _listening(p)]}"
