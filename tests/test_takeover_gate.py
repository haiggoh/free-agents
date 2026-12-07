"""Tests for the lineage launch gate in `fa-takeover auto` / `launch` (plan Task 3).

One driver per lineage: no route may launch a successor while the lineage's driver is a live
successor other than the walled session. Windows go to the FA_NOTIFY_SINK seam; the takeover
root, HOME and the sessions registry are tmp_path (never the live ones).
Run: pytest tests/test_takeover_gate.py -q
"""
import json
import os
import subprocess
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
    assert ft.main(["auto", pkg2.takeover_id]) == ft.EXIT_REFUSED
    assert len(_windows(sink)) == 1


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
    for argv in (["auto", "{tk}"], ["launch", "{tk}"], ["auto", "{tk}", "--released"]):
        claim = root / ".launched" / src
        if claim.exists():
            claim.unlink()  # the per-episode claim is not what we test: only the gate remains
        pkg_n, _ = make_package(tmp_path)
        capsys.readouterr()
        rc = ft.main([a.replace("{tk}", pkg_n.takeover_id) for a in argv])
        assert rc == ft.EXIT_REFUSED, argv
        assert "driven by live successor" in capsys.readouterr().err, argv  # the GATE refused
    assert len(_launches(root, src)) == 1
    assert len(_windows(sink)) == 1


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
        bw._stub_keyswitch(t, monkeypatch, "exit 4")  # proceed; never the real joyia-keyswitch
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


# --- 0.75.0 Task 4: `fa-takeover takeback <sid-or-prefix>` ----------------------------------

SN_HOOK = REPO / "hooks" / "superseded-notice.py"


def _hook_env(tmp_path, **extra):
    env = {k: v for k, v in os.environ.items()
           if k not in ("FA_TAKEOVER_DIR", "XDG_STATE_HOME", "ANTHROPIC_AUTH_TOKEN", "ANTHROPIC_API_KEY")}
    env.update(HOME=str(tmp_path), FA_TAKEOVER_DIR=str(tmp_path / "takeovers"))
    env.update(extra)
    return env


def _run_notice_hook(tmp_path, sid, **extra):
    r = subprocess.run([sys.executable, str(SN_HOOK)],
                       input=json.dumps({"session_id": sid, "hook_event_name": "UserPromptSubmit",
                                         "prompt": "x"}),
                       capture_output=True, text=True, env=_hook_env(tmp_path, **extra), timeout=30)
    assert r.returncode == 0, r.stderr
    return json.loads(r.stdout)["hookSpecificOutput"]["additionalContext"]


def test_takeback_moves_driver_and_stands_down(tmp_path, monkeypatch, capsys):
    src = "aaaaaaaa-1111-2222-3333-444444444444"
    s1 = "bbbbbbbb-1111-2222-3333-444444444444"
    root = tmp_path / "takeovers"
    fl.append(root, src, {"kind": "wall", "sid": src, "key_hint": "AAAA", "uuid": "w1", "ts": _old_ts(40)})
    fl.append(root, src, {"kind": "launch", "tk": "tk-1", "successor": s1, "route": "r", "ts": _old_ts(30)})
    _register(tmp_path, s1, os.getpid())  # the successor is alive
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.setenv("FA_TAKEOVER_DIR", str(root))
    assert ft.main(["takeback", src[:8]]) == 0  # a unique prefix resolves
    out = capsys.readouterr().out
    assert out.count("\n") == 1 and src[:8] in out and s1[:8] in out  # exactly one line
    evs = fl.read(root, src)
    (rec,) = [e for e in evs if e["kind"] == "recovered"]
    assert rec["sid"] == src and rec["why"] == "manual"
    assert fl.driver(evs) == src
    text = _run_notice_hook(tmp_path, s1)  # the live successor's next turn gets the stand-down
    assert f"Your source session {src[:8]} is working again (manual)." in text
    assert "Please stop driving the branch" in text


def test_takeback_unknown_and_ambiguous(tmp_path, monkeypatch, capsys):
    root = tmp_path / "takeovers"
    s1 = "aaaa1111-0000-0000-0000-000000000000"
    s2 = "aaaa2222-0000-0000-0000-000000000000"
    fl.append(root, s1, {"kind": "wall", "sid": s1})
    fl.append(root, s2, {"kind": "wall", "sid": s2})
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.setenv("FA_TAKEOVER_DIR", str(root))
    assert ft.main(["takeback", "zzzz"]) == ft.EXIT_NOT_FOUND
    assert "no lineage session" in capsys.readouterr().err
    assert ft.main(["takeback", "aaaa"]) == ft.EXIT_USAGE  # ambiguous prefix
    assert "ambiguous" in capsys.readouterr().err


def test_takeback_help():
    r = subprocess.run([sys.executable, str(REPO / "bin" / "fa-takeover"), "takeback", "--help"],
                       capture_output=True, text=True, timeout=30)
    assert r.returncode == 0 and "takeback" in r.stdout and "session" in r.stdout.lower()
