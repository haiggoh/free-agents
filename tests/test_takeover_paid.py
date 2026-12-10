"""0.77.0 Task 6: paid successor launch + hold by the gateway's wall verdict.

keyswitch 0.3.0 writes {verdict, wall, key, route, headroom_usd} into the manifest's
`keyswitch` block (Task 5). `fa-takeover auto` then: verdict=switch -> no hold, a PAID
successor (`joyia agent claude --resume <sid> --fork-session`) from the source cwd, or a
fresh session reading handoff.md when the source context is huge; otherwise the hold
follows the wall verdict (real -> none, premature -> hold, unknown -> today's evidence).
Every window goes through FA_NOTIFY_SINK; nothing opens, nothing touches live state.

Run: pytest tests/test_takeover_paid.py -q
"""
import json
import sys
import uuid
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent))
import test_takeover_hold as H  # noqa: E402  (fixtures: package, env, ledger, journal)

ft, fl = H.ft, H.fl


def _paid_pkg(tmp_path, monkeypatch, *, verdict="switch", wall="real", key: "str | None" = "Joyia-Code3",
              launch=None, others=False):
    pkg, root = H.make_package(tmp_path)
    sid = pkg.manifest["source"]["session_id"]
    lineage = pkg.manifest.get("lineage_root") or sid
    H.wall(root, lineage, sid, pkg.takeover_id, hint="YxHg", ts=H.iso(H.T0))
    mpath = root / pkg.takeover_id / "manifest.json"
    m = json.loads(mpath.read_text())
    m["keyswitch"] = {"verdict": verdict, "wall": wall, "key": key, "route": "joyia",
                      "headroom_usd": 27.5 if key else None}
    m["launch"] = launch or {"profile": None, "via": None}
    mpath.write_text(json.dumps(m))
    entries = {sid: [H.ledger_line(sid, 5.0)]}
    if others:
        entries["sess-live"] = [H.ledger_line("sess-live", 9.0)]
    led = H.write_ledger(tmp_path / "led", entries)
    sink = tmp_path / "sink.jsonl"
    H.auto_env(tmp_path, monkeypatch, sink, ledger=led)
    monkeypatch.delenv("FA_PAID_RESUME_MAX_CTX", raising=False)
    return pkg, root, sid, lineage, sink


def _windows(sink):
    return H.window_records(sink)


def test_switch_resume_argv_has_fork_session(tmp_path, monkeypatch):
    pkg, root, sid, lineage, sink = _paid_pkg(tmp_path, monkeypatch)
    assert ft.main(["auto", pkg.takeover_id]) == 0
    (w,) = _windows(sink)
    argv = w["argv"]
    assert argv[:6] == ["joyia", "agent", "claude", "--resume", sid, "--fork-session"]
    assert argv[6] == "--session-id" and uuid.UUID(argv[7]) and len(argv) == 8
    assert w["cwd"] == "/tmp"                       # joyia resolves the folder's key link
    launch = [e for e in fl.read(root, lineage) if e["kind"] == "launch"][-1]
    assert launch["route"] == "paid:Joyia-Code3" and launch["successor"] == argv[7]
    rec = json.loads((root / pkg.takeover_id / "launch.json").read_text())
    assert rec["route"] == "paid:Joyia-Code3" and rec["window"] == "terminal"


def test_profile_marker_relaunches_through_claude_projects(tmp_path, monkeypatch):
    pkg, root, sid, lineage, sink = _paid_pkg(tmp_path, monkeypatch,
                                              launch={"profile": "deep", "via": None})
    assert ft.main(["auto", pkg.takeover_id]) == 0
    argv = _windows(sink)[0]["argv"]
    assert argv[:11] == ["claude-projects", "/tmp", "--profile", "deep", "--via", "joyia",
                         "--exec", "--", "--resume", sid, "--fork-session"]
    assert argv[11] == "--session-id" and len(argv) == 13


def test_switch_huge_ctx_launches_fresh_with_handoff(tmp_path, monkeypatch):
    pkg, root, sid, lineage, sink = _paid_pkg(tmp_path, monkeypatch)
    proj = tmp_path / ".claude" / "projects" / "-tmp"
    proj.mkdir(parents=True)
    (proj / f"{sid}.jsonl").write_text(json.dumps(
        {"type": "user", "message": {"role": "user", "content": "x" * 4000}}) + "\n")
    monkeypatch.setenv("FA_PAID_RESUME_MAX_CTX", "100")
    assert ft.main(["auto", pkg.takeover_id]) == 0
    argv = _windows(sink)[0]["argv"]
    assert argv[:3] == ["joyia", "agent", "claude"] and "--resume" not in argv
    assert str(root / pkg.takeover_id / "handoff.md") in argv[3]


def test_invalid_max_ctx_aborts_loudly(tmp_path, monkeypatch, capsys):
    pkg, root, sid, lineage, sink = _paid_pkg(tmp_path, monkeypatch)
    monkeypatch.setenv("FA_PAID_RESUME_MAX_CTX", "lots")
    assert ft.main(["auto", pkg.takeover_id]) != 0
    assert "FA_PAID_RESUME_MAX_CTX" in capsys.readouterr().err
    assert _windows(sink) == []
    assert not (root / ".launched" / sid).exists(), "a refused launch releases its claim"


def test_switch_skips_hold(tmp_path, monkeypatch):
    pkg, root, sid, lineage, sink = _paid_pkg(tmp_path, monkeypatch, wall="premature",
                                              others=True)
    assert ft.main(["auto", pkg.takeover_id]) == 0
    assert [e["kind"] for e in fl.read(root, lineage)] == ["wall", "launch"]
    assert _windows(sink)[0]["argv"][0] == "joyia"


def test_real_wall_free_path_no_hold(tmp_path, monkeypatch):
    pkg, root, sid, lineage, sink = _paid_pkg(tmp_path, monkeypatch, verdict="handover",
                                              wall="real", key=None, others=True)
    assert ft.main(["auto", pkg.takeover_id]) == 0     # same-key evidence overridden: real
    argv = _windows(sink)[0]["argv"]
    assert argv[0] == str(tmp_path / "stub-launcher")  # today's free-lane launcher
    assert [e["kind"] for e in fl.read(root, lineage)] == ["wall", "launch"]


def test_premature_single_key_holds(tmp_path, monkeypatch):
    pkg, root, sid, lineage, sink = _paid_pkg(tmp_path, monkeypatch, verdict="handover",
                                              wall="premature", key=None, others=False)
    assert ft.main(["auto", pkg.takeover_id]) == ft.fa_lineage.EXIT_HELD
    assert [e["kind"] for e in fl.read(root, lineage)] == ["wall", "held"]
    assert _windows(sink) == []


@pytest.mark.parametrize("others,expect", [(False, 0), (True, 7)])
def test_unknown_keeps_same_key_evidence(tmp_path, monkeypatch, others, expect):
    pkg, root, sid, lineage, sink = _paid_pkg(tmp_path, monkeypatch, verdict="handover",
                                              wall="unknown", key=None, others=others)
    assert ft.main(["auto", pkg.takeover_id]) == expect


def test_recovered_source_never_launches_paid(tmp_path, monkeypatch):
    pkg, root, sid, lineage, sink = _paid_pkg(tmp_path, monkeypatch)
    monkeypatch.setattr(ft, "_source_recovered_after_wall", lambda _tp: True)
    assert ft.main(["auto", pkg.takeover_id]) != 0
    assert _windows(sink) == []
    assert json.loads((root / pkg.takeover_id / "launch.json").read_text())["outcome"] \
        == "SOURCE_RECOVERED"


def test_live_driver_gate_still_refuses_paid(tmp_path, monkeypatch):
    """The one-driver gate stays in front of the paid launch (--released never skips it)."""
    pkg, root, sid, lineage, sink = _paid_pkg(tmp_path, monkeypatch)
    monkeypatch.setattr(ft, "_gate", lambda r, m: (lineage, [], "deliver", "drv-live-1234"))
    assert ft.main(["auto", pkg.takeover_id, "--released"]) != 0
    assert _windows(sink) == []
