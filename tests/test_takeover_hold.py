"""Tests for the premature-wall hold (plan Task 5).

Ledger evidence -> hold -> watcher release (quiet / cap / newer package) -> SessionStart
backstop. Every test uses tmp_path roots (FA_TAKEOVER_DIR, FA_COST_LEDGER_DIR); now, sleep,
release and the launch subprocess are all injected, so nothing sleeps, opens a window, or
touches the live takeover root / cost ledger.

Run: pytest tests/test_takeover_hold.py -q
"""
import importlib.machinery
import importlib.util
import json
import os
import subprocess
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO / "bin"))
import fa_lineage as fl  # noqa: E402
import fa_capture  # noqa: E402


def _load(name, path):
    loader = importlib.machinery.SourceFileLoader(name, str(path))
    spec = importlib.util.spec_from_file_location(name, path, loader=loader)
    mod = importlib.util.module_from_spec(spec)
    sys.modules[name] = mod
    spec.loader.exec_module(mod)
    return mod


ft = _load("fa_takeover", REPO / "bin" / "fa-takeover")
bwc = _load("budget_wall_capture", REPO / "bin" / "budget-wall-capture.py")
th = _load("takeover_hold", REPO / "bin" / "takeover-hold.py")

FIX = REPO / "tests" / "fixtures" / "transcripts"
T0 = datetime(2026, 12, 7, 12, 0, tzinfo=timezone.utc)


def iso(dt):
    return dt.isoformat(timespec="seconds").replace("+00:00", "Z")


def make_package(root_dir, *, mode="continue"):
    root = root_dir / "takeovers"
    route = fa_capture.resolve_takeover_route(None)
    pkg = fa_capture.build_package(
        str(FIX / "budget_wall.jsonl"), cwd="/tmp", dest_route=route.alias,
        dest_window_tokens=route.window_tokens,
        base_overhead_tokens=fa_capture.DEFAULT_BASE_OVERHEAD_TOKENS,
        reason="budget wall test", scanner=None, mode=mode)
    fa_capture.write_package(pkg, root)
    return pkg, root


def auto_env(tmp_path, monkeypatch, sink, *, spawn="0", ledger=None):
    """The auto-path env + the hold's spawn seam (FA_HOLD_SPAWN=0: record/spawn nothing)."""
    lef = tmp_path / "last-effort-empty.json"
    lef.write_text("{}")
    env = {"HOME": str(tmp_path),
           "FA_TAKEOVER_DIR": str(tmp_path / "takeovers"),
           "FA_NOTIFY_SINK": str(sink),
           "FA_TAKEOVER_DETACHED_VERIFY": "0",
           "FA_TAKEOVER_LAUNCHER": str(tmp_path / "stub-launcher"),
           "FA_SECRET_SCANNER": str(REPO / "tests" / "fixtures" / "stub_redact_secret.py"),
           "LA_LAST_EFFORT_FILE": str(lef),
           "FA_AUTO_TAKEOVER": "1",
           "FA_HOLD_SPAWN": spawn}
    if ledger is not None:
        env["FA_COST_LEDGER_DIR"] = str(ledger)
    for k, v in env.items():
        monkeypatch.setenv(k, v)
    stub = tmp_path / "stub-launcher"
    stub.write_text("#!/usr/bin/env bash\nexit 0\n")
    stub.chmod(0o755)
    ksdir = tmp_path / "stub-ks"
    ksdir.mkdir(exist_ok=True)
    (ksdir / "joyia-keyswitch").write_text("#!/usr/bin/env bash\nexit 4\n")
    (ksdir / "joyia-keyswitch").chmod(0o755)
    monkeypatch.setenv("FA_KEYSWITCH_BIN", str(ksdir / "joyia-keyswitch"))


TODAY = datetime.now(timezone.utc).strftime("%Y-%m-%d")   # M2 F2: fixtures must never date-lock


def ledger_line(sid, cum, hint="YxHg", day=None):
    return f"{day or TODAY} {cum} 0 k={hint}\n"


def write_ledger(ledger_dir, entries):
    """entries: {sid: [line, ...]} -> <ledger_dir>/<sid> files."""
    ledger_dir = Path(ledger_dir)
    ledger_dir.mkdir(parents=True, exist_ok=True)
    for sid, lines in entries.items():
        (ledger_dir / sid).write_text("".join(lines))
    return ledger_dir


def window_records(sink):
    if not Path(sink).exists():
        return []
    recs = [json.loads(ln) for ln in Path(sink).read_text().splitlines() if ln.strip()]
    # K5a: spawn-kit lines ({"surface": ...}) share the sink; they are not window records
    return [r for r in recs if not ("surface" in r and "kind" not in r)]


def wall(root, lineage, sid, tk, *, hint="YxHg", ts=None):
    ev = {"kind": "wall", "sid": sid, "key_hint": hint, "tk": tk, "line": 1, "uuid": None}
    if ts is not None:
        ev["ts"] = ts
    return fl.append(root, lineage, ev)


def held(root, lineage, tk, *, cap_at, snapshot, ts=T0):
    return fl.append(root, lineage, {"kind": "held", "tk": tk, "hint": "YxHg",
                                    "cap_at": iso(cap_at), "snapshot": snapshot, "ts": iso(ts)})



BUDGET_TEXT = ("API Error: 422 Budget has been exceeded! Key=Test-Key (sk-...test) "
               "Current cost: 40.00000000000001, Max budget: 40.0")


def base_env_like(tmp_path):
    """The hook tests' hermetic env (HOME empty, stub scanner, no real launchctl, and — M2 F1 —
    the launch leg is fenced too: sink + stub launcher + stub keyswitch, so the capture path can
    never reach a real osascript/Terminal window or a real key-switch helper from PATH)."""
    stub = tmp_path / "stub-launcher"
    stub.write_text("#!/usr/bin/env bash\nexit 0\n")
    stub.chmod(0o755)
    ksdir = tmp_path / "stub-ks"
    ksdir.mkdir(exist_ok=True)
    (ksdir / "joyia-keyswitch").write_text("#!/usr/bin/env bash\nexit 4\n")
    (ksdir / "joyia-keyswitch").chmod(0o755)
    return {"HOME": str(tmp_path), "FA_TAKEOVER_DIR": str(tmp_path / "takeovers"),
            "ANTHROPIC_BASE_URL": "https://llmgw.example/v1",
            "FA_SECRET_SCANNER": str(REPO / "tests" / "fixtures" / "stub_redact_secret.py"),
            "FA_ENSURE_WATCHER": "0",
            "FA_NOTIFY_SINK": str(tmp_path / "sink.jsonl"),
            "FA_TAKEOVER_LAUNCHER": str(stub),
            "FA_TAKEOVER_DETACHED_VERIFY": "0",
            "FA_KEYSWITCH_BIN": str(ksdir / "joyia-keyswitch")}


def clock_from(t0=T0):
    """(now, sleep, ticks) — every sleep advances the SAME clock by the poll interval."""
    box = [t0]
    return lambda: box[0], (lambda s: box.__setitem__(0, box[0] + timedelta(seconds=s))), box


# --- no hold: launch now -----------------------------------------------------


def test_no_ledger_launches_now(tmp_path, monkeypatch, capsys):
    pkg, root = make_package(tmp_path)
    sid = pkg.manifest["source"]["session_id"]
    lineage = pkg.manifest.get("lineage_root") or sid
    wall(root, lineage, sid, pkg.takeover_id, hint="YxHg", ts=iso(T0))
    sink = tmp_path / "sink.jsonl"
    auto_env(tmp_path, monkeypatch, sink, ledger=tmp_path / "missing-ledger")
    assert ft.main(["auto", pkg.takeover_id]) == 0
    kinds = [e["kind"] for e in fl.read(root, lineage)]
    assert kinds == ["wall", "launch"], kinds          # no hold: it launches
    assert "Takeover held" not in capsys.readouterr().out


def test_only_self_on_key_launches_now(tmp_path, monkeypatch):
    """Another session on ANOTHER key is not evidence; only self on this key is not either."""
    pkg, root = make_package(tmp_path)
    sid = pkg.manifest["source"]["session_id"]
    lineage = pkg.manifest.get("lineage_root") or sid
    wall(root, lineage, sid, pkg.takeover_id, hint="YxHg", ts=iso(T0))
    led = write_ledger(tmp_path / "led", {sid: [ledger_line(sid, 5.0)],
                                          "sess-other-key": [ledger_line("sess-other-key", 9.0, hint="AbCd")]})
    sink = tmp_path / "sink.jsonl"
    auto_env(tmp_path, monkeypatch, sink, ledger=led)
    assert fl.read_ledger(led, TODAY) != {}
    assert fl.same_key_others(fl.read_ledger(led, TODAY), "YxHg", sid) == {}
    assert ft.main(["auto", pkg.takeover_id]) == 0
    assert [e["kind"] for e in fl.read(root, lineage)] == ["wall", "launch"]

# --- the hold ----------------------------------------------------------------


def test_other_same_key_session_holds(tmp_path, monkeypatch, capsys):
    pkg, root = make_package(tmp_path)
    sid = pkg.manifest["source"]["session_id"]
    lineage = pkg.manifest.get("lineage_root") or sid
    wall(root, lineage, sid, pkg.takeover_id, hint="YxHg", ts=iso(T0))
    led = write_ledger(tmp_path / "led", {sid: [ledger_line(sid, 5.0)],
                                          "sess-live": [ledger_line("sess-live", 9.0)]})
    sink = tmp_path / "sink.jsonl"
    auto_env(tmp_path, monkeypatch, sink, ledger=led)
    monkeypatch.setenv("FA_HOLD_CAP_S", "600")
    rc = ft.main(["auto", pkg.takeover_id])
    assert rc == 7, "a held package must return the NEW exit code EXIT_HELD=7"
    out = capsys.readouterr().out
    # M2 row 2b: the notice is pinned as a LITERAL string (every clause) — never against the
    # module constant, which would move with any rewording (asserting on the fake)
    hhmm = iso(T0 + timedelta(seconds=600))[11:16]
    expected = ("fa-takeover: Takeover held: this looks like an early stop (the same key is still "
                f"in use by another session). It starts by {hhmm} at the latest.\n")
    assert out == expected, out
    evs = fl.read(root, lineage)
    assert [e["kind"] for e in evs] == ["wall", "held"]      # nothing launched
    h = evs[1]
    assert h["cap_at"] == iso(T0 + timedelta(seconds=600))   # from the FIRST wall ts of this hold
    assert h["snapshot"] == {"sess-live": 9.0}
    assert window_records(sink) == []                         # FA_HOLD_SPAWN=0: no watcher either


def test_hold_aborts_loudly_on_a_bad_ledger_dir(tmp_path, monkeypatch, capsys):
    pkg, root = make_package(tmp_path)
    sid = pkg.manifest["source"]["session_id"]
    lineage = pkg.manifest.get("lineage_root") or sid
    wall(root, lineage, sid, pkg.takeover_id, ts=iso(T0))
    sink = tmp_path / "sink.jsonl"
    auto_env(tmp_path, monkeypatch, sink)
    monkeypatch.setenv("FA_COST_LEDGER_DIR", "relative/path")
    assert ft.main(["auto", pkg.takeover_id]) == 2
    assert "FA_COST_LEDGER_DIR" in capsys.readouterr().err


def test_hold_spawns_detached_watcher(tmp_path, monkeypatch):
    """M2 row 2d / Finding 3: the production spawn has coverage — FA_HOLD_SPAWN unset means
    takeover-hold.py --hold <lineage> <tk> is Popen'd detached with stdio to <root>/hold.log."""
    pkg, root = make_package(tmp_path)
    sid = pkg.manifest["source"]["session_id"]
    lineage = pkg.manifest.get("lineage_root") or sid
    wall(root, lineage, sid, pkg.takeover_id, hint="YxHg", ts=iso(T0))
    led = write_ledger(tmp_path / "led", {"sess-live": [ledger_line("sess-live", 9.0)]})  # real clock: TODAY
    sink = tmp_path / "sink.jsonl"
    auto_env(tmp_path, monkeypatch, sink, spawn="1", ledger=led)   # seam OFF: really spawn
    monkeypatch.setenv("FA_HOLD_CAP_S", "600")
    spawned = []

    class FakePopen:
        def __init__(self, argv, **kw):
            spawned.append((argv, kw))

    monkeypatch.setattr(ft.subprocess, "Popen", FakePopen)
    assert ft.main(["auto", pkg.takeover_id]) == 7
    assert len(spawned) == 1, spawned
    argv, kw = spawned[0]
    assert argv[1].endswith("takeover-hold.py")
    assert argv[2:] == ["--hold", lineage, pkg.takeover_id]
    assert kw.get("start_new_session") is True
    assert kw.get("stdout") is not None and kw["stdout"].name.endswith("hold.log")


# --- the watcher's release rules --------------------------------------------


def test_release_when_quiet(tmp_path, monkeypatch):
    root = tmp_path / "takeovers"
    wall(root, "L", "sessA", "tk-1", ts=iso(T0))
    held(root, "L", "tk-1", cap_at=T0 + timedelta(seconds=600), snapshot={"sess-live": 9.0})
    # the ledger is PRESENT and FLAT (the snapshot sid still holds exactly 9.0): the quiet
    # clock must elapse anyway — an unchanged cumulative is not activity
    led = write_ledger(tmp_path / "led",
                   {"sess-live": [ledger_line("sess-live", 9.0, day="2026-12-07")]})  # injected clock's day
    monkeypatch.setenv("FA_COST_LEDGER_DIR", str(led))
    now, sleep, box = clock_from()
    seen = []
    polls = [0]

    def bounded_sleep(s):  # a hold that never releases must fail, not hang the suite
        polls[0] += 1
        assert polls[0] <= 40, "never released: the quiet clock never elapsed"
        sleep(s)

    th.run_hold(root, "L", "tk-1", now=now, sleep=bounded_sleep,
                release=lambda *a, **k: seen.append((a, k)))
    assert len(seen) == 1, seen
    (args, _), = seen
    assert args[3] == "quiet" and "tk-1" in args
    assert polls[0] == 10, polls[0]   # 300 s of quiet at a 30 s poll — not a poll earlier
    # an injected release leaves the journal alone: wall + held only
    assert [e["kind"] for e in fl.read(root, "L")] == ["wall", "held"]


def test_rise_resets_the_quiet_clock(tmp_path, monkeypatch):
    """Still spending resets the clock: quiet is 300 s from the LAST rise, not the hold start."""
    root = tmp_path / "takeovers"
    led = write_ledger(tmp_path / "led",
                   {"sess-live": [ledger_line("sess-live", 9.0, day="2026-12-07")]})  # injected clock's day
    wall(root, "L", "sessA", "tk-1", ts=iso(T0))
    held(root, "L", "tk-1", cap_at=T0 + timedelta(seconds=600), snapshot={"sess-live": 9.0})
    monkeypatch.setenv("FA_COST_LEDGER_DIR", str(led))
    now, sleep, box = clock_from()
    seen, polls = [], [0]

    def sleep_then_spend(s):  # polls 1-5 keep spending; from poll 6 the ledger is flat
        polls[0] += 1
        assert polls[0] <= 40, "never released: the quiet clock never elapsed"
        sleep(s)
        if polls[0] <= 5:
            write_ledger(led, {"sess-live": [ledger_line("sess-live", 9.0 + polls[0],
                                                        day="2026-12-07")]})

    th.run_hold(root, "L", "tk-1", now=now, sleep=sleep_then_spend,
                release=lambda *a, **k: seen.append(a))
    assert [a[3] for a in seen] == ["quiet"], seen
    assert polls[0] == 15, polls[0]    # last rise at poll 5 (t=150) + 300 s of quiet = poll 15


def test_release_at_cap_from_first_wall(tmp_path, monkeypatch):
    """Still in use (the ledger keeps rising) — the cap from the FIRST wall still releases."""
    root = tmp_path / "takeovers"
    led = write_ledger(tmp_path / "led",
                   {"sess-live": [ledger_line("sess-live", 9.0, day="2026-12-07")]})  # injected clock's day
    wall(root, "L", "sessA", "tk-1", ts=iso(T0))
    held(root, "L", "tk-1", cap_at=T0 + timedelta(seconds=600), snapshot={"sess-live": 9.0})
    now, sleep, box = clock_from()
    seen = []
    monkeypatch.setenv("FA_COST_LEDGER_DIR", str(led))

    def sleep_and_spend(s):  # a snapshot sid's cumulative ROSE -> quiet clock resets
        sleep(s)
        cum = fl.read_ledger(led, "2026-12-07")["sess-live"][0]
        write_ledger(led, {"sess-live": [ledger_line("sess-live", cum + 1.0, day="2026-12-07")]})

    monkeypatch.setenv("FA_HOLD_QUIET_S", "100000")  # quiet can never fire: the cap decides
    th.run_hold(root, "L", "tk-1", now=now, sleep=sleep_and_spend,
                release=lambda *a, **k: seen.append(a))
    assert [a[3] for a in seen] == ["cap"], seen
    assert box[0] == T0 + timedelta(seconds=600)   # exactly at the cap, not one poll later


def test_second_wall_during_hold_releases_newest_package(tmp_path, monkeypatch):
    """A newer wall of the same source during the hold: ITS package is released (cap unchanged)."""
    root = tmp_path / "takeovers"
    wall(root, "L", "sessA", "tk-1", ts=iso(T0))
    held(root, "L", "tk-1", cap_at=T0 + timedelta(seconds=600), snapshot={"sess-live": 9.0})
    now, sleep, box = clock_from()
    seen = []
    polls = [0]

    def sleep_then_wall(s):
        sleep(s)
        polls[0] += 1
        if polls[0] == 3:  # the source walls again while the hold is running
            wall(root, "L", "sessA", "tk-2", ts=iso(box[0]))

    monkeypatch.setenv("FA_COST_LEDGER_DIR", str(tmp_path / "empty-ledger"))
    th.run_hold(root, "L", "tk-1", now=now, sleep=sleep_then_wall,
                release=lambda *a, **k: seen.append(a))
    assert len(seen) == 1
    assert seen[0][3] == "quiet" and seen[0][4] == "tk-2", seen   # newest package is the one launched


def test_second_hold_keeps_first_cap(tmp_path, monkeypatch):
    """M2 row 3d / Finding 5: a second wall during the hold appends a SECOND held (double-hold is
    accepted by design) with its own later cap — but the FIRST watcher still releases at the
    FIRST cap (T0+600), targeting the newest package. A watcher that re-reads the newest held
    event's cap_at each poll would release at T0+690 instead and fail here."""
    root = tmp_path / "takeovers"
    led = write_ledger(tmp_path / "led",
                   {"sess-live": [ledger_line("sess-live", 9.0, day="2026-12-07")]})  # injected clock's day
    wall(root, "L", "sessA", "tk-1", ts=iso(T0))
    held(root, "L", "tk-1", cap_at=T0 + timedelta(seconds=600), snapshot={"sess-live": 9.0})
    now, sleep, box = clock_from()
    seen = []
    polls = [0]

    def sleep_wall_spend(s):  # ledger keeps rising (quiet can never fire); a 2nd wall at poll 3
        polls[0] += 1
        sleep(s)
        cum = fl.read_ledger(led, "2026-12-07")["sess-live"][0]
        write_ledger(led, {"sess-live": [ledger_line("sess-live", cum + 1.0, day="2026-12-07")]})
        if polls[0] == 3:
            wall(root, "L", "sessA", "tk-2", ts=iso(box[0]))
            held(root, "L", "tk-2", cap_at=box[0] + timedelta(seconds=600),
                 snapshot={"sess-live": 9.0})   # as cmd_auto would append it

    monkeypatch.setenv("FA_COST_LEDGER_DIR", str(led))
    monkeypatch.setenv("FA_HOLD_QUIET_S", "100000")   # quiet can never fire: the cap decides
    th.run_hold(root, "L", "tk-1", now=now, sleep=sleep_wall_spend,
                release=lambda *a, **k: seen.append(a))
    assert [a[3] for a in seen] == ["cap"], seen
    assert seen[0][4] == "tk-2", seen                 # newest package is the one launched
    assert box[0] == T0 + timedelta(seconds=600)      # the FIRST cap, not the second hold's
    kinds = [e["kind"] for e in fl.read(root, "L")]
    assert kinds == ["wall", "held", "wall", "held"], kinds   # double-hold is the pinned design


def test_recovery_cancels_hold(tmp_path, monkeypatch):
    """Task 4's cancelled{tk} is only READ here: the watcher exits, never releases."""
    root = tmp_path / "takeovers"
    wall(root, "L", "sessA", "tk-1", ts=iso(T0))
    held(root, "L", "tk-1", cap_at=T0 + timedelta(seconds=600), snapshot={"sess-live": 9.0})
    fl.append(root, "L", {"kind": "cancelled", "tk": "tk-1", "why": "true_recovery"})
    now, sleep, box = clock_from()
    seen = []
    monkeypatch.setenv("FA_COST_LEDGER_DIR", str(tmp_path / "empty-ledger"))
    th.run_hold(root, "L", "tk-1", now=now, sleep=sleep,
                release=lambda *a, **k: seen.append(a))
    assert seen == [], "a cancelled hold must never release"
    assert [e["kind"] for e in fl.read(root, "L")] == ["wall", "held", "cancelled"]


# --- the backstop (SessionStart + every capture) ----------------------------


def test_overdue_hold_released_by_backstop(tmp_path, monkeypatch):
    root = tmp_path / "takeovers"
    wall(root, "L", "sessA", "tk-1", ts=iso(T0))
    held(root, "L", "tk-1", cap_at=T0 + timedelta(seconds=600), snapshot={"sess-live": 9.0})
    wall(root, "M", "sessB", "tk-9", ts=iso(T0))     # a second lineage, held but NOT past its cap
    held(root, "M", "tk-9", cap_at=T0 + timedelta(seconds=6000), snapshot={"x": 1.0})
    now = T0 + timedelta(seconds=601)
    assert fl.overdue(fl.read(root, "L"), now) == [("hold", "tk-1")]
    assert fl.overdue(fl.read(root, "M"), now) == []
    assert fl.overdue(fl.read(root, "L"), T0) == []
    ran = []
    bwc._release_overdue(root, run=lambda argv, **k: ran.append(argv), now=now)
    assert [e["kind"] for e in fl.read(root, "L")] == ["wall", "held", "released"]
    rel = fl.read(root, "L")[2]
    assert rel["why"] == "backstop" and rel["tk"] == "tk-1"
    assert [e["kind"] for e in fl.read(root, "M")] == ["wall", "held"]   # other lineage untouched
    assert ran and ran[0][-2:] == ["tk-1", "--released"], ran
    # M2 row 4b: exactly once — a second backstop pass over a closed hold releases nothing more
    bwc._release_overdue(root, run=lambda argv, **k: ran.append(argv), now=now)
    assert [e["kind"] for e in fl.read(root, "L")] == ["wall", "held", "released"]
    assert len(ran) == 1, ran


# --- the pinned formats ------------------------------------------------------


def test_ledger_line_format_pinned(tmp_path):
    """A REAL cost-ledger line: 2026-12-07 5.0794504 0 k=bbbb -> (5.0794504, "bbbb")."""
    led = write_ledger(tmp_path / "led", {
        "sessA": ["2026-12-07 5.0794504 0 k=HzPw\n",
                  "2026-12-06 1.5 0 k=HzPw\n",     # another UTC day: skipped
                  "garbage line\n"],
        "sessB": ["2026-12-07 2.0 0 k=HzPw\n",     # the last line of the day wins
                  "2026-12-07 2.75 0 k=YxHg\n"],
    })
    got = fl.read_ledger(led, "2026-12-07")
    assert got == {"sessA": (5.0794504, "HzPw"), "sessB": (2.75, "YxHg")}
    assert fl.read_ledger(led, "1999-01-01") == {}      # no line dated today
    assert fl.read_ledger(tmp_path / "no-such-dir", "2026-12-07") == {}
    assert fl.same_key_others(got, "YxHg", "sessA") == {"sessB": 2.75}
    assert fl.same_key_others(got, "", "sessA") == {}   # an unknown hint never holds
    assert fl.same_key_others(got, "YxHg", "sessA") != {"sessB": 2.75, "sessA": 5.0794504}


# --- the CLI contract --------------------------------------------------------


@pytest.mark.parametrize("var", ["FA_HOLD_POLL_S", "FA_HOLD_QUIET_S", "FA_HOLD_CAP_S"])
def test_invalid_tunable_aborts_loudly(tmp_path, monkeypatch, var):
    """M2 row 6: EVERY tunable aborts loudly naming itself, in-process and in the subprocess."""
    monkeypatch.setenv(var, "0")
    with pytest.raises(ValueError, match=var):
        th.tunables()
    exe = [sys.executable, str(REPO / "bin" / "takeover-hold.py")]
    env = {"PATH": "/usr/bin:/bin", "HOME": str(tmp_path),
           "FA_TAKEOVER_DIR": str(tmp_path / "takeovers"), var: "abc"}
    r = subprocess.run(exe + ["--hold", "L", "tk-1"], capture_output=True, text=True, env=env)
    assert r.returncode == 2
    assert var in r.stderr and "usage" in r.stderr.lower()
    assert not (tmp_path / "takeovers" / "lineage").exists()   # nothing written before the abort


def test_help_and_unknown_flag(tmp_path):
    exe = [sys.executable, str(REPO / "bin" / "takeover-hold.py")]
    env = {"PATH": "/usr/bin:/bin", "HOME": str(tmp_path),
           "FA_TAKEOVER_DIR": str(tmp_path / "takeovers")}
    r = subprocess.run(exe + ["--help"], capture_output=True, text=True, env=env)
    assert r.returncode == 0 and "--hold" in r.stdout
    r = subprocess.run(exe + ["--bogus"], capture_output=True, text=True, env=env)
    assert r.returncode == 2 and "usage" in r.stderr.lower()


# --- the notice the hook emits when the hold wins ------------------------------


def test_hook_notice_when_held(tmp_path, monkeypatch):
    """rc 7 -> the hook's user-visible line says HELD with the cap time, not "package ready"."""
    import io
    env = dict(base_env_like(tmp_path),
               FA_AUTO_TAKEOVER="1",
               FA_HOLD_SPAWN="0",        # no watcher: the hold is asserted, not run
               FA_HOLD_CAP_S="3600",     # not overdue: the backstop must not release it
               FA_COST_LEDGER_DIR=str(write_ledger(
                   tmp_path / "led", {"sess-live": [ledger_line("sess-live", 9.0, hint="test")]})))
    for k, v in env.items():
        monkeypatch.setenv(k, v)
    monkeypatch.setattr("sys.stdin", io.StringIO(json.dumps(
        {"hook_event_name": "StopFailure", "session_id": "sess-bw",
         "transcript_path": str(FIX / "budget_wall.jsonl"),
         "last_assistant_message": BUDGET_TEXT, "cwd": "/tmp", "prompt_id": "p1"})))
    out = io.StringIO()
    monkeypatch.setattr("sys.stdout", out)
    assert bwc.main([]) == 0
    msg = json.loads(out.getvalue())["systemMessage"]
    assert "takeover held" in msg and "It starts by" in msg, msg
    assert "package ready" not in msg and "Nothing was launched" not in msg
    evs = fl.read(tmp_path / "takeovers", "sess-bw")
    assert [e["kind"] for e in evs] == ["wall", "held"]      # the hook journalled the hold
    assert evs[1]["snapshot"] == {"sess-live": 9.0}


def test_capture_releases_an_overdue_hold(tmp_path, monkeypatch):
    """Every capture runs the backstop: a hold past its cap is released, not left parked."""
    root = tmp_path / "takeovers"
    fl.append(root, "sess-bw", {"kind": "wall", "sid": "sess-bw", "tk": "tk-1",
                                "key_hint": "test", "ts": iso(T0)})
    held(root, "sess-bw", "tk-1", cap_at=T0, snapshot={"sess-live": 9.0})   # already overdue
    import io
    for k, v in dict(base_env_like(tmp_path), FA_AUTO_TAKEOVER="1", FA_HOLD_SPAWN="0",
                     FA_COST_LEDGER_DIR=str(write_ledger(tmp_path / "led", {}))).items():
        monkeypatch.setenv(k, v)
    monkeypatch.setattr("sys.stdin", io.StringIO(json.dumps(
        {"hook_event_name": "StopFailure", "session_id": "sess-bw",
         "transcript_path": str(FIX / "budget_wall.jsonl"),
         "last_assistant_message": BUDGET_TEXT, "cwd": "/tmp", "prompt_id": "p2"})))
    out = io.StringIO()
    monkeypatch.setattr("sys.stdout", out)
    assert bwc.main([]) == 0
    rel = [e for e in fl.read(root, "sess-bw") if e.get("kind") == "released"]
    assert len(rel) == 1, fl.read(root, "sess-bw")
    assert rel[0]["why"] == "backstop" and rel[0]["tk"] == "tk-1"
    # the capture's own launch still reported it (the backstop ran after, and lost the claim)
    assert "successor launched" in json.loads(out.getvalue())["systemMessage"]


def test_sessionstart_pending_releases_an_overdue_hold(tmp_path, monkeypatch, capsys):
    """The --pending (SessionStart) leg releases an overdue hold with nothing else to do."""
    root = tmp_path / "takeovers"
    fl.append(root, "sess-x", {"kind": "wall", "sid": "sess-x", "tk": "tk-1",
                               "key_hint": "test", "ts": iso(T0)})
    held(root, "sess-x", "tk-1", cap_at=T0, snapshot={"sess-live": 9.0})   # already overdue
    for k, v in dict(base_env_like(tmp_path)).items():
        monkeypatch.setenv(k, v)
    assert bwc.main(["--pending"]) == 0
    rel = [e for e in fl.read(root, "sess-x") if e.get("kind") == "released"]
    assert len(rel) == 1, fl.read(root, "sess-x")
    assert rel[0]["why"] == "backstop" and rel[0]["tk"] == "tk-1"


def test_pending_backstop_imports_in_subprocess(tmp_path):
    """0.77.0 Task 7 (F4): the REAL `budget-wall-capture.py --pending` entry point, in its
    own process (no sys.modules injection, Do-not 2): the backstop must import the hyphenated
    takeover-hold.py and release an overdue hold. RED on 0.76.0 (ModuleNotFoundError)."""
    root = tmp_path / "takeovers"
    now = datetime.now(timezone.utc)
    wall(root, "L", "sessA", "tk-1", ts=iso(now - timedelta(seconds=1200)))
    held(root, "L", "tk-1", cap_at=now - timedelta(seconds=60), snapshot={"sess-live": 9.0},
         ts=now - timedelta(seconds=1200))
    env = {**base_env_like(tmp_path), "FA_HOLD_SPAWN": "0", "FA_AUTO_TAKEOVER": "1",
           "PATH": "/usr/bin:/bin"}
    r = subprocess.run([sys.executable, str(REPO / "bin" / "budget-wall-capture.py"), "--pending"],
                       env=env, capture_output=True, text=True, timeout=60)
    assert r.returncode == 0, r.stderr
    log = (root / "hook.log").read_text() if (root / "hook.log").exists() else ""
    assert "ModuleNotFoundError" not in log, log
    kinds = [(e["kind"], e.get("why")) for e in fl.read(root, "L")]
    assert ("released", "backstop") in kinds, (kinds, log)
