"""0.76.0 part A: a stand-down travels only through the lineage journal, and every delta states the
receiver's role — so the journal and the sessions can never disagree about who drives.

Every root is a tmp_path; FA_HOLD_SPAWN=0 (no real ack watcher); no window opens.
Run: pytest tests/test_lineage_standdown.py -q
"""
import json
import os
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO / "tests"))
sys.path.insert(0, str(REPO / "bin"))
import fa_lineage as fl  # noqa: E402
from test_superseded_notice import (  # noqa: E402
    OTHER_TOKEN, SRC, SUCC, _session_file, jlaunch, jwall, notice, run_as)
from test_lineage_inbox import ft  # noqa: E402

FIX = REPO / "tests" / "fixtures" / "transcripts"


def _inbox(tmp_path, sid=SUCC):
    return sorted((tmp_path / "takeovers" / "inbox" / sid).glob("*.md"))


def test_standdown_text_names_rearm():
    t = fl.standdown_text("11111111", "new key", fl.arm_command(SUCC))
    assert t.startswith("Your source session 11111111 is working again (new key).")
    assert f"watch {SUCC}" in t and "may come back to you" in t


def test_true_recovery_standdown_in_inbox_names_rearm(tmp_path):
    root = tmp_path / "takeovers"
    jwall(root, SRC, SRC, hint="AAAA")
    jlaunch(root, SRC, "tk-1", SUCC)
    _session_file(tmp_path, os.getpid())                        # successor alive
    notice(run_as(tmp_path, SRC, token=OTHER_TOKEN))            # new key -> true recovery
    (f,) = _inbox(tmp_path)
    assert f"watch {SUCC}" in f.read_text()
    # M1 finding: the stand-down must be IN the journal, not only in the inbox
    evs = fl.read(root, SRC)
    assert any(e["kind"] == "delta" and e["what"] == "standdown" and e["to"] == SUCC
               and e["delta_id"] == f.stem for e in evs), evs


def test_short_revival_notice_forbids_message_standdown(tmp_path):
    root = tmp_path / "takeovers"
    jwall(root, SRC, SRC, hint="AAAA")
    jlaunch(root, SRC, "tk-1", SUCC)
    _session_file(tmp_path, os.getpid())
    text = notice(run_as(tmp_path, SRC))                        # same key: short revival
    assert "Do NOT tell the successor to stand down by message" in text
    assert f"fa-takeover takeback {SRC[:8]}" in text


def test_takeback_delivers_inbox_standdown(tmp_path, monkeypatch):
    root = tmp_path / "takeovers"
    (tmp_path / "home").mkdir()
    monkeypatch.setenv("HOME", str(tmp_path / "home"))
    monkeypatch.setenv("FA_TAKEOVER_DIR", str(root))
    monkeypatch.setenv("FA_HOLD_SPAWN", "0")
    jwall(root, SRC, SRC, hint="AAAA")
    jlaunch(root, SRC, "tk-1", SUCC)
    _session_file(tmp_path, os.getpid())
    assert ft.main(["takeback", SRC[:8]]) == 0
    (f,) = _inbox(tmp_path)
    body = f.read_text()
    assert "manual take-back" in body and f"watch {SUCC}" in body
    evs = fl.read(root, SRC)
    assert any(e["kind"] == "delta" and e["what"] == "standdown" and e["to"] == SUCC for e in evs)
    assert fl.driver(evs) == SRC


def test_delta_asserts_driver_role_even_when_empty(tmp_path):
    src = tmp_path / "src.jsonl"
    src.write_text((FIX / "budget_wall.jsonl").read_text())
    manifest = {"source": {"session_id": SRC, "transcript_path": str(src), "line_count": 10**6}}
    md, _tok = fl.build_delta(manifest)
    assert md.startswith(f"## Delta from source {SRC[:8]}")
    assert "You are the driver of this lineage" in md and "none = nothing new" in md


def test_delta_with_records_still_asserts_role(tmp_path):
    src = tmp_path / "src.jsonl"
    src.write_text((FIX / "budget_wall.jsonl").read_text())
    manifest = {"source": {"session_id": SRC, "transcript_path": str(src), "line_count": 0}}
    md, _tok = fl.build_delta(manifest)
    assert "You are the driver of this lineage" in md
    assert json.dumps(md)  # renders as text


# ---- verify-source: a stand-down is only good while its source can still act ----------
# Incident 2026-12-16 (mp-0-12-tui): a revived source sent a stand-down, then budget-walled
# AGAIN. The successor verified the user's pick in the source transcript (mid-transcript
# evidence) but never read the TAIL, where the second wall was visible — so it accepted a
# stale stand-down and the work sat driverless. verify-source reads the tail.

def _project_transcript(tmp_path, name, sid=SRC):
    d = tmp_path / ".claude" / "projects" / "p1"
    d.mkdir(parents=True, exist_ok=True)
    p = d / f"{sid}.jsonl"
    p.write_text((FIX / name).read_text())
    return p


def test_verify_source_trailing_wall_is_stale(tmp_path, monkeypatch):
    monkeypatch.setenv("HOME", str(tmp_path))
    _project_transcript(tmp_path, "budget_wall.jsonl")
    out = fl.verify_source(SRC)
    assert out.startswith("SOURCE-WALLED"), out
    assert "STALE" in out and "driver" in out


def test_verify_source_recovered_after_wall_is_active(tmp_path, monkeypatch):
    monkeypatch.setenv("HOME", str(tmp_path))
    reply = json.dumps({"type": "assistant", "timestamp": "2026-11-19T03:05:00.000Z",
                        "message": {"role": "assistant", "model": "claude-opus-5-5",
                                    "content": [{"type": "text", "text": "back at it"}]}}) + "\n"
    _project_transcript(tmp_path, "budget_wall.jsonl").write_text(
        (FIX / "budget_wall.jsonl").read_text() + reply)
    assert fl.verify_source(SRC).startswith("SOURCE-ACTIVE")


def test_verify_source_no_wall_is_active(tmp_path, monkeypatch):
    monkeypatch.setenv("HOME", str(tmp_path))
    _project_transcript(tmp_path, "basic.jsonl")
    assert fl.verify_source(SRC).startswith("SOURCE-ACTIVE")


def test_verify_source_missing_transcript_is_unknown(tmp_path, monkeypatch):
    monkeypatch.setenv("HOME", str(tmp_path))
    assert fl.verify_source(SRC).startswith("SOURCE-UNKNOWN")


def test_verify_source_cli_resolves_short_id(tmp_path, monkeypatch, capsys):
    monkeypatch.setenv("HOME", str(tmp_path))
    _project_transcript(tmp_path, "budget_wall.jsonl")
    assert fl.main(["verify-source", SRC[:8]]) == 0
    assert "SOURCE-WALLED" in capsys.readouterr().out


def test_verify_source_unsafe_sid_exits_usage(tmp_path, monkeypatch):
    monkeypatch.setenv("HOME", str(tmp_path))
    assert fl.main(["verify-source", "../escape"]) == 2


def test_standdown_text_names_verify_source():
    t = fl.standdown_text("11111111", "new key", fl.arm_command(SUCC))
    assert "verify-source 11111111" in t
    assert "driver" in t
