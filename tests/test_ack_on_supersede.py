"""ack-on-supersede: when the takeover machinery supersedes a successor, that successor
will never drain its inbox, so its un-acked handoff deltas must get ack events in the
lineage journal — otherwise the resume-interrupted SessionStart hook reports
"successor <sid> never acked the last handoff delta" forever (measured 2026-12-21:
18 permanent lines across 12 journals, all dead bookkeeping).

Covers fa_lineage.ack_pending_deltas and the takeover-hold run_await_ack timeout path
(the two supersede sites).

Run: pytest tests/test_ack_on_supersede.py -q
Every test uses tmp_path roots; nothing opens a window or touches the live root.
"""
import importlib.machinery
import importlib.util
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO / "bin"))
import fa_lineage as fl  # noqa: E402


def _load(name, path):
    loader = importlib.machinery.SourceFileLoader(name, str(path))
    spec = importlib.util.spec_from_file_location(name, path, loader=loader)
    mod = importlib.util.module_from_spec(spec)
    sys.modules[name] = mod
    spec.loader.exec_module(mod)
    return mod


th = _load("takeover_hold_ack", REPO / "bin" / "takeover-hold.py")

SRC = "aaaaaaaa-0000-4aaa-8aaa-00000000000a"   # source session (journal owner)
X = "bbbbbbbb-0000-4bbb-8bbb-00000000000b"     # successor being superseded
Y = "cccccccc-0000-4ccc-8ccc-00000000000c"     # other successor — must stay untouched


def _seed(root):
    """Journal with: un-acked delta d1 to X, delta d2 to Y, standdown d3 to X (already acked)."""
    lp = fl.lineage_root_for(root, SRC)
    fl.append(root, lp, {"kind": "delta", "to": X, "delta_id": "d1", "what": "delta"})
    fl.append(root, lp, {"kind": "delta", "to": Y, "delta_id": "d2", "what": "delta"})
    fl.append(root, lp, {"kind": "delta", "to": X, "delta_id": "d3", "what": "standdown"})
    fl.append(root, lp, {"kind": "ack", "sid": X, "delta_id": "d3"})
    return lp


def _hook_acks(events):
    """The resume-interrupted hook's own clearing rule: acks keyed by delta_id."""
    return {e.get("delta_id") for e in events if e.get("kind") == "ack"}


def test_ack_pending_deltas_acks_only_target_unacked(tmp_path):
    lp = _seed(tmp_path)
    n = fl.ack_pending_deltas(tmp_path, lp, X)
    assert n == 1
    events = fl.read(tmp_path, lp)
    acks = _hook_acks(events)
    assert "d1" in acks and "d3" in acks
    assert "d2" not in acks                       # Y's delta untouched
    for e in events:                              # hook invariant: every X delta cleared
        if e.get("kind") == "delta" and e.get("to") == X:
            assert e["delta_id"] in acks


def test_ack_pending_deltas_idempotent(tmp_path):
    lp = _seed(tmp_path)
    assert fl.ack_pending_deltas(tmp_path, lp, X) == 1
    assert fl.ack_pending_deltas(tmp_path, lp, X) == 0
    assert len([e for e in fl.read(tmp_path, lp) if e.get("kind") == "ack"]) == 2


def test_await_ack_timeout_supersedes_and_acks(tmp_path):
    lp = _seed(tmp_path)
    calls = []

    class _Clock:
        def __init__(self):
            self.t = datetime(2026, 12, 21, tzinfo=timezone.utc)

        def __call__(self):
            return self.t

    clock = _Clock()

    def _sleep(_s):
        clock.t += timedelta(seconds=9999)        # jump past the ack deadline

    def _run(cmd, **_k):
        calls.append(cmd)
        return type("R", (), {"returncode": 0, "stdout": "", "stderr": ""})()

    res = th.run_await_ack(tmp_path, lp, "d1", now=clock, sleep=_sleep, run=_run)
    assert res == "timeout"
    events = fl.read(tmp_path, lp)
    assert any(e.get("kind") == "superseded" and e.get("sid") == X for e in events)
    assert "d1" in _hook_acks(events)             # the fix: no dangling un-acked delta
    assert calls and calls[0][-2:] == ["--released", "--force-launch"]
