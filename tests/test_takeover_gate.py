"""Tests for the lineage launch gate in `fa-takeover auto` / `launch` (plan Task 3).

One driver per lineage: no route may launch a successor while the lineage's driver is a live
successor other than the walled session. Windows go to the FA_NOTIFY_SINK seam; the takeover
root, HOME and the sessions registry are tmp_path (never the live ones).
Run: pytest tests/test_takeover_gate.py -q
"""
import json
import os
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO / "tests"))
sys.path.insert(0, str(REPO / "bin"))
from test_fa_takeover_auto import auto_env, ft, make_package, window_records  # noqa: E402
import fa_lineage as fl  # noqa: E402

DEAD_PID = 999_999  # far above macOS pid_max (99998): never a live process


def _alive_set(*sids):
    return lambda s: s in sids


def _register(home: Path, sid: str, pid: int):
    d = home / ".claude" / "sessions"
    d.mkdir(parents=True, exist_ok=True)
    (d / f"{pid}.json").write_text(json.dumps({"sessionId": sid, "pid": pid, "name": "succ"}))


def _src(pkg):
    return pkg.manifest["source"]["session_id"]


def _launches(root, lineage):
    return [e for e in fl.read(root, lineage) if e.get("kind") == "launch"]


def _windows(sink):
    return [r for r in window_records(sink) if r.get("kind") == "window"]


def _old_ts(minutes=30):
    return (datetime.now(timezone.utc) - timedelta(minutes=minutes)).isoformat().replace("+00:00", "Z")


# --- the pure gate -------------------------------------------------------------------

def test_gate_launch_when_no_successor():
    assert fl.gate([], "A", _alive_set()) == ("launch", None)
    assert fl.gate([{"kind": "wall", "sid": "A"}], "A", _alive_set("A")) == ("launch", None)


def test_gate_deliver_when_driver_successor_alive():
    evs = [{"kind": "wall", "sid": "A"}, {"kind": "launch", "tk": "tk-1", "successor": "S1"}]
    assert fl.gate(evs, "A", _alive_set("S1")) == ("deliver", "S1")
    # the successor walling itself is the driver walling: launch its own successor
    assert fl.gate(evs, "S1", _alive_set("S1")) == ("launch", None)


def test_gate_after_recovery_launches():
    evs = [{"kind": "wall", "sid": "A"}, {"kind": "launch", "tk": "tk-1", "successor": "S1"},
           {"kind": "recovered", "sid": "A", "why": "new_key"}, {"kind": "wall", "sid": "A"}]
    assert fl.gate(evs, "A", _alive_set("S1", "A")) == ("launch", None)


# --- the gate on the real launch routes ------------------------------------------------

def test_gate_closed_driver_launches(tmp_path, monkeypatch):
    """A successor whose process is gone (dead pid in the registry) is never 'alive'."""
    pkg, root = make_package(tmp_path)
    sink = tmp_path / "sink.jsonl"
    auto_env(tmp_path, monkeypatch, sink)
    src = _src(pkg)
    fl.append(root, src, {"kind": "wall", "sid": src, "ts": _old_ts(40)})
    fl.append(root, src, {"kind": "launch", "tk": "tk-old", "successor": "S1-closed",
                          "route": "r", "ts": _old_ts(30)})
    _register(tmp_path, "S1-closed", DEAD_PID)
    assert fl.live_name("S1-closed", tmp_path / ".claude" / "sessions") is None
    assert ft.main(["auto", pkg.takeover_id]) == 0
    assert len(_windows(sink)) == 1
    assert len(_launches(root, src)) == 2


def test_fresh_launch_counts_alive_during_startup(tmp_path, monkeypatch):
    """A successor launched seconds ago has no registry file yet: still the driver."""
    pkg, root = make_package(tmp_path)
    sink = tmp_path / "sink.jsonl"
    auto_env(tmp_path, monkeypatch, sink)
    assert ft.main(["auto", pkg.takeover_id]) == 0
    (root / ".launched" / _src(pkg)).unlink()  # only the gate stands between us and a 2nd launch
    pkg2, _ = make_package(tmp_path)
    # Task 6: a plain auto DELIVERS a delta to the live driver instead of refusing — still no
    # second launch
    assert ft.main(["auto", pkg2.takeover_id]) == 0
    assert len(_windows(sink)) == 1
    kinds = [e["kind"] for e in fl.read(root, _src(pkg))]
    assert "delta" in kinds and len(_launches(root, _src(pkg))) == 1, kinds


def test_launch_passes_session_id_and_journals_it(tmp_path, monkeypatch):
    pkg, root = make_package(tmp_path)
    sink = tmp_path / "sink.jsonl"
    auto_env(tmp_path, monkeypatch, sink)
    assert ft.main(["auto", pkg.takeover_id]) == 0
    argv = _windows(sink)[0]["argv"]
    succ = argv[argv.index("--session-id") + 1]
    assert argv.index("--session-id") > argv.index("--")  # forwarded to claude, not the launcher
    (ev,) = _launches(root, _src(pkg))
    assert ev["successor"] == succ and ev["tk"] == pkg.takeover_id and ev["route"]
    assert fl.driver(fl.read(root, _src(pkg))) == succ


def test_every_launch_route_appends_launch_event_once(tmp_path, monkeypatch, capsys):
    """auto, manual launch and auto --released: while S1 lives, exactly one launch per lineage."""
    pkg, root = make_package(tmp_path)
    sink = tmp_path / "sink.jsonl"
    auto_env(tmp_path, monkeypatch, sink)
    src = _src(pkg)
    assert ft.main(["auto", pkg.takeover_id]) == 0
    (ev,) = _launches(root, src)
    _register(tmp_path, ev["successor"], os.getpid())  # S1 is alive
    # Task 6 contract: a plain auto DELIVERS a delta (rc 0, no launch); the manual launch and
    # auto --released routes are still REFUSED by the gate while S1 lives
    for argv, want in ((["auto", "{tk}"], 0), (["launch", "{tk}"], ft.EXIT_REFUSED),
                       (["auto", "{tk}", "--released"], ft.EXIT_REFUSED)):
        claim = root / ".launched" / src
        if claim.exists():
            claim.unlink()  # the per-episode claim is not what we test: only the gate remains
        pkg_n, _ = make_package(tmp_path)
        capsys.readouterr()
        rc = ft.main([a.replace("{tk}", pkg_n.takeover_id) for a in argv])
        assert rc == want, (argv, rc)
        if want == ft.EXIT_REFUSED:
            assert "driven by live successor" in capsys.readouterr().err, argv  # the GATE refused
    assert len(_launches(root, src)) == 1
    assert len(_windows(sink)) == 1
    assert any(e["kind"] == "delta" for e in fl.read(root, src))


def test_released_still_gated(tmp_path, monkeypatch, capsys):
    pkg, root = make_package(tmp_path)
    sink = tmp_path / "sink.jsonl"
    auto_env(tmp_path, monkeypatch, sink)
    src = _src(pkg)
    fl.append(root, src, {"kind": "launch", "tk": "tk-0", "successor": "S1", "route": "r"})
    _register(tmp_path, "S1", os.getpid())
    assert ft.main(["auto", pkg.takeover_id, "--released"]) == ft.EXIT_REFUSED
    assert _windows(sink) == []
    assert "S1" in capsys.readouterr().err


def test_handoff_has_lineage_section(tmp_path, monkeypatch):
    pkg, root = make_package(tmp_path)
    sink = tmp_path / "sink.jsonl"
    auto_env(tmp_path, monkeypatch, sink)
    src = _src(pkg)
    fl.append(root, src, {"kind": "wall", "sid": src})
    assert ft.main(["auto", pkg.takeover_id]) == 0
    (ev,) = _launches(root, src)
    h = (root / pkg.takeover_id / "handoff.md").read_text()
    assert "TAKEOVER-NONCE: " in h  # verify still finds its nonce
    sec = h.split("\n## Lineage\n", 1)[1]
    assert ev["successor"][:8] in sec and src[:8] in sec
    assert "driver" in sec


def test_manual_launch_journals_and_writes_section(tmp_path, monkeypatch):
    """M1 R6b: the manual route's write side (behind the TTY check) appends ONE launch event."""
    pkg, root = make_package(tmp_path)
    auto_env(tmp_path, monkeypatch, tmp_path / "sink.jsonl")
    monkeypatch.setattr(ft.sys, "stdin", type("Tty", (), {"isatty": staticmethod(lambda: True)})())
    assert ft.main(["launch", pkg.takeover_id]) == 0  # the stub launcher exits 0
    (ev,) = _launches(root, _src(pkg))
    assert ev["tk"] == pkg.takeover_id and len(ev["successor"]) == 36
    sec = (root / pkg.takeover_id / "handoff.md").read_text().split("\n## Lineage\n", 1)[1]
    assert ev["successor"][:8] in sec


def test_startup_grace_is_300s_and_expires(tmp_path, monkeypatch):
    """M1 R7: the grace is the documented 300 s; a launch 301 s ago with no registry is ended."""
    assert ft.STARTUP_GRACE_S == 300
    pkg, root = make_package(tmp_path)
    sink = tmp_path / "sink.jsonl"
    auto_env(tmp_path, monkeypatch, sink)
    src = _src(pkg)
    t = (datetime.now(timezone.utc) - timedelta(seconds=301)).isoformat().replace("+00:00", "Z")
    fl.append(root, src, {"kind": "launch", "tk": "tk-old", "successor": "S1", "route": "r", "ts": t})
    assert ft.main(["auto", pkg.takeover_id]) == 0
    assert len(_windows(sink)) == 1


def test_capture_route_is_gated(tmp_path, monkeypatch):
    """M1 R9: the REAL capture route (budget-wall-capture.py -> fa-takeover auto) is gated; the
    same wall with the successor gone launches (planted positive)."""
    import test_budget_wall_hook as bw
    for alive in (True, False):
        t = tmp_path / ("alive" if alive else "gone")
        t.mkdir()
        sink = t / "sink.jsonl"
        auto_env(t, monkeypatch, sink)
        bw._stub_keyswitch(t, monkeypatch, "exit 4")  # proceed; never the real key-switch helper
        root = t / "takeovers"
        old = (datetime.now(timezone.utc) - timedelta(minutes=30)).isoformat().replace("+00:00", "Z")
        fl.append(root, "sess-bw", {"kind": "launch", "tk": "tk-0", "successor": "S1", "route": "r", "ts": old})
        if alive:
            _register(t, "S1", os.getpid())
        env = {**bw.base_env(t), "FA_AUTO_TAKEOVER": "1", "FA_NOTIFY_SINK": str(sink),
               "FA_TAKEOVER_DETACHED_VERIFY": "0", "FA_TAKEOVER_LAUNCHER": str(t / "stub-launcher")}
        rc, _out = bw.run_hook(bw.payload(), env, monkeypatch)
        assert rc == 0
        assert len(_windows(sink)) == (0 if alive else 1), alive
        assert len(_launches(root, "sess-bw")) == (1 if alive else 2), alive


# --- 0.76.0 part B: a re-walled source hands the work back to its stood-down successor --

RW = [{"kind": "wall", "sid": "A"}, {"kind": "launch", "tk": "tk-1", "successor": "S1"},
      {"kind": "recovered", "sid": "A", "why": "new_key"}, {"kind": "wall", "sid": "A"}]


def test_resumable_returns_stood_down_successor():
    assert fl.resumable(RW, "A", _alive_set("S1")) == "S1"


def test_resumable_none_when_dead():
    assert fl.resumable(RW, "A", _alive_set()) is None


def test_resumable_none_without_recovery():
    evs = [{"kind": "wall", "sid": "A"}, {"kind": "launch", "tk": "tk-1", "successor": "S1"}]
    assert fl.resumable(evs, "A", _alive_set("S1")) is None


def test_resumable_none_when_launch_after_recovery():
    evs = RW + [{"kind": "launch", "tk": "tk-2", "successor": "S2"}]
    assert fl.resumable(evs, "A", _alive_set("S1", "S2")) is None


def test_resumable_none_when_successor_is_walled():
    evs = [{"kind": "wall", "sid": "A"}, {"kind": "launch", "tk": "tk-1", "successor": "S1"},
           {"kind": "recovered", "sid": "S1", "why": "manual"}]
    assert fl.resumable(evs, "S1", _alive_set("S1")) is None


def _rewall(tmp_path, monkeypatch, *, s1_pid=None, window_tokens=None):
    """Journal: wall A -> launch S1 -> recovered A (S1 stood down); then a NEW wall package."""
    pkg, root = make_package(tmp_path)
    sink = tmp_path / "sink.jsonl"
    auto_env(tmp_path, monkeypatch, sink)
    src = _src(pkg)
    fl.append(root, src, {"kind": "wall", "sid": src, "ts": _old_ts(60)})
    fl.append(root, src, {"kind": "launch", "tk": "tk-old", "successor": "S1",
                          "route": "r", "ts": _old_ts(50)})
    fl.append(root, src, {"kind": "recovered", "sid": src, "why": "new_key", "ts": _old_ts(20)})
    fl.append(root, src, {"kind": "wall", "sid": src, "tk": pkg.takeover_id, "ts": _old_ts(1)})
    if s1_pid is not None:
        _register(tmp_path, "S1", s1_pid)
    if window_tokens is not None:
        mp = root / pkg.takeover_id / "manifest.json"
        m = json.loads(mp.read_text())
        m["dest"]["window_tokens"] = window_tokens
        mp.write_text(json.dumps(m))
    return pkg, root, sink, src


def test_rewall_after_recovery_resumes_stood_down_successor(tmp_path, monkeypatch):
    pkg, root, sink, src = _rewall(tmp_path, monkeypatch, s1_pid=os.getpid())
    assert ft.main(["auto", pkg.takeover_id]) == 0
    assert _windows(sink) == []                                  # NO new window
    evs = fl.read(root, src)
    last_launch = _launches(root, src)[-1]
    assert last_launch["successor"] == "S1" and last_launch["route"] == "resume"
    assert fl.driver(evs) == "S1"
    (f,) = sorted((root / "inbox" / "S1").glob("*.md"))
    body = f.read_text()
    assert "driver again" in body and str(root / pkg.takeover_id / "handoff.md") in body
    assert any(e["kind"] == "delta" and e["what"] == "resume" for e in evs)
    lj = json.loads((root / pkg.takeover_id / "launch.json").read_text())
    assert lj["window"] == "resume" and lj["successor_session_id"] == "S1"


def test_rewall_resume_skipped_when_successor_dead(tmp_path, monkeypatch):
    pkg, root, sink, src = _rewall(tmp_path, monkeypatch, s1_pid=DEAD_PID)
    assert ft.main(["auto", pkg.takeover_id]) == 0
    assert len(_windows(sink)) == 1
    assert _launches(root, src)[-1]["successor"] != "S1"


def test_force_launch_never_resumes(tmp_path, monkeypatch):
    pkg, root, sink, src = _rewall(tmp_path, monkeypatch, s1_pid=os.getpid())
    assert ft.main(["auto", pkg.takeover_id, "--released", "--force-launch"]) == 0
    assert len(_windows(sink)) == 1
    assert _launches(root, src)[-1]["route"] != "resume"


def test_resume_not_fitting_launches_new(tmp_path, monkeypatch):
    pkg, root, sink, src = _rewall(tmp_path, monkeypatch, s1_pid=os.getpid(), window_tokens=1)
    assert ft.main(["auto", pkg.takeover_id]) == 0
    assert len(_windows(sink)) == 1
    assert not (root / "inbox" / "S1").exists() or not list((root / "inbox" / "S1").glob("*.md"))
