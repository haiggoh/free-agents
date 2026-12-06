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
from typing import Any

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


def stopper(server, attached=False) -> dict[str, Any]:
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
    other: dict[str, Any] = dict(attached=lambda port: False,
                                 listener_pid=lambda port: server.pid + 99999)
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


# --- R3.5: la-evict keep/unkeep + dispatch-only idle sweep --------------------

BAND_PORT = 4150   # inside the shipped LiteLLM proxy band hull 4141-4190


def _cfg_dir(monkeypatch, tmp_path):
    cfg = tmp_path / "cfg"
    cfg.mkdir(exist_ok=True)
    monkeypatch.setenv("FREE_AGENTS_CONFIG_DIR", str(cfg))
    return cfg


def test_unkeep_removes_only_keep_holders(meta):
    o = owner()
    try:
        sh.add(PORT, "keep", os.getpid(), reason="a", expires_at=time.time() + 600)
        sh.add(PORT, "keep", os.getpid(), reason="b", expires_at=time.time() + 600)
        once_id = sh.add(PORT, "once", o.pid)
        assert sh.unkeep(PORT) == 2
        assert [h["id"] for h in sh.live(PORT)] == [once_id]
        assert sh.unkeep(PORT) == 0
    finally:
        o.kill(); o.wait()


def _sweep_kw(server, logdir, now, attached=False) -> dict[str, Any]:
    return dict(now=now, attached=lambda port: attached,
                listener_pid=lambda port: server.pid, log_dir=str(logdir))


def test_sweep_stops_dispatch_only_idle_server(server, meta, tmp_path):
    o = owner()
    logdir = tmp_path / "logs"
    logdir.mkdir()
    (logdir / f"serve_{PORT}.log").write_text("x", encoding="utf-8")
    try:
        sh.add(PORT, "once", o.pid)
        stopped = sh.sweep(idle_hours=6, **_sweep_kw(server, logdir, now=time.time() + 7 * 3600))
        assert stopped == [PORT]
        assert server.wait(timeout=15) is not None
    finally:
        o.kill(); o.wait()


def test_sweep_keeps_session_holder_even_when_ancient(server, meta, tmp_path):
    """A full session's server is NEVER idle-swept, even 48h idle (user 2026-12-06)."""
    sh.add(PORT, "session", os.getpid())
    stopped = sh.sweep(idle_hours=6, **_sweep_kw(server, tmp_path, now=time.time() + 48 * 3600))
    assert stopped == []
    assert server.poll() is None


def test_sweep_keeps_keep_holder(server, meta, tmp_path):
    sh.add(PORT, "keep", os.getpid(), reason="bench", expires_at=time.time() + 24 * 3600)
    stopped = sh.sweep(idle_hours=6, **_sweep_kw(server, tmp_path, now=time.time() + 48 * 3600))
    assert stopped == []
    assert server.poll() is None


def test_sweep_keeps_recently_active_dispatch_server(server, meta, tmp_path):
    """Planted negative: idle below the threshold is not swept."""
    o = owner()
    try:
        sh.add(PORT, "once", o.pid)
        stopped = sh.sweep(idle_hours=6, **_sweep_kw(server, tmp_path, now=time.time() + 5 * 3600))
        assert stopped == []
        assert server.poll() is None
    finally:
        o.kill(); o.wait()


def test_sweep_reaps_unowned_idle_server(server, meta, tmp_path):
    """No holder file at all = unowned: idle-swept like a dispatch-only server."""
    stopped = sh.sweep(idle_hours=6, **_sweep_kw(server, tmp_path, now=time.time() + 7 * 3600))
    assert stopped == [PORT]
    assert server.wait(timeout=15) is not None


def test_sweep_refuses_attached(server, meta, tmp_path):
    o = owner()
    try:
        sh.add(PORT, "once", o.pid)
        stopped = sh.sweep(idle_hours=6, **_sweep_kw(server, tmp_path, now=time.time() + 7 * 3600,
                                                       attached=True))
        assert stopped == []
        assert server.poll() is None
    finally:
        o.kill(); o.wait()


def test_stop_never_touches_proxy_band(meta):
    """Choke-point guard: _stop_server refuses band ports even when unheld and unattached,
    so reclaim/release --stop can never take a LiteLLM proxy down."""
    p = subprocess.Popen(["sleep", "300"])
    (meta / f"server_{BAND_PORT}.meta").write_text(f"pid={p.pid}\n", encoding="utf-8")
    try:
        assert sh.stop_if_unheld(BAND_PORT, attached=lambda port: False,
                                 listener_pid=lambda port: p.pid) is False
        assert p.poll() is None
    finally:
        p.kill(); p.wait()


def test_sweep_never_touches_proxy_band(meta, tmp_path):
    """A holder record + meta on a band port are left alone; no stop is attempted."""
    p = subprocess.Popen(["sleep", "300"])
    (meta / f"server_{BAND_PORT}.meta").write_text(f"pid={p.pid}\n", encoding="utf-8")
    o = owner()
    try:
        sh.add(BAND_PORT, "once", o.pid)
        stopped = sh.sweep(idle_hours=6, now=time.time() + 7 * 3600,
                           attached=lambda port: False,
                           listener_pid=lambda port: p.pid, log_dir=str(tmp_path))
        assert stopped == []
        assert p.poll() is None
        assert len(sh.live(BAND_PORT)) == 1   # record untouched
    finally:
        o.kill(); o.wait()
        p.kill(); p.wait()


def test_sweep_off_switch_stops_nothing(server, meta, monkeypatch, tmp_path):
    """csl switch OFF (local_registry.server_lifecycle=false): sweep is inert, holders kept."""
    import session_menu_state as sms
    cfg = _cfg_dir(monkeypatch, tmp_path)
    sms.save_local_registry(cfg, {"server_lifecycle": False})
    o = owner()
    try:
        sh.add(PORT, "once", o.pid)
        stopped = sh.sweep(idle_hours=6, **_sweep_kw(server, tmp_path, now=time.time() + 7 * 3600))
        assert stopped == []
        assert server.poll() is None
        assert len(sh.live(PORT)) == 1        # holders still recorded
    finally:
        o.kill(); o.wait()


def test_cli_help_lists_new_commands():
    p = subprocess.run([sys.executable, str(ROOT / "bin/server_holders.py"), "--help"],
                       capture_output=True, text=True, timeout=30)
    assert p.returncode == 0
    assert "unkeep" in p.stdout and "sweep" in p.stdout


def test_cli_keep_without_for_is_refused(meta):
    """M5 QC finding 2: a keep without expiry must fail loudly on the CLI too (la-evict.sh
    already refuses it); a silent no-expiry keep would be dead weight or worse."""
    env = {**os.environ, "FA_HOTSWAP_META_DIR": str(meta)}
    bad = subprocess.run([sys.executable, str(ROOT / "bin/server_holders.py"),
                          "add", str(PORT), "keep", str(os.getpid())],
                         capture_output=True, text=True, timeout=30, env=env)
    assert bad.returncode == 2 and "--for" in bad.stderr
    assert sh.live(PORT) == []
    good = subprocess.run([sys.executable, str(ROOT / "bin/server_holders.py"),
                           "add", str(PORT), "keep", str(os.getpid()), "--for", "3600"],
                          capture_output=True, text=True, timeout=30, env=env)
    assert good.returncode == 0 and len(sh.live(PORT)) == 1


def test_reclaim_drops_dead_holder_but_never_stops_band(meta):
    """M5 QC coverage: reclaim() on a proxy-band port must drop the dead holder record but
    never stop anything — the band guard lives in _stop_server, the shared choke point."""
    p = subprocess.Popen(["sleep", "300"])
    (meta / f"server_{BAND_PORT}.meta").write_text(f"pid={p.pid}\n", encoding="utf-8")
    o = owner()
    sh.add(BAND_PORT, "once", o.pid)
    o.kill(); o.wait()
    try:
        stopped = sh.reclaim(attached=lambda port: False, listener_pid=lambda port: p.pid)
        assert stopped == []
        assert p.poll() is None
        assert sh.live(BAND_PORT) == []          # dead holder record dropped
        assert not list(sh.holder_dir(BAND_PORT).glob("*.json"))
    finally:
        p.kill(); p.wait()
