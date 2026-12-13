"""fa-takeover handover (0.82.0): a user-run command that hands the driver role BACK to a
successor by recording it in the lineage journal — the one channel superseded-notice reads.

Scenario (waypoint fa-takeover-handback): source walled, successor launched, source recovered
(driver = source), but the user wants the successor to keep driving. `fa-takeover handover
<successor> --from <source>` appends launch{route:"handover"} (the fold already moves the driver
on any launch) and delivers an inbox notice to the successor.

Every test uses tmp_path roots (FA_TAKEOVER_DIR / HOME); FA_HOLD_SPAWN=0; nothing opens a window
or touches the live root.

Run: pytest tests/test_fa_takeover_handover.py -q
"""
import os
import subprocess
import sys
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO / "tests"))
sys.path.insert(0, str(REPO / "bin"))
import fa_lineage as fl  # noqa: E402
from test_superseded_notice import (  # noqa: E402
    OTHER_TOKEN, SRC, SUCC, _session_file, jlaunch, jwall, notice, run_as)
from test_lineage_inbox import ft  # noqa: E402


def _env(tmp_path, monkeypatch, root):
    (tmp_path / "home").mkdir(exist_ok=True)
    monkeypatch.setenv("HOME", str(tmp_path / "home"))
    monkeypatch.setenv("FA_TAKEOVER_DIR", str(root))
    monkeypatch.setenv("FA_HOLD_SPAWN", "0")


def _plant(tmp_path, monkeypatch, *, recovered=True):
    """wall(SRC) -> launch(SUCC) -> [recovered(SRC)]: driver is SRC when recovered else SUCC."""
    root = tmp_path / "takeovers"
    jwall(root, SRC, SRC, hint="AAAA")
    jlaunch(root, SRC, "tk-1", SUCC)
    if recovered:
        fl.append(root, SRC, {"kind": "recovered", "sid": SRC, "why": "manual"})
    _env(tmp_path, monkeypatch, root)
    return root


def _inbox(root, sid=SUCC):
    return sorted((root / "inbox" / sid).glob("*.md"))


def test_handover_moves_driver_and_delivers_role_notice(tmp_path, monkeypatch):
    root = _plant(tmp_path, monkeypatch)
    _session_file(tmp_path, os.getpid())
    assert fl.driver(fl.read(root, SRC)) == SRC
    assert ft.main(["handover", SUCC[:8], "--from", SRC]) == 0
    evs = fl.read(root, SRC)
    hov = [e for e in evs if e.get("kind") == "launch" and e.get("route") == "handover"]
    assert len(hov) == 1 and hov[0]["successor"] == SUCC and hov[0]["by"] == SRC
    assert fl.driver(evs) == SUCC
    (f,) = _inbox(root)
    body = f.read_text()
    assert "driver" in body and f"watch {SUCC}" in body
    assert any(e["kind"] == "delta" and e["what"] == "handover" and e["to"] == SUCC
               and e["delta_id"] == f.stem for e in evs)


def test_handover_does_not_spawn_ack_watcher(tmp_path, monkeypatch):
    root = _plant(tmp_path, monkeypatch)
    monkeypatch.delenv("FA_HOLD_SPAWN", raising=False)   # the spawn seam is live again
    calls = []
    monkeypatch.setattr(subprocess, "Popen", lambda *a, **_k: calls.append(a))
    assert ft.main(["handover", SUCC[:8], "--from", SRC]) == 0
    assert calls == []                                   # journal already moved the driver
    fl.deliver(root, SRC, SUCC, "delta", "planted positive")   # a real delta DOES spawn
    assert len(calls) == 1


def test_handover_refuses_when_caller_not_driver(tmp_path, monkeypatch):
    root = _plant(tmp_path, monkeypatch, recovered=False)   # driver is SUCC
    n0 = len(fl.read(root, SRC))
    assert ft.main(["handover", SUCC[:8], "--from", SRC]) == 3
    evs = fl.read(root, SRC)
    assert len(evs) == n0 and fl.driver(evs) == SUCC
    assert not any(e.get("route") == "handover" for e in evs)


def test_handover_refuses_unknown_successor(tmp_path, monkeypatch, capsys):
    _plant(tmp_path, monkeypatch)
    assert ft.main(["handover", "zzzzzzzz", "--from", SRC]) == 4
    err = capsys.readouterr().err
    assert SRC[:8] in err and SUCC[:8] in err   # the member list is printed


def test_handover_needs_from_without_env(tmp_path, monkeypatch):
    root = _plant(tmp_path, monkeypatch)
    monkeypatch.delenv("CLAUDE_CODE_SESSION_ID", raising=False)
    n0 = len(fl.read(root, SRC))
    assert ft.main(["handover", SUCC[:8]]) == 2
    assert len(fl.read(root, SRC)) == n0


def test_handover_unknown_lineage(tmp_path, monkeypatch):
    root = tmp_path / "takeovers"
    _env(tmp_path, monkeypatch, root)
    assert ft.main(["handover", SUCC[:8],
                    "--from", "deadbeef-0000-0000-0000-000000000000"]) == 4


def test_hook_handed_over_text_to_old_driver(tmp_path, monkeypatch):
    _plant(tmp_path, monkeypatch)
    _session_file(tmp_path, os.getpid())
    assert ft.main(["handover", SUCC[:8], "--from", SRC]) == 0
    notice(run_as(tmp_path, SRC))          # first turn: the revival is classified (short)
    text = notice(run_as(tmp_path, SRC))   # second turn: journal_standdown fires
    assert "handed" in text and SUCC[:8] in text and SRC[:8] in text


def test_source_turns_after_handover_do_not_retake(tmp_path, monkeypatch):
    """No ping-pong: once the source's new-key recovery is classified and the user hands the
    role over, the source's later turns must not record a second recovery (the per-wall
    .revival-classified marker). Mutating that marker check turns this red."""
    root = _plant(tmp_path, monkeypatch, recovered=False)
    _session_file(tmp_path, os.getpid())
    assert run_as(tmp_path, SRC, token=OTHER_TOKEN).returncode == 0   # new key -> recovered
    assert fl.driver(fl.read(root, SRC)) == SRC
    assert ft.main(["handover", SUCC[:8], "--from", SRC]) == 0
    for _ in range(3):
        assert run_as(tmp_path, SRC, token=OTHER_TOKEN).returncode == 0
    assert fl.driver(fl.read(root, SRC)) == SUCC


def test_true_recovery_notice_names_handover(tmp_path):
    root = tmp_path / "takeovers"
    jwall(root, SRC, SRC, hint="AAAA")
    jlaunch(root, SRC, "tk-1", SUCC)
    _session_file(tmp_path, os.getpid())
    text = notice(run_as(tmp_path, SRC, token=OTHER_TOKEN))   # new key -> true recovery
    assert f"fa-takeover handover {SUCC[:8]}" in text


def test_parser_has_handover(capsys):
    ns = ft.build_parser().parse_args(["handover", "x", "--from", "y"])
    assert ns.command == "handover" and ns.successor == "x" and getattr(ns, "from") == "y"
    with pytest.raises(SystemExit) as ei:
        ft.build_parser().parse_args(["--help"])
    assert ei.value.code == 0
    assert "handover" in capsys.readouterr().out
