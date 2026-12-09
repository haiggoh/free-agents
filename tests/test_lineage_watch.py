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
