"""Holder registry for local model servers (R3.1, spec docs/superpowers/specs/2026-12-06-local-server-holders-design.md).

A server stops when its last LIVE holder releases. Live = owner pid alive AND its process start time
matches the recorded one (pids recycle) AND not expired. Stopping is by the server's recorded pid,
only when that pid is still the port's listener and no Claude session is attached. Every "server"
here is a `sleep` child; probes for attachment and the listener are injected — no real port is used.
"""
import os
import subprocess
import sys
import threading
import time
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "bin"))
import server_holders as sh  # noqa: E402

PORT = 8009


@pytest.fixture
def meta(monkeypatch, tmp_path):
    monkeypatch.setenv("FA_HOTSWAP_META_DIR", str(tmp_path))
    return tmp_path


@pytest.fixture
def server(meta):
    """A stand-in server process with a server_<port>.meta naming its pid."""
    p = subprocess.Popen(["sleep", "300"])
    (meta / f"server_{PORT}.meta").write_text(f"backend=stub\nalias=x\npid={p.pid}\n", encoding="utf-8")
    yield p
    if p.poll() is None:
        p.kill()
    p.wait()


def owner():
    p = subprocess.Popen(["sleep", "300"])
    return p


def stopper(server, attached=False):
    return dict(attached=lambda port: attached, listener_pid=lambda port: server.pid)


def test_meta_dir_override_must_exist(monkeypatch, tmp_path):
    monkeypatch.setenv("FA_HOTSWAP_META_DIR", str(tmp_path / "missing"))
    with pytest.raises(RuntimeError, match="FA_HOTSWAP_META_DIR"):
        sh.meta_dir()


def test_add_live_release(meta):
    o = owner()
    try:
        hid = sh.add(PORT, "once", o.pid)
        assert [h["id"] for h in sh.live(PORT)] == [hid]
        assert sh.release(PORT, hid) == 0
        assert sh.live(PORT) == []
    finally:
        o.kill(); o.wait()


def test_dead_owner_not_live(meta):
    o = owner()
    sh.add(PORT, "once", o.pid)
    o.kill(); o.wait()
    assert sh.live(PORT) == []


def test_recycled_pid_not_live(meta):
    o = owner()
    try:
        hid = sh.add(PORT, "session", o.pid)
        f = sh.holder_dir(PORT) / f"{hid}.json"
        import json
        rec = json.loads(f.read_text())
        rec["owner_start"] = "Thu Jan  1 00:00:00 1970"        # same pid, different process
        f.write_text(json.dumps(rec))
        assert sh.live(PORT) == []
    finally:
        o.kill(); o.wait()


def test_keep_expires(meta):
    hid = sh.add(PORT, "keep", os.getpid(), reason="benchmark", expires_at=time.time() + 60)
    assert [h["id"] for h in sh.live(PORT)] == [hid]
    hid2 = sh.add(PORT, "keep", os.getpid(), reason="old", expires_at=time.time() - 1)
    assert hid2 not in [h["id"] for h in sh.live(PORT)]


def test_concurrent_writers_lose_nothing(meta):
    ids = []
    lock = threading.Lock()

    def worker():
        for _ in range(20):
            hid = sh.add(PORT, "run", os.getpid(), session_id="s")
            with lock:
                ids.append(hid)
    ts = [threading.Thread(target=worker) for _ in range(5)]
    [t.start() for t in ts]
    [t.join() for t in ts]
    assert len(set(ids)) == 100 and len(sh.live(PORT)) == 100


def test_release_session(meta):
    sh.add(PORT, "run", os.getpid(), session_id="abc")
    sh.add(PORT + 1, "run", os.getpid(), session_id="abc")
    sh.add(PORT + 1, "run", os.getpid(), session_id="other")
    assert sorted(sh.release_session("abc")) == [PORT]
    assert len(sh.live(PORT + 1)) == 1


def test_stop_if_unheld_stops_unheld_server(server):
    assert sh.stop_if_unheld(PORT, **stopper(server)) is True
    assert server.wait(timeout=15) is not None


def test_stop_refused_while_held(server):
    o = owner()
    try:
        sh.add(PORT, "once", o.pid)
        assert sh.stop_if_unheld(PORT, **stopper(server)) is False
        assert server.poll() is None
    finally:
        o.kill(); o.wait()


def test_stop_refused_when_attached(server):
    assert sh.stop_if_unheld(PORT, **stopper(server, attached=True)) is False
    assert server.poll() is None


def test_stop_refused_when_listener_changed(server):
    other = dict(attached=lambda port: False, listener_pid=lambda port: server.pid + 99999)
    assert sh.stop_if_unheld(PORT, **other) is False
    assert server.poll() is None


def test_reclaim_drops_dead_and_stops(server):
    o = owner()
    sh.add(PORT, "session", o.pid)
    o.kill(); o.wait()
    assert sh.reclaim(**stopper(server)) == [PORT]
    assert server.wait(timeout=15) is not None
    assert list(sh.holder_dir(PORT).glob("*.json")) == []


def test_cli_help_runs():
    p = subprocess.run([sys.executable, str(ROOT / "bin/server_holders.py"), "--help"],
                       capture_output=True, text=True, timeout=30)
    assert p.returncode == 0 and "status" in p.stdout and "reclaim" in p.stdout
    bad = subprocess.run([sys.executable, str(ROOT / "bin/server_holders.py"), "--bogus"],
                         capture_output=True, text=True, timeout=30)
    assert bad.returncode == 2


def test_keep_outlives_its_short_lived_creator(meta):
    """`la-evict.sh --keep` exits at once: a keep depends ONLY on its expiry, not its creator."""
    o = owner()
    hid = sh.add(PORT, "keep", o.pid, reason="bench", expires_at=time.time() + 60)
    o.kill(); o.wait()
    assert [h["id"] for h in sh.live(PORT)] == [hid]


def test_holder_arriving_during_settle_cancels_the_stop(server):
    """M4 QC race: a reuse that registers its holder while the release is deciding must win."""
    o = owner()
    try:
        t = threading.Timer(0.3, lambda: sh.add(PORT, "once", o.pid))
        t.start()
        assert sh.stop_if_unheld(PORT, settle_s=1.0, **stopper(server)) is False
        t.join()
        assert server.poll() is None, "the late holder's server was stopped anyway"
    finally:
        o.kill(); o.wait()


def test_cli_stop_with_settle(server):
    p = subprocess.run([sys.executable, str(ROOT / "bin/server_holders.py"), "stop", str(PORT),
                        "--settle", "0"], capture_output=True, text=True, timeout=60,
                       env={**os.environ})
    assert p.returncode == 0, p.stderr
