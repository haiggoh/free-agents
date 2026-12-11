"""Tests for `fa_lineage.py watch SID` (0.76.0): the inbox watcher a takeover successor arms at
launch, replacing the lineage Stop hook. Injected clocks only — no real sleeps; every root is a
tmp_path (never the live takeover root).

Run: pytest tests/test_lineage_watch.py -q
"""
import subprocess
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO / "bin"))
import fa_lineage as fl  # noqa: E402

SUCC = "bbbbbbbb-5555-6666-7777-888888888888"
OTHER = "cccccccc-0000-0000-0000-000000000000"
LINEAGE_PY = REPO / "bin" / "fa_lineage.py"


def fake_clock():
    box = [0.0]
    sleeps = []

    def sleep(s):
        sleeps.append(s)
        box[0] += s
    return (lambda: box[0]), sleep, sleeps


def plant(root, sid, name="d1.md", sub=None):
    d = root / "inbox" / sid
    if sub:
        d = d / sub
    d.mkdir(parents=True, exist_ok=True)
    (d / name).write_text("hello")


def test_arm_command_names_watch_and_sid():
    cmd = fl.arm_command(SUCC)
    assert cmd == f'python3 "{LINEAGE_PY.resolve()}" watch {SUCC}'


def test_watch_returns_0_and_names_rearm_when_mail(tmp_path, capsys):
    root = tmp_path / "takeovers"
    plant(root, SUCC)
    now, sleep, _ = fake_clock()
    assert fl.watch(root, SUCC, now=now, sleep=sleep) == 0
    out = capsys.readouterr().out
    assert out.startswith("INBOX: 1 message(s) for bbbbbbbb")
    assert f"watch {SUCC}" in out and "run_in_background" in out


def test_watch_times_out_1_without_mail(tmp_path, capsys):
    root = tmp_path / "takeovers"
    now, sleep, sleeps = fake_clock()
    assert fl.watch(root, SUCC, deadline_s=40, poll_s=20, now=now, sleep=sleep) == 1
    assert sleeps == [20, 20]
    assert "INBOX-WATCH: no message in 12 h" in capsys.readouterr().out


def test_watch_ignores_done_and_other_sid(tmp_path):
    root = tmp_path / "takeovers"
    plant(root, SUCC, sub="done")          # already drained
    plant(root, OTHER)                     # someone else's mail
    now, sleep, _ = fake_clock()
    assert fl.watch(root, SUCC, deadline_s=60, poll_s=20, now=now, sleep=sleep) == 1


def test_watch_mail_arriving_later_is_seen(tmp_path):
    root = tmp_path / "takeovers"
    now, base_sleep, _ = fake_clock()

    def sleep(s):
        base_sleep(s)
        plant(root, SUCC)                  # lands during the first wait
    assert fl.watch(root, SUCC, deadline_s=600, poll_s=20, now=now, sleep=sleep) == 0


def test_watch_stall_check_runs_every_third_poll_and_wins(tmp_path, capsys):
    root = tmp_path / "takeovers"
    now, sleep, _ = fake_clock()
    calls = []

    def stall():
        calls.append(now())
        return "DRIVER-STALLED: x" if len(calls) == 2 else None
    assert fl.watch(root, SUCC, deadline_s=10_000, poll_s=20, now=now, sleep=sleep,
                    stall_check=stall) == 0
    assert calls == [60.0, 120.0]
    assert capsys.readouterr().out.strip() == "DRIVER-STALLED: x"


def _cli(*args):
    return subprocess.run([sys.executable, str(LINEAGE_PY), *args],
                          capture_output=True, text=True, timeout=30)


def test_cli_watch_rejects_unsafe_sid():
    r = _cli("watch", "../x")
    assert r.returncode == 2 and "usage" in r.stderr.lower()


def test_cli_help_lists_watch():
    r = _cli("--help")
    assert r.returncode == 0 and "watch SID" in r.stdout


# --- 0.76.0 part C: the stood-down successor's dead-man check --------------------------

import json  # noqa: E402
from datetime import datetime, timedelta, timezone  # noqa: E402

A = "aaaaaaaa-1111-2222-3333-444444444444"
NOW = datetime(2026, 12, 9, 12, 0, tzinfo=timezone.utc)
GRACE = 720
FIXREC = (REPO / "tests" / "fixtures" / "transcripts" / "budget_wall.jsonl").read_text().splitlines()


def _z(dt):
    return dt.isoformat(timespec="seconds").replace("+00:00", "Z")


def _rec(line_no, ts):
    r = json.loads(FIXREC[line_no - 1])
    r["timestamp"] = _z(ts)
    return json.dumps(r)


def _reply(ts):
    return json.dumps({"type": "assistant", "timestamp": _z(ts), "uuid": "r-" + _z(ts),
                       "message": {"role": "assistant", "model": "claude-opus-5-5",
                                   "content": [{"type": "text", "text": "working"}]}})


def stood_down(root):
    """A walled, S(UCC) took over, A recovered (S stood down)."""
    fl.append(root, A, {"kind": "wall", "sid": A, "tk": "tk-1", "ts": _z(NOW - timedelta(minutes=60))})
    fl.append(root, A, {"kind": "launch", "tk": "tk-1", "successor": SUCC, "route": "r",
                        "ts": _z(NOW - timedelta(minutes=50))})
    fl.append(root, A, {"kind": "recovered", "sid": A, "why": "new_key",
                        "ts": _z(NOW - timedelta(minutes=20))})


def transcript(tmp_path, *lines):
    p = tmp_path / f"{A}.jsonl"
    p.write_text("\n".join(lines) + "\n")
    return lambda sid: str(p) if sid == A else None


def _wall_at(minutes_ago):
    return _rec(2, NOW - timedelta(minutes=minutes_ago))


def test_watch_resumes_when_driver_stalled_on_wall(tmp_path):
    root = tmp_path / "takeovers"
    stood_down(root)
    tf = transcript(tmp_path, _rec(1, NOW - timedelta(minutes=19)), _reply(NOW - timedelta(minutes=18)),
                    _wall_at(15))
    msg = fl.driver_stalled(root, SUCC, NOW, GRACE, tf)
    assert msg and msg.startswith("DRIVER-STALLED: aaaaaaaa") and f"watch {SUCC}" in msg
    last = fl.read(root, A)[-1]
    assert last["kind"] == "launch" and last["successor"] == SUCC and last["route"] == "resume-self"
    assert fl.driver(fl.read(root, A)) == SUCC
    assert fl.driver_stalled(root, SUCC, NOW, GRACE, tf) is None   # once: it drives now


def test_watch_no_resume_when_driver_ended_normally(tmp_path):
    root = tmp_path / "takeovers"
    stood_down(root)
    tf = transcript(tmp_path, _rec(1, NOW - timedelta(minutes=19)), _reply(NOW - timedelta(minutes=15)))
    assert fl.driver_stalled(root, SUCC, NOW, GRACE, tf) is None
    assert fl.driver(fl.read(root, A)) == A


def test_watch_no_resume_when_driver_recovered_after_wall(tmp_path):
    root = tmp_path / "takeovers"
    stood_down(root)
    tf = transcript(tmp_path, _wall_at(15), _reply(NOW - timedelta(minutes=14)))
    assert fl.driver_stalled(root, SUCC, NOW, GRACE, tf) is None


def test_watch_no_resume_when_launch_after_wall(tmp_path):
    root = tmp_path / "takeovers"
    stood_down(root)
    fl.append(root, A, {"kind": "launch", "tk": "tk-2", "successor": "S2", "route": "resume",
                        "ts": _z(NOW - timedelta(minutes=3))})        # B (or a new window) acted
    tf = transcript(tmp_path, _wall_at(15))
    assert fl.driver_stalled(root, SUCC, NOW, GRACE, tf) is None


def test_watch_no_resume_before_grace(tmp_path):
    root = tmp_path / "takeovers"
    stood_down(root)
    tf = transcript(tmp_path, _wall_at(5))                         # 300 s < 720 s
    assert fl.driver_stalled(root, SUCC, NOW, GRACE, tf) is None


def test_watch_no_resume_for_the_driver_itself(tmp_path):
    root = tmp_path / "takeovers"
    stood_down(root)
    tf = transcript(tmp_path, _wall_at(15))
    assert fl.driver_stalled(root, A, NOW, GRACE, tf) is None


def test_stall_message_points_at_a_newer_wall_package(tmp_path):
    root = tmp_path / "takeovers"
    stood_down(root)
    fl.append(root, A, {"kind": "wall", "sid": A, "tk": "tk-9", "ts": _z(NOW - timedelta(minutes=15))})
    (root / "tk-9").mkdir(parents=True)
    (root / "tk-9" / "handoff.md").write_text("h")
    tf = transcript(tmp_path, _wall_at(15))
    msg = fl.driver_stalled(root, SUCC, NOW, GRACE, tf)
    assert msg and str(root / "tk-9" / "handoff.md") in msg


def test_watch_no_resume_after_manual_takeback_newer_than_wall(tmp_path):
    """A takeback (recovered{why:manual}) AFTER the driver's last wall: the user is taking the
    work back by hand, so the stood-down successor must not grab it."""
    root = tmp_path / "takeovers"
    stood_down(root)
    fl.append(root, A, {"kind": "recovered", "sid": A, "why": "manual",
                        "ts": _z(NOW - timedelta(minutes=2))})
    tf = transcript(tmp_path, _wall_at(15))
    assert fl.driver_stalled(root, SUCC, NOW, GRACE, tf) is None
