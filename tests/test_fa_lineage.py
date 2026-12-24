"""Tests for bin/fa_lineage.py — lineage journal, driver fold, key/reset classifier (plan Task 1).

Every test uses a fresh tmp_path as the takeover root (never the live root).
Run: pytest tests/test_fa_lineage.py -q
"""
import json
import os
import subprocess
import sys
from datetime import datetime, timezone
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO / "bin"))
import fa_lineage as fl  # noqa: E402


def _t(s):
    return datetime.fromisoformat(s.replace("Z", "+00:00"))


def test_append_read_roundtrip(tmp_path):
    ev = fl.append(tmp_path, "A", {"kind": "wall", "sid": "A", "key_hint": "YxHg"})
    assert ev["ts"].endswith("Z")
    p = fl.journal_path(tmp_path, "A")
    assert p == tmp_path / "lineage" / "A.jsonl"
    assert (p.stat().st_mode & 0o777) == 0o600
    assert (p.parent.stat().st_mode & 0o777) == 0o700
    fl.append(tmp_path, "A", {"kind": "launch", "tk": "tk-1", "successor": "S1", "route": "r",
                              "ts": "2026-12-07T10:00:00Z"})
    evs = fl.read(tmp_path, "A")
    assert [e["kind"] for e in evs] == ["wall", "launch"]
    assert evs[1]["ts"] == "2026-12-07T10:00:00Z"  # an explicit ts is kept


def test_read_missing_file_is_empty(tmp_path):
    assert fl.read(tmp_path, "nope") == []


def test_read_skips_garbage_and_truncated_lines(tmp_path):
    p = fl.journal_path(tmp_path, "A")
    p.parent.mkdir(parents=True)
    p.write_text('{"kind":"wall","sid":"A"}\n{"kind":\n[1,2]\n{"kind":"launch","successor":"S1"}\n')
    evs = fl.read(tmp_path, "A")
    assert len(evs) == 2
    assert [e["kind"] for e in evs] == ["wall", "launch"]


def _encoded_len(ev):
    return len((json.dumps(ev, ensure_ascii=True, sort_keys=True) + "\n").encode("ascii"))


def test_append_refuses_oversize(tmp_path):
    """M1 R1b: the boundary is exact — 4000 bytes accepted, 4001 refused (nothing written)."""
    base = {"kind": "wall", "line": "", "ts": "2026-12-07T10:00:00Z"}
    n = 4000 - _encoded_len(base)
    ok = dict(base, line="x" * n)
    assert _encoded_len(ok) == 4000
    fl.append(tmp_path, "A", ok)
    try:
        fl.append(tmp_path, "A", dict(base, line="x" * (n + 1)))
    except ValueError:
        pass
    else:
        raise AssertionError("a 4001-byte line must raise ValueError")
    assert len(fl.read(tmp_path, "A")) == 1


def test_append_is_one_write_on_an_o_append_fd(tmp_path, monkeypatch):
    """M1 R1c: atomicity under concurrent writers = ONE os.write of the whole line on O_APPEND."""
    opens, writes = [], []
    real_open, real_write = fl.os.open, fl.os.write

    def rec_open(path, flags, *a):
        fd = real_open(path, flags, *a)
        opens.append((fd, flags))
        return fd

    def rec_write(fd, data):
        writes.append((fd, bytes(data)))
        return real_write(fd, data)
    monkeypatch.setattr(fl.os, "open", rec_open)
    monkeypatch.setattr(fl.os, "write", rec_write)
    ev = fl.append(tmp_path, "A", {"kind": "wall", "sid": "A"})
    (fd, flags), = opens
    assert flags & os.O_APPEND and flags & os.O_CREAT
    assert [w for w in writes if w[0] == fd] == [(fd, (json.dumps(ev, ensure_ascii=True, sort_keys=True) + "\n").encode())]


def test_live_name_guards(tmp_path):
    """M1 R5: pid 0 / negative / non-int / corrupt JSON never count; ANY live file for the id does."""
    d = tmp_path / "sessions"
    d.mkdir()
    for i, pid in enumerate((0, -1, "123", None)):
        (d / f"bad{i}.json").write_text(json.dumps({"sessionId": "S", "pid": pid}))
    (d / "trunc.json").write_text('{"sessionId": "S", "pid": ')
    assert fl.live_name("S", d) is None
    (d / "dead.json").write_text(json.dumps({"sessionId": "S", "pid": 999_999}))
    assert fl.live_name("S", d) is None
    (d / "live.json").write_text(json.dumps({"sessionId": "S", "pid": os.getpid(), "name": "n"}))
    assert fl.live_name("S", d) == "n"
    assert fl.live_name("", d) is None


def test_driver_fold():
    evs = [{"kind": "wall", "sid": "A"}]
    assert fl.driver(evs) == "A"
    evs.append({"kind": "launch", "tk": "tk-1", "successor": "S1"})
    assert fl.driver(evs) == "S1"
    evs.append({"kind": "wall", "sid": "A"})  # a later wall never moves the driver
    assert fl.driver(evs) == "S1"
    evs.append({"kind": "recovered", "sid": "A", "why": "new_key"})
    assert fl.driver(evs) == "A"
    evs.append({"kind": "launch", "tk": "tk-2", "successor": "S2"})
    assert fl.driver(evs) == "S2"
    assert fl.members(evs) == ["A", "S1", "S2"]
    assert fl.driver([]) is None


def test_driver_failed_launch_reverts_to_the_previous_driver():
    """Ghost successors (incident 2026-12-17, fb1c6b01/d57c9c70): a launch that verify proved
    NOT_STARTED must not leave a session that never existed as the driver."""
    evs = [{"kind": "wall", "sid": "A"},
           {"kind": "launch", "tk": "tk-1", "successor": "S1"},
           {"kind": "launch_failed", "tk": "tk-1", "successor": "S1"}]
    assert fl.driver(evs) == "A"
    evs += [{"kind": "launch", "tk": "tk-2", "successor": "S2"},
            {"kind": "launch", "tk": "tk-3", "successor": "S3"},
            {"kind": "launch_failed", "tk": "tk-3", "successor": "S3"}]
    assert fl.driver(evs) == "S2"  # reverts one step, not to the root


def test_driver_duplicate_launch_then_failure_still_reverts():
    """A re-journalled launch of the CURRENT driver must not record it as its own predecessor."""
    evs = [{"kind": "wall", "sid": "A"},
           {"kind": "launch", "tk": "tk-1", "successor": "S1"},
           {"kind": "launch", "tk": "tk-1", "successor": "S1"},
           {"kind": "launch_failed", "tk": "tk-1", "successor": "S1"}]
    assert fl.driver(evs) == "A"


def test_driver_failed_launch_of_a_non_driver_moves_nothing():
    evs = [{"kind": "wall", "sid": "A"},
           {"kind": "launch", "tk": "tk-1", "successor": "S1"},
           {"kind": "launch", "tk": "tk-2", "successor": "S2"},
           {"kind": "launch_failed", "tk": "tk-1", "successor": "S1"}]  # late, stale verdict
    assert fl.driver(evs) == "S2"
    # GLM review F1: when S2 then fails too, the revert must skip S1 (proven never started)
    evs.append({"kind": "launch_failed", "tk": "tk-2", "successor": "S2"})
    assert fl.driver(evs) == "A"


def test_driver_failed_relaunch_cycle_terminates():
    """S1 -> S2 -> S1 relaunch: a predecessor map would cycle (or lose A); both failing -> A."""
    evs = [{"kind": "wall", "sid": "A"},
           {"kind": "launch", "tk": "tk-1", "successor": "S1"},
           {"kind": "launch", "tk": "tk-2", "successor": "S2"},
           {"kind": "launch", "tk": "tk-3", "successor": "S1"},
           {"kind": "launch_failed", "tk": "tk-2", "successor": "S2"},
           {"kind": "launch_failed", "tk": "tk-3", "successor": "S1"}]
    assert fl.driver(evs) == "A"


def test_driver_relaunch_after_failure_is_the_driver_again():
    """A late successor (verify upgrades NOT_STARTED) re-appends its launch."""
    evs = [{"kind": "wall", "sid": "A"},
           {"kind": "launch", "tk": "tk-1", "successor": "S1"},
           {"kind": "launch_failed", "tk": "tk-1", "successor": "S1"},
           {"kind": "launch", "tk": "tk-1", "successor": "S1"}]
    assert fl.driver(evs) == "S1"
    # the relaunch CLEARED S1's failure: a later failed launch unwinds to S1, not past it
    evs += [{"kind": "launch", "tk": "tk-2", "successor": "S2"},
            {"kind": "launch_failed", "tk": "tk-2", "successor": "S2"}]
    assert fl.driver(evs) == "S1"


def test_lineage_root_for_successor_inherits(tmp_path):
    fl.append(tmp_path, "A", {"kind": "wall", "sid": "A"})
    fl.append(tmp_path, "A", {"kind": "launch", "tk": "tk-1", "successor": "S1", "route": "r"})
    assert fl.lineage_root_for(tmp_path, "S1") == "A"
    assert fl.lineage_root_for(tmp_path, "A") == "A"
    assert fl.lineage_root_for(tmp_path, "Z") == "Z"


def test_key_hint_never_longer_than_4():
    assert fl.key_hint("sk-abcdefgh1234") == "1234"
    assert fl.key_hint("short") == ""
    assert fl.key_hint("") == ""
    for tok in ("sk-" + "a" * 40, "12345678", "x" * 9):
        assert len(fl.key_hint(tok)) <= 4


def test_wall_key_hint():
    line = "Key=Joyia-Code-M4m (sk-...YxHg) Current cost: 40.0, Max budget: 40.0"
    assert fl.wall_key_hint(line) == "YxHg"
    assert fl.wall_key_hint("Budget has been exceeded! no key here") == ""


def test_reset_passed():
    assert fl.reset_passed(_t("2026-12-07T23:50:00Z"), _t("2026-12-08T00:05:00Z")) is False
    assert fl.reset_passed(_t("2026-12-07T23:50:00Z"), _t("2026-12-08T00:10:00Z")) is True
    assert fl.reset_passed(_t("2026-12-07T00:05:00Z"), _t("2026-12-07T23:59:00Z")) is False


def test_classify_revival():
    wall, pre, post = _t("2026-12-07T10:00:00Z"), _t("2026-12-07T10:30:00Z"), _t("2026-12-08T00:11:00Z")
    assert fl.classify_revival("YxHg", "YxHg", wall, pre) == "short_revival"
    assert fl.classify_revival("AbCd", "YxHg", wall, pre) == "true_recovery"
    assert fl.classify_revival("", "YxHg", wall, pre) == "short_revival"
    assert fl.classify_revival("", "YxHg", wall, post) == "true_recovery"


def test_render_lineage_section():
    evs = [{"kind": "wall", "sid": "A" * 36, "ts": "2026-12-07T10:00:00Z"},
           {"kind": "launch", "tk": "tk-1", "successor": "S" * 36, "route": "r",
            "ts": "2026-12-07T10:01:00Z"}]
    out = fl.render_lineage_section(evs, lambda sid: sid.startswith("S"))
    assert out.startswith("## Lineage")
    assert "AAAAAAAA" in out and "SSSSSSSS" in out
    row_s = next(ln for ln in out.splitlines() if ln.startswith("|") and "SSSSSSSS" in ln)
    assert "successor" in row_s and "alive" in row_s and "driver" in row_s
    row_a = next(ln for ln in out.splitlines() if ln.startswith("|") and "AAAAAAAA" in ln)
    assert "source" in row_a and "ended" in row_a and "driver" not in row_a
    assert "launch" in out and "wall" in out


def test_cli_help_and_unknown_flag(tmp_path):
    exe = [sys.executable, str(REPO / "bin" / "fa_lineage.py")]
    env = {"PATH": "/usr/bin:/bin", "HOME": str(tmp_path), "FA_TAKEOVER_DIR": str(tmp_path)}
    r = subprocess.run(exe + ["--help"], capture_output=True, text=True, env=env)
    assert r.returncode == 0 and "show" in r.stdout
    r = subprocess.run(exe + ["--bogus"], capture_output=True, text=True, env=env)
    assert r.returncode == 2 and "usage" in r.stderr.lower()
    fl.append(tmp_path, "A", {"kind": "wall", "sid": "A"})
    r = subprocess.run(exe + ["show", "A"], capture_output=True, text=True, env=env)
    assert r.returncode == 0 and "## Lineage" in r.stdout
    assert json.loads(fl.journal_path(tmp_path, "A").read_text().splitlines()[0])["kind"] == "wall"


# `show` read lineage/<ARG>.jsonl by literal name: an 8-char prefix or a successor's own id printed an
# EMPTY table with exit 0, so live double driving looked absent (2026-12-24, bcb8b177: prefix -> 0 rows,
# full id -> 7 rows incl. two live successors; one session then told 3 others "no driver recorded").
ROOT_R = "bcb8b177-a586-4ff3-ac46-a58f17b2e0fc"
SUCC_S = "99d6cf31-0000-4000-8000-000000000001"
FORK_F = "d34b758e-0000-4000-8000-000000000002"


def _show(tmp_path, monkeypatch, capsys, arg):
    monkeypatch.setenv("FA_TAKEOVER_DIR", str(tmp_path))
    monkeypatch.setenv("HOME", str(tmp_path))
    rc = fl.main(["show", arg])
    out, err = capsys.readouterr()
    rows = [ln.split("|")[1].strip() for ln in out.splitlines() if ln.startswith("| ") and "---" not in ln
            and not ln.startswith("| session")]
    return rc, rows, err


def _lineage_r(tmp_path):
    fl.append(tmp_path, ROOT_R, {"kind": "wall", "sid": ROOT_R})
    fl.append(tmp_path, ROOT_R, {"kind": "launch", "tk": "tk-1", "successor": SUCC_S, "route": "r"})
    fl.append(tmp_path, ROOT_R, {"kind": "recovered", "sid": FORK_F, "why": "manual"})


def test_show_resolves_an_eight_char_prefix(tmp_path, monkeypatch, capsys):
    _lineage_r(tmp_path)
    rc, rows, err = _show(tmp_path, monkeypatch, capsys, ROOT_R[:8])
    assert rc == 0, err
    assert {ROOT_R[:8], SUCC_S[:8]} <= set(rows)


def test_show_resolves_a_successor_to_its_lineage_root(tmp_path, monkeypatch, capsys):
    _lineage_r(tmp_path)
    rc, rows, _err = _show(tmp_path, monkeypatch, capsys, SUCC_S)
    assert rc == 0 and ROOT_R[:8] in rows and SUCC_S[:8] in rows


def test_show_resolves_a_member_named_only_by_recovered(tmp_path, monkeypatch, capsys):
    """A forked session sits in its parent's journal through wall/recovered, never a launch."""
    _lineage_r(tmp_path)
    rc, rows, _err = _show(tmp_path, monkeypatch, capsys, FORK_F[:8])
    assert rc == 0 and ROOT_R[:8] in rows and FORK_F[:8] in rows


def test_show_prefers_the_journal_that_launched_the_successor(tmp_path, monkeypatch, capsys):
    """A successor also mentioned (recovered) in a NEWER, unrelated journal still shows the lineage
    that launched it — the launch is the membership that decides who it succeeds."""
    _lineage_r(tmp_path)
    other = "eeee0000-0000-4000-8000-000000000005"
    fl.append(tmp_path, other, {"kind": "wall", "sid": other})
    fl.append(tmp_path, other, {"kind": "recovered", "sid": SUCC_S, "why": "manual"})
    os.utime(fl.journal_path(tmp_path, other), (2_000_000_000, 2_000_000_000))  # newest by mtime
    rc, rows, _err = _show(tmp_path, monkeypatch, capsys, SUCC_S[:8])
    assert rc == 0 and ROOT_R[:8] in rows and other[:8] not in rows


def test_show_a_launch_beats_the_successors_own_journal(tmp_path, monkeypatch, capsys):
    """Review F1: a successor that ALSO has a journal file of its own still shows the lineage that
    launched it — for the full id and the prefix alike."""
    _lineage_r(tmp_path)
    fl.append(tmp_path, SUCC_S, {"kind": "wall", "sid": SUCC_S})
    for arg in (SUCC_S, SUCC_S[:8]):
        rc, rows, _err = _show(tmp_path, monkeypatch, capsys, arg)
        assert rc == 0 and ROOT_R[:8] in rows, (arg, rows)


def test_show_empty_or_corrupt_journal_fails_loudly(tmp_path, monkeypatch, capsys):
    """Review F2: a 0-byte or garbage-only journal must not render an empty lineage with exit 0."""
    empty, garbage = "aaaa0000-0000-4000-8000-000000000006", "bbbb0000-0000-4000-8000-000000000007"
    (tmp_path / "lineage").mkdir(parents=True, exist_ok=True)
    fl.journal_path(tmp_path, empty).write_bytes(b"")
    fl.journal_path(tmp_path, garbage).write_text("not json\n{truncated\n")
    for arg in (empty, empty[:8], garbage):
        rc, rows, err = _show(tmp_path, monkeypatch, capsys, arg)
        assert rc == 1 and rows == [] and "no lineage journal" in err, (arg, rc, err)


def test_show_fork_resolves_to_the_journal_that_named_it_last(tmp_path, monkeypatch, capsys):
    """Review F4: by the newest event NAMING the fork, not by file mtime (which any event bumps)."""
    a, b = "aaaa1111-0000-4000-8000-000000000008", "bbbb1111-0000-4000-8000-000000000009"
    fl.append(tmp_path, a, {"kind": "recovered", "sid": FORK_F, "ts": "2026-12-23T10:00:00Z"})
    fl.append(tmp_path, b, {"kind": "recovered", "sid": FORK_F, "ts": "2026-12-23T12:00:00Z"})
    fl.append(tmp_path, a, {"kind": "wall", "sid": a, "ts": "2026-12-23T13:00:00Z"})  # bumps a's mtime
    os.utime(fl.journal_path(tmp_path, a), (2_000_000_000, 2_000_000_000))
    rc, _rows, err = _show(tmp_path, monkeypatch, capsys, FORK_F[:8])
    assert rc == 0 and f"lineage {b}" in err, err


def test_show_exact_id_beats_a_longer_id_it_prefixes(tmp_path, monkeypatch, capsys):
    """Review F6: the complete id is never 'ambiguous'."""
    fl.append(tmp_path, ROOT_R, {"kind": "launch", "tk": "tk-1", "successor": "s1", "route": "r"})
    fl.append(tmp_path, "q-root", {"kind": "wall", "sid": "s10"})
    rc, rows, err = _show(tmp_path, monkeypatch, capsys, "s1")
    assert rc == 0 and f"lineage {ROOT_R}" in err and "s1" in rows, err


def test_show_unknown_sid_fails_loudly(tmp_path, monkeypatch, capsys):
    _lineage_r(tmp_path)
    rc, rows, err = _show(tmp_path, monkeypatch, capsys, "deadbeef")
    assert rc == 1 and rows == []
    assert "no lineage journal" in err and "deadbeef" in err


def test_show_ambiguous_prefix_fails_and_names_the_candidates(tmp_path, monkeypatch, capsys):
    a, b = "abcd1111-0000-4000-8000-000000000003", "abcd2222-0000-4000-8000-000000000004"
    fl.append(tmp_path, a, {"kind": "wall", "sid": a})
    fl.append(tmp_path, b, {"kind": "wall", "sid": b})
    rc, rows, err = _show(tmp_path, monkeypatch, capsys, "abcd")
    assert rc == 2 and rows == []
    assert "ambiguous" in err and "abcd1111" in err and "abcd2222" in err


def test_show_unsafe_sid_is_a_usage_error_not_a_traceback(tmp_path, monkeypatch, capsys):
    rc, _rows, err = _show(tmp_path, monkeypatch, capsys, "../etc")
    assert rc == 2 and "unsafe" in err


def test_show_prefix_through_the_real_cli(tmp_path):
    """Spawn seam: the shipped entry point under a bare PATH, not only main()."""
    _lineage_r(tmp_path)
    exe = [sys.executable, str(REPO / "bin" / "fa_lineage.py")]
    env = {"PATH": "/usr/bin:/bin", "HOME": str(tmp_path), "FA_TAKEOVER_DIR": str(tmp_path)}
    r = subprocess.run(exe + ["show", SUCC_S[:8]], capture_output=True, text=True, env=env)
    assert r.returncode == 0, r.stderr
    assert f"| {ROOT_R[:8]} |" in r.stdout and f"| {SUCC_S[:8]} |" in r.stdout
