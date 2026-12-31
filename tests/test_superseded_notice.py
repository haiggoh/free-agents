"""hooks/superseded-notice.py — a budget-walled session revived after its takeover successor
launched is told, once per successor, that it was superseded (0.74.5).

Measured 2026-12-06: session 87ea7ac0 walled 08:07:49Z, successor 5da120e3 launched 08:08:00Z, a
background-task notification revived the source at 08:15:21Z and it drove the same branch for
47 min. UserPromptSubmit fires on notification turns too, so that is where the check lives.
Every test runs the hook as a subprocess against a TEMP takeover root and a TEMP HOME.
"""
import json
import os
import stat
import subprocess
import sys

import pytest
from datetime import datetime, timedelta, timezone
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
HOOK = REPO / "hooks" / "superseded-notice.py"
SID = "87ea7ac0-832e-4312-b8db-02a06b2509e4"
SUCC = "5da120e3-47ee-4b65-b3cd-56a8b3f34912"
TK = "tk-20261206080759-6330391b-fa-0721-free-session-takeovers-after-b"


def _iso(dt):
    return dt.isoformat().replace("+00:00", "Z")


def env_for(tmp_path, **extra):
    env = {k: v for k, v in os.environ.items()
           if k not in ("FA_TAKEOVER_DIR", "XDG_STATE_HOME",
                        "ANTHROPIC_AUTH_TOKEN", "ANTHROPIC_API_KEY")}  # never leak the real key
    env.update(HOME=str(tmp_path / "home"), FA_TAKEOVER_DIR=str(tmp_path / "takeovers"),
               FA_HOLD_SPAWN="0",  # M3 F5: the hook may deliver() — never spawn a real watcher
               FA_KEY_IDENTITY="0")  # never probe this machine's real key (Desktop/keyswitch)
    env.update(extra)
    return env


def run(tmp_path, stdin, *args, **env_extra):
    (tmp_path / "home").mkdir(exist_ok=True)
    hook = Path(os.environ.get("SN_HOOK") or HOOK)  # SN_HOOK: RED-on-db471d5 receipt seam
    return subprocess.run([sys.executable, str(hook), *args], input=stdin, capture_output=True,
                          text=True, env=env_for(tmp_path, **env_extra), timeout=30)


def payload(sid=SID):
    return json.dumps({"session_id": sid, "hook_event_name": "UserPromptSubmit", "prompt": "x"})


def plant(tmp_path, *, tk=TK, launch: "str | None" = "default", window="window",
          succ: "str | None" = SUCC):
    """A claim .launched/<SID> -> tk, and the package's launch.json (or none / malformed)."""
    root = tmp_path / "takeovers"
    (root / ".launched").mkdir(parents=True, exist_ok=True)
    (root / ".launched" / SID).write_text(tk + "\n")
    pkg = root / tk
    pkg.mkdir(exist_ok=True)
    if launch == "default":
        lj = {"launched_at": _iso(datetime.now(timezone.utc) - timedelta(minutes=7)),
              "window": window, "successor_session_id": succ}
        (pkg / "launch.json").write_text(json.dumps(lj))
    elif launch == "bad":
        (pkg / "launch.json").write_text("{not json")
    return root


def notice(r):
    assert r.returncode == 0, r.stderr
    out = json.loads(r.stdout)
    text = out["hookSpecificOutput"]["additionalContext"]
    assert out["hookSpecificOutput"]["hookEventName"] == "UserPromptSubmit"
    assert out["systemMessage"] == text
    return text


def silent(r):
    assert r.returncode == 0, r.stderr
    assert r.stdout.strip() == "", r.stdout


def test_notice_when_successor_launched(tmp_path):
    plant(tmp_path)
    text = notice(run(tmp_path, payload()))
    assert TK in text and SUCC[:8] in text and SID[:8] in text
    assert "superseded" in text.lower()
    assert "handoff.md" in text


def test_second_prompt_is_silent(tmp_path):
    root = plant(tmp_path)
    notice(run(tmp_path, payload()))
    silent(run(tmp_path, payload()))
    marker = root / ".superseded-noticed" / SID
    assert marker.read_text().strip() == TK
    assert stat.S_IMODE(marker.stat().st_mode) == 0o600
    assert stat.S_IMODE(marker.parent.stat().st_mode) == 0o700


def test_new_episode_notices_again(tmp_path):
    plant(tmp_path)
    notice(run(tmp_path, payload()))
    tk2 = TK.replace("080759", "090235")
    plant(tmp_path, tk=tk2)
    assert tk2 in notice(run(tmp_path, payload()))


def test_aborted_launch_is_silent(tmp_path):
    plant(tmp_path, window="none")
    silent(run(tmp_path, payload()))


def test_missing_launch_json_is_silent(tmp_path):
    plant(tmp_path, launch=None)
    silent(run(tmp_path, payload()))


def test_malformed_launch_json_is_silent(tmp_path):
    plant(tmp_path, launch="bad")
    silent(run(tmp_path, payload()))


def test_other_session_is_silent(tmp_path):
    plant(tmp_path)
    silent(run(tmp_path, payload(sid="ffffffff-0000-0000-0000-000000000000")))


def test_no_session_id_is_silent(tmp_path):
    plant(tmp_path)
    silent(run(tmp_path, json.dumps({"prompt": "x"})))


def test_non_json_stdin_is_silent(tmp_path):
    plant(tmp_path)
    silent(run(tmp_path, "not json at all"))


def test_invalid_root_is_silent_and_writes_nothing(tmp_path):
    plant(tmp_path)
    (tmp_path / "home").mkdir()
    before = sorted(p.relative_to(tmp_path) for p in tmp_path.rglob("*"))
    silent(run(tmp_path, payload(), FA_TAKEOVER_DIR="relative/takeovers"))
    assert sorted(p.relative_to(tmp_path) for p in tmp_path.rglob("*")) == before


def _session_file(tmp_path, pid, name="📡 Mistral Large 4 (Le Chonk) · 54"):
    d = tmp_path / "home" / ".claude" / "sessions"
    d.mkdir(parents=True, exist_ok=True)
    (d / f"{pid}.json").write_text(json.dumps({"pid": pid, "sessionId": SUCC, "name": name}))


def test_alive_successor_named(tmp_path):
    plant(tmp_path)
    _session_file(tmp_path, os.getpid())
    text = notice(run(tmp_path, payload()))
    assert f"successor {SUCC[:8]} alive: 📡 Mistral Large 4 (Le Chonk) · 54" in text


def test_dead_successor_reads_ended(tmp_path):
    plant(tmp_path)
    _session_file(tmp_path, 999999)
    text = notice(run(tmp_path, payload()))
    assert f"successor {SUCC[:8]} ended" in text and f"successor {SUCC[:8]} alive" not in text


def test_pid_zero_is_not_alive(tmp_path):
    """kill(0, 0) probes the caller's process GROUP and succeeds — never read that as alive."""
    plant(tmp_path)
    _session_file(tmp_path, 0)
    text = notice(run(tmp_path, payload()))
    assert f"successor {SUCC[:8]} ended" in text and f"successor {SUCC[:8]} alive" not in text


def test_unknown_successor_id_still_notices(tmp_path):
    plant(tmp_path, succ=None)
    text = notice(run(tmp_path, payload()))
    assert TK in text and "unknown" in text


def test_help_runs_nothing(tmp_path):
    root = plant(tmp_path)
    r = run(tmp_path, payload(), "--help")
    assert r.returncode == 0 and "superseded-notice" in r.stdout and "FA_TAKEOVER_DIR" in r.stdout
    assert not (root / ".superseded-noticed").exists()
    bad = run(tmp_path, payload(), "--bogus")
    assert bad.returncode == 2 and "usage" in bad.stderr.lower()
    assert not (root / ".superseded-noticed").exists()


def test_registered_in_hooks_json():
    hooks = json.loads((REPO / "hooks" / "hooks.json").read_text())["hooks"]["UserPromptSubmit"]
    cmds = [(h["command"], h.get("timeout")) for m in hooks for h in m["hooks"]]
    hit = [(c, t) for c, t in cmds if "hooks/superseded-notice.py" in c]
    assert len(hit) == 1, cmds
    # 5 s was raised to 20 s for load headroom (8 s measured at load 38); the floor is pinned
    # in tests/test_hook_timeouts.py. Keep a ceiling: this hook runs before every prompt.
    assert hit[0][1] is not None and hit[0][1] <= 30


def test_not_registered_in_portable():
    """Host-only takeover feature (imports bin/fa_capture.py; portable has no bin/): the file
    ships per the pinned hooks/*.py set, but portable's hooks.json must not register it."""
    ph = (REPO / "portable" / "hooks" / "hooks.json").read_text()
    assert (REPO / "portable" / "hooks" / "superseded-notice.py").is_file()
    assert "superseded-notice" not in ph


def test_notice_survives_an_ascii_stdout(tmp_path):
    """QC 0.74.5 F1: a print that fails AFTER the marker is written would burn the once-only
    notice forever. Output must be ASCII-safe and printed before the marker is written."""
    root = plant(tmp_path)
    text = notice(run(tmp_path, payload(), PYTHONIOENCODING="ascii"))
    assert TK in text
    assert (root / ".superseded-noticed" / SID).read_text().strip() == TK


def test_any_live_session_file_wins(tmp_path):
    """QC 0.74.5 F4: a RESUMED successor leaves its old pid file behind; one live file for the
    successor's sessionId means alive, whatever order the directory lists them in."""
    plant(tmp_path)
    for dead in range(999990, 1000000):
        _session_file(tmp_path, dead)
    _session_file(tmp_path, os.getpid())
    text = notice(run(tmp_path, payload()))
    assert f"successor {SUCC[:8]} alive:" in text


# --- 0.74.6: the mirror direction — tell the SUCCESSOR to stand down when its source revives ---

SRC = "11111111-2222-3333-4444-555555555555"
WALL_TEXT = "API Error: 422 Budget has been exceeded! Key=Test-Key Current cost: 40.1, Max budget: 40.0"
T0 = "2026-12-07T08:00:00Z"
T1 = "2026-12-07T08:15:00Z"
T2 = "2026-12-07T09:00:00Z"
T3 = "2026-12-07T09:05:00Z"


def _wall(ts):
    return {"type": "assistant", "sessionId": SRC, "timestamp": ts, "isApiErrorMessage": True,
            "apiErrorStatus": 422,
            "message": {"role": "assistant", "content": [{"type": "text", "text": WALL_TEXT}]}}


def _reply(ts, model="m-x"):
    return {"type": "assistant", "sessionId": SRC, "timestamp": ts,
            "message": {"role": "assistant", "model": model,
                        "content": [{"type": "text", "text": "ok"}]}}


def plant_successor(tmp_path, *, tk=TK, succ=SUCC, window="window", superseded=None, lines=None):
    """A package whose launch.json names `succ` as the launched successor, with a manifest pointing
    at a source transcript holding `lines`. Returns (root, transcript_path)."""
    root = tmp_path / "takeovers"
    pkg = root / tk
    pkg.mkdir(parents=True, exist_ok=True)
    tr = tmp_path / "src.jsonl"
    tr.write_text("".join(json.dumps(rec) + "\n" for rec in (lines or [])))
    lj = {"launched_at": _iso(datetime.now(timezone.utc) - timedelta(minutes=7)),
          "window": window, "successor_session_id": succ}
    (pkg / "launch.json").write_text(json.dumps(lj))
    (pkg / "manifest.json").write_text(json.dumps(
        {"source": {"session_id": SRC, "transcript_path": str(tr)}}))
    if superseded:
        (pkg / "SUPERSEDED").write_text(superseded + "\n")
    return root, tr


def _source_session_file(tmp_path, pid, name="bra0002h-3a"):
    d = tmp_path / "home" / ".claude" / "sessions"
    d.mkdir(parents=True, exist_ok=True)
    (d / f"{pid}.json").write_text(json.dumps({"pid": pid, "sessionId": SRC, "name": name}))


def test_standdown_when_source_recovered_and_alive(tmp_path):
    root, _ = plant_successor(tmp_path, lines=[_wall(T0), _reply(T1)])
    _source_session_file(tmp_path, os.getpid())
    text = notice(run(tmp_path, payload(sid=SUCC)))
    assert TK in text and SRC[:8] in text and "stand down" in text.lower()
    assert "handoff.md" in text
    assert (root / ".stand-down-noticed" / SUCC).read_text().strip() == "1"


def test_standdown_second_prompt_is_silent(tmp_path):
    root, _ = plant_successor(tmp_path, lines=[_wall(T0), _reply(T1)])
    _source_session_file(tmp_path, os.getpid())
    notice(run(tmp_path, payload(sid=SUCC)))
    silent(run(tmp_path, payload(sid=SUCC)))
    assert (root / ".stand-down-noticed" / SUCC).exists()


def test_standdown_silent_when_source_still_walled(tmp_path):
    plant_successor(tmp_path, lines=[_wall(T0)])  # wall, no reply after it
    _source_session_file(tmp_path, os.getpid())
    silent(run(tmp_path, payload(sid=SUCC)))


def test_standdown_silent_when_source_not_alive(tmp_path):
    plant_successor(tmp_path, lines=[_wall(T0), _reply(T1)])
    _source_session_file(tmp_path, 999999)  # dead pid
    silent(run(tmp_path, payload(sid=SUCC)))


def test_standdown_silent_when_not_my_package(tmp_path):
    plant_successor(tmp_path, succ="99999999-0000-0000-0000-000000000000",
                    lines=[_wall(T0), _reply(T1)])
    _source_session_file(tmp_path, os.getpid())
    silent(run(tmp_path, payload(sid=SUCC)))


def test_standdown_silent_when_window_none(tmp_path):
    plant_successor(tmp_path, window="none", lines=[_wall(T0), _reply(T1)])
    _source_session_file(tmp_path, os.getpid())
    silent(run(tmp_path, payload(sid=SUCC)))


def test_standdown_silent_when_package_superseded(tmp_path):
    plant_successor(tmp_path, superseded="tk-newer", lines=[_wall(T0), _reply(T1)])
    _source_session_file(tmp_path, os.getpid())
    silent(run(tmp_path, payload(sid=SUCC)))


def test_standdown_silent_without_budget_wall(tmp_path):
    plant_successor(tmp_path, lines=[_reply(T1)])  # a reply but no wall at all
    _source_session_file(tmp_path, os.getpid())
    silent(run(tmp_path, payload(sid=SUCC)))


def test_standdown_silent_when_reply_only_before_wall(tmp_path):
    plant_successor(tmp_path, lines=[_reply(T1), _wall(T2)])
    _source_session_file(tmp_path, os.getpid())
    silent(run(tmp_path, payload(sid=SUCC)))


def test_standdown_synthetic_reply_does_not_count(tmp_path):
    plant_successor(tmp_path, lines=[_wall(T0), _reply(T1, model="<synthetic>")])
    _source_session_file(tmp_path, os.getpid())
    silent(run(tmp_path, payload(sid=SUCC)))


def test_standdown_new_wall_episode_notices_again(tmp_path):
    root, tr = plant_successor(tmp_path, lines=[_wall(T0), _reply(T1)])
    _source_session_file(tmp_path, os.getpid())
    notice(run(tmp_path, payload(sid=SUCC)))
    with open(tr, "a", encoding="utf-8") as fh:  # the source walled AGAIN, then recovered again
        fh.write(json.dumps(_wall(T2)) + "\n" + json.dumps(_reply(T3)) + "\n")
    text = notice(run(tmp_path, payload(sid=SUCC)))
    assert TK in text
    assert (root / ".stand-down-noticed" / SUCC).read_text().strip() == "3"


def test_standdown_survives_an_ascii_stdout(tmp_path):
    root, _ = plant_successor(tmp_path, lines=[_wall(T0), _reply(T1)])
    _source_session_file(tmp_path, os.getpid())
    text = notice(run(tmp_path, payload(sid=SUCC), PYTHONIOENCODING="ascii"))
    assert TK in text
    assert (root / ".stand-down-noticed" / SUCC).exists()


def test_standdown_ignores_other_sessions_packages(tmp_path):
    """A package for a DIFFERENT successor must not leak into this session's notice."""
    plant_successor(tmp_path, succ="aaaaaaaa-bbbb-cccc-dddd-eeeeeeeeeeee",
                    lines=[_wall(T0), _reply(T1)])
    _source_session_file(tmp_path, os.getpid())
    silent(run(tmp_path, payload(sid=SUCC)))


# --- 0.75.0 Task 4: revival classification from the lineage journal --------------------

sys.path.insert(0, str(REPO / "bin"))
import fa_lineage as fl  # noqa: E402

DT0 = datetime(2026, 12, 7, 8, 0, tzinfo=timezone.utc)
# M2-F2 lesson applied: never date-lock. Short-revival walls are 5 min before REAL now (reset can
# never have passed); the reset test's wall is 26 h back (reset has always passed by now).
DT_SHORT = datetime.now(timezone.utc) - timedelta(minutes=5)
DT_RESET = datetime.now(timezone.utc) - timedelta(hours=26)
FAKE_TOKEN = "sk-test-xxxxAAAA"          # key hint AAAA
OTHER_TOKEN = "sk-test-yyyyBBBB"         # key hint BBBB (a NEW key)
S2 = "6da240e4-47ee-4b65-b3cd-56a8b3f34913"


def run_as(tmp_path, sid, token: "str | None" = FAKE_TOKEN, *args, **env_extra):
    """Run the hook as `sid` with a FAKE key token (hint from its last 4 chars); token=None
    simulates an unreadable key (apiKeyHelper)."""
    extra = dict(env_extra)
    if token is not None:
        extra["ANTHROPIC_AUTH_TOKEN"] = token
    return run(tmp_path, payload(sid=sid), *args, **extra)


def jwall(root, lineage, sid, *, hint="AAAA", ts=None, uuid="w-uuid-1", tk="tk-1"):
    ts = ts or DT_SHORT
    return fl.append(root, lineage, {"kind": "wall", "sid": sid, "key_hint": hint, "tk": tk,
                                     "line": 1, "uuid": uuid, "ts": _iso(ts)})


def jlaunch(root, lineage, tk, succ, ts=None):
    return fl.append(root, lineage, {"kind": "launch", "tk": tk, "successor": succ,
                                     "route": "r", "ts": ts or _iso(DT0)})


def jheld(root, lineage, tk):
    return fl.append(root, lineage, {"kind": "held", "tk": tk, "hint": "AAAA",
                                     "cap_at": _iso(DT0 + timedelta(hours=1)),
                                     "snapshot": {"sess-live": 9.0}, "ts": _iso(DT0)})


def test_short_revival_does_not_stand_down_successor(tmp_path):
    """Same key, no reset since the wall -> short revival: the successor is NOT told to stand
    down (slice-1's any-revival trigger is gone); the source gets the superseded text plus the
    takeback command and the nearly-used-up line (a held package has no release yet)."""
    root = tmp_path / "takeovers"
    plant_successor(tmp_path, lines=[_wall(T0), _reply(T1)])   # legacy package for SUCC
    jwall(root, SRC, SRC, hint="AAAA")
    jlaunch(root, SRC, "tk-1", SUCC)
    jheld(root, SRC, "tk-1")
    _source_session_file(tmp_path, os.getpid())
    _session_file(tmp_path, os.getpid())
    text = notice(run_as(tmp_path, SRC))                        # same key, pre-reset
    assert "superseded" in text.lower() and "takeback" in text
    assert "nearly used up" in text
    evs = fl.read(root, SRC)
    # 0.93.0: the arming delivery appends its delta AFTER revived — find it, don't assume order
    revs = [e for e in evs if e["kind"] == "revived"]
    assert len(revs) == 1 and revs[0]["class"] == "short"
    assert not any(e["kind"] == "recovered" for e in evs)
    assert fl.driver(evs) == SUCC                               # driver unchanged
    # 0.93.0 Ruling: that turn now legitimately DRAINS the arming note — the assertion that
    # matters is unchanged: it is the arming note, NOT a stand-down.
    armed = notice(run_as(tmp_path, SUCC, token=OTHER_TOKEN))
    assert "KEEP DRIVING" in armed
    assert "stop driving the branch" not in armed


def test_true_recovery_new_key_stands_down_successor(tmp_path):
    """New key -> true recovery: recovered + cancelled{held}, driver moves back to the source,
    the source says it is the driver again, and the live successor gets the (request-worded)
    stand-down text on its next turn."""
    root = tmp_path / "takeovers"
    jwall(root, SRC, SRC, hint="AAAA")
    jlaunch(root, SRC, "tk-1", SUCC)
    jheld(root, SRC, "tk-1")
    _session_file(tmp_path, os.getpid())                        # successor alive
    text = notice(run_as(tmp_path, SRC, token=OTHER_TOKEN))     # hint BBBB != AAAA
    assert "working again" in text and "new key" in text and "asked to stand down" in text
    evs = fl.read(root, SRC)
    kinds = [e["kind"] for e in evs]
    assert "revived" not in kinds
    rec = next(e for e in evs if e["kind"] == "recovered")
    assert rec["sid"] == SRC and rec["why"] == "new_key"
    assert any(e["kind"] == "cancelled" and e["tk"] == "tk-1" and e["why"] == "recovered"
               for e in evs)
    assert fl.driver(evs) == SRC
    # the successor's first turn DRAINS the stand-down inbox file (Task 7), then the journal
    # text fires once per driver move on a later turn
    sd = notice(run_as(tmp_path, SUCC))
    assert "stop driving the branch" in sd and SRC[:8] in sd
    assert "STAND DOWN" not in sd
    sd2 = notice(run_as(tmp_path, SUCC))
    assert "stop driving the branch" in sd2
    marker = (root / ".stand-down-noticed" / SUCC).read_text().strip()
    assert marker == rec["ts"]
    silent(run_as(tmp_path, SUCC))


def test_reset_passed_same_key_is_true_recovery(tmp_path):
    """Same key BUT the UTC reset (+10 min propagation) passed since the wall -> true recovery,
    why="reset". The wall is from the previous UTC day so the real clock satisfies the rule."""
    root = tmp_path / "takeovers"
    jwall(root, SRC, SRC, hint="AAAA", ts=DT_RESET)
    jlaunch(root, SRC, "tk-1", SUCC)
    _session_file(tmp_path, os.getpid())
    text = notice(run_as(tmp_path, SRC))                        # SAME key token
    assert "working again" in text and "budget reset" in text
    rec = next(e for e in fl.read(root, SRC) if e["kind"] == "recovered")
    assert rec["why"] == "reset"
    assert fl.driver(fl.read(root, SRC)) == SRC


def test_unknown_key_is_short_and_says_so(tmp_path):
    """Env key unreadable (apiKeyHelper) -> conservative short revival, driver unchanged, and
    the notice says the key could not be read."""
    root = tmp_path / "takeovers"
    jwall(root, SRC, SRC, hint="AAAA")
    jlaunch(root, SRC, "tk-1", SUCC)
    _session_file(tmp_path, os.getpid())
    text = notice(run_as(tmp_path, SRC, token=None))            # no readable key
    assert "could not be read" in text
    evs = fl.read(root, SRC)
    revs = [e for e in evs if e["kind"] == "revived"]   # 0.93.0: the arming delta may follow
    assert len(revs) == 1 and revs[0]["class"] == "short"
    assert fl.driver(evs) == SUCC


def test_resumed_successor_after_newer_launch_gets_superseded(tmp_path):
    """§4.1a.2: a successor the user closed and later resumes, after S2 took over, is told it is
    superseded — the newer launch moved the driver and is newer than its last notice."""
    root = tmp_path / "takeovers"
    jwall(root, SRC, SRC, hint="AAAA")
    jlaunch(root, SRC, "tk-1", SUCC)
    jlaunch(root, SRC, "tk-2", S2)
    text = notice(run_as(tmp_path, SUCC))
    assert "superseded" in text.lower() and S2[:8] in text
    assert fl.driver(fl.read(root, SRC)) == S2
    silent(run_as(tmp_path, SUCC))                              # once per driver move


def test_takeback_moves_driver_and_stands_down(tmp_path):
    """`fa-takeover takeback <sid8>` — the manual take-back: appends recovered{why:"manual"},
    moves the driver, prints one line; the live successor's next turn gets the stand-down."""
    root = tmp_path / "takeovers"
    jwall(root, SRC, SRC, hint="AAAA")
    jlaunch(root, SRC, "tk-1", SUCC)
    _session_file(tmp_path, os.getpid())
    exe = [sys.executable, str(REPO / "bin" / "fa-takeover")]
    r = subprocess.run(exe + ["takeback", SRC[:8]], capture_output=True, text=True,
                       env=env_for(tmp_path), timeout=30)
    assert r.returncode == 0, r.stderr
    lines = [ln for ln in r.stdout.strip().splitlines() if ln.strip()]
    assert len(lines) == 1, r.stdout
    evs = fl.read(root, SRC)
    rec = next(e for e in evs if e["kind"] == "recovered")
    assert rec["sid"] == SRC and rec["why"] == "manual"
    assert fl.driver(evs) == SRC
    sd = notice(run_as(tmp_path, SUCC))
    assert "stop driving the branch" in sd and SRC[:8] in sd


def test_classified_once_per_wall(tmp_path):
    """The classification marker (.revival-classified/<sid> = wall uuid) makes it once per wall."""
    root = tmp_path / "takeovers"
    jwall(root, SRC, SRC, hint="AAAA", uuid="w-uuid-9")
    jlaunch(root, SRC, "tk-1", SUCC)
    _session_file(tmp_path, os.getpid())
    notice(run_as(tmp_path, SRC, token=OTHER_TOKEN))
    silent(run_as(tmp_path, SRC, token=OTHER_TOKEN))
    revs = [e for e in fl.read(root, SRC) if e["kind"] == "revived" or e["kind"] == "recovered"]
    assert len(revs) == 1, revs
    marker = (root / ".revival-classified" / SRC).read_text().strip()
    assert marker == "w-uuid-9"


def test_notice_wording_has_no_orders(tmp_path):
    """Constraint 4: no notice reads as an order or as permission to ignore a session."""
    root = tmp_path / "takeovers"
    jwall(root, SRC, SRC, hint="AAAA")
    jlaunch(root, SRC, "tk-1", SUCC)
    jheld(root, SRC, "tk-1")
    _session_file(tmp_path, os.getpid())
    _source_session_file(tmp_path, os.getpid())
    texts = [notice(run_as(tmp_path, SRC))]
    jwall(root, SRC, SRC, hint="AAAA", uuid="w-uuid-2", tk="tk-2")   # a fresh wall episode
    texts.append(notice(run_as(tmp_path, SRC, token=OTHER_TOKEN)))
    texts.append(notice(run_as(tmp_path, SUCC)))
    for text in texts:
        for banned in ("STAND DOWN", "must", "Check that window"):
            assert banned not in text, (banned, text)


# --- ported from the delegate's f7823927 (its extra Task 4 tests) -----------------------


def test_true_recovery_cancels_open_hold(tmp_path):
    root = tmp_path / "takeovers"
    jwall(root, SRC, SRC, hint="AAAA")
    jlaunch(root, SRC, "tk-1", SUCC)
    jheld(root, SRC, "tk-1")
    _session_file(tmp_path, os.getpid())
    notice(run_as(tmp_path, SRC, token=OTHER_TOKEN))
    cans = [e for e in fl.read(root, SRC) if e["kind"] == "cancelled"]
    assert len(cans) == 1 and cans[0]["tk"] == "tk-1" and cans[0]["why"] == "recovered", cans


def test_standdown_silent_when_driver_is_me(tmp_path):
    root = tmp_path / "takeovers"
    jwall(root, SRC, SRC)
    jlaunch(root, SRC, "tk-1", SUCC)
    silent(run_as(tmp_path, SUCC))            # SUCC still drives: nothing to say


def test_standdown_silent_when_not_a_lineage_member(tmp_path):
    root = tmp_path / "takeovers"
    jwall(root, SRC, SRC)
    jlaunch(root, SRC, "tk-9", S2)
    silent(run_as(tmp_path, SUCC))            # SUCC appears in no journal


def test_standdown_new_driver_event_notices_again(tmp_path):
    root = tmp_path / "takeovers"
    jwall(root, SRC, SRC, uuid="w-src")
    jlaunch(root, SRC, "tk-1", SUCC)
    t_rec = _iso(datetime.now(timezone.utc) - timedelta(minutes=10))
    fl.append(root, SRC, {"kind": "recovered", "sid": SRC, "why": "new_key", "ts": t_rec})
    text = notice(run_as(tmp_path, SUCC))
    assert f"Your source session {SRC[:8]} is working again (new key)." in text
    t_l2 = _iso(datetime.now(timezone.utc) - timedelta(minutes=5))
    jlaunch(root, SRC, "tk-2", S2, ts=t_l2)
    text2 = notice(run_as(tmp_path, SUCC))
    assert "superseded" in text2.lower() and S2[:8] in text2
    assert (root / ".stand-down-noticed" / SUCC).read_text().strip() == t_l2


def test_journal_notice_survives_an_ascii_stdout(tmp_path):
    root = tmp_path / "takeovers"
    jwall(root, SRC, SRC, hint="AAAA")
    jlaunch(root, SRC, "tk-1", SUCC)
    _session_file(tmp_path, os.getpid())
    text = notice(run_as(tmp_path, SRC, token=OTHER_TOKEN, PYTHONIOENCODING="ascii"))
    assert "working again" in text
    assert (root / ".revival-classified" / SRC).is_file()


def test_wall_fallback_via_transcript_uuid(tmp_path):
    """§4.1a.1: a resumed/forked transcript carries the wall record's uuid verbatim, so the wall
    classifies even when the session id changed."""
    root = tmp_path / "takeovers"
    tr = tmp_path / "resumed.jsonl"
    tr.write_text(json.dumps({"type": "assistant", "sessionId": "other", "uuid": "wall-uuid-9",
                              "timestamp": _iso(DT_SHORT),
                              "message": {"role": "assistant", "content": []}}) + "\n")
    jwall(root, SID, "old-sid", hint="AAAA", uuid="wall-uuid-9")   # wall under the OLD id
    jlaunch(root, SID, "tk-1", SUCC)
    _session_file(tmp_path, os.getpid())
    stdin = json.dumps({"session_id": "new-sid", "hook_event_name": "UserPromptSubmit",
                        "prompt": "x", "transcript_path": str(tr)})
    text = notice(run(tmp_path, stdin, ANTHROPIC_AUTH_TOKEN=OTHER_TOKEN))
    assert "working again" in text
    assert any(e["kind"] == "recovered" and e["sid"] == "new-sid"
               for e in fl.read(root, SID))


# --- M3 fixes (Step 5 Preview QC review, 2026-12-08) ------------------------------------


def test_true_recovery_delivers_standdown_to_the_inbox(tmp_path):
    """M3 F5 / premortem 1: a parked successor that never prompts must still learn of the
    stand-down — the inbox file exists (what="standdown"), and the PostToolUse hook drains it
    with an ack. 0.75.1 regression: the inbox dir ALREADY exists (a delta was delivered first)
    — deliver() must not FileExistsError."""
    root = tmp_path / "takeovers"
    jwall(root, SRC, SRC, hint="AAAA")
    jlaunch(root, SRC, "tk-1", SUCC)
    _session_file(tmp_path, os.getpid())                      # successor alive
    fl.deliver(root, SRC, SUCC, "delta", "an earlier delta")  # inbox dir now exists
    notice(run_as(tmp_path, SRC, token=OTHER_TOKEN))          # true recovery
    inbox = root / "inbox" / SUCC
    files = list(inbox.glob("*.md"))
    assert len(files) == 2, files          # the earlier delta + the stand-down (0.75.1 regression)
    sd = [p for p in files if "stop driving the branch" in p.read_text()]
    assert len(sd) == 1, files
    evs = fl.read(root, SRC)
    delta = next(e for e in evs if e["kind"] == "delta" and e.get("what") == "standdown")
    assert delta["to"] == SUCC
    # the busy/idle route drains it: PostToolUse hook as the successor -> ack, inbox empty
    r = run(tmp_path, json.dumps({"session_id": SUCC, "hook_event_name": "PostToolUse"}))
    assert r.returncode == 0 and "stop driving the branch" in r.stdout
    assert any(e["kind"] == "ack" and e["delta_id"] == delta["delta_id"] for e in fl.read(root, SRC))
    assert not list(inbox.glob("*.md"))


def test_deliver_spawns_await_ack_watcher(tmp_path, monkeypatch):
    """M3 row 4 / premortem 2: deliver() spawns takeover-hold.py --await-ack detached to
    hold.log (the no-ack -> force-launch fallback lives or dies with this Popen)."""
    root = tmp_path / "takeovers"
    spawned = []

    class FakePopen:
        def __init__(self, argv, **kw):
            spawned.append((argv, kw))

    monkeypatch.setattr("subprocess.Popen", FakePopen)
    fl.deliver(root, "L", SUCC, "delta", "body")
    assert len(spawned) == 1, spawned
    argv, kw = spawned[0]
    assert argv[1].endswith("takeover-hold.py")
    assert argv[2] == "--await-ack" and argv[3] == "L" and argv[4]
    assert kw.get("start_new_session") is True
    assert kw.get("stdout") is not None and kw["stdout"].name.endswith("hold.log")


def test_unsafe_sid_paths_are_rejected(tmp_path):
    """Review-focus item 6: every NEW per-session-id path rejects "/" and leading "."."""
    root = tmp_path / "takeovers"
    with pytest.raises(ValueError):
        fl.deliver(root, "L", "../etc", "delta", "body")
    assert not (root / "inbox").exists()          # nothing written
    with pytest.raises(ValueError):
        fl.drain_inbox(root, "a/b")
    with pytest.raises(ValueError):
        fl.journal_path(root, "../evil")
    # the hooks stay silent and write nothing for a traversal sid (compare the takeover root
    # only — the run() helper creates tmp_path/home itself)
    jwall(root, SRC, SRC)
    before = sorted(p.relative_to(root) for p in root.rglob("*"))
    silent(run(tmp_path, payload(sid="../etc")))
    silent(run_hook_here(tmp_path, payload(sid="a/b")))
    assert sorted(p.relative_to(root) for p in root.rglob("*")) == before


def run_hook_here(tmp_path, stdin):
    """The PostToolUse inbox hook, run as a subprocess with the standard hermetic env."""
    import subprocess
    return subprocess.run([sys.executable, str(REPO / "hooks" / "inbox-notice.py")],
                          input=stdin, capture_output=True, text=True,
                          env=env_for(tmp_path), timeout=30)


def test_portable_excludes_new_takeover_hooks():
    """M3 row 7: inbox-notice ships in portable/ (pinned set) but is NOT registered in
    portable's hooks.json (host-only, like superseded-notice). The old lineage Stop hook was
    removed (0.76.0): it is no longer shipped and still not registered."""
    ph = (REPO / "portable" / "hooks" / "hooks.json").read_text()
    assert "inbox-notice" not in ph and "lineage-stop" not in ph
    assert (REPO / "portable" / "hooks" / "inbox-notice.py").is_file()
    assert not (REPO / "portable" / "hooks" / "lineage-stop.py").exists()


def test_portable_has_no_lineage_stop():
    """The lineage Stop hook was removed (0.76.0): the portable builder must not name it —
    neither in the pinned COPY_FILES list nor in HOST_ONLY_HOOK_MARKERS."""
    text = (REPO / "scripts" / "build-portable.py").read_text()
    assert "lineage-stop" not in text


FAKE_KI = """
def probe_claude_cli(env):
    return {"app": "claude-code", "host": "gw", "hint": env.get("FAKE_HINT", "")} if env.get("FAKE_HINT") else None
"""


def test_helper_key_is_read_through_cost_tracker_probe(tmp_path):
    """Desktop 3P / keyswitch: token env empty, cost-tracker's probe names the key -> no
    'could not be read', and the same key keeps the short-revival class."""
    root = tmp_path / "takeovers"
    jwall(root, SRC, SRC, hint="AAAA")
    jlaunch(root, SRC, "tk-1", SUCC)
    _session_file(tmp_path, os.getpid())
    ki = tmp_path / "key_identity.py"
    ki.write_text(FAKE_KI)
    text = notice(run_as(tmp_path, SRC, token=None, FA_KEY_IDENTITY=str(ki), FAKE_HINT="AAAA"))
    assert "could not be read" not in text
    revs = [e for e in fl.read(root, SRC) if e["kind"] == "revived"]   # 0.93.0: arming delta may follow
    assert len(revs) == 1 and revs[0]["class"] == "short"


def test_missing_key_identity_override_is_named(tmp_path):
    root = tmp_path / "takeovers"
    jwall(root, SRC, SRC, hint="AAAA")
    jlaunch(root, SRC, "tk-1", SUCC)
    _session_file(tmp_path, os.getpid())
    r = run_as(tmp_path, SRC, token=None, FA_KEY_IDENTITY=str(tmp_path / "nope.py"))
    assert "FA_KEY_IDENTITY" in r.stderr
    assert "could not be read" in notice(r)


# --- 2026-12-13 (K10 guard): a long-lived desktop process bills its SPAWN-TIME key -------------
# The probe must be asked PER SESSION: a keyswitch applied while the app kept running names a
# new key in the applied config, and reading it uncorrected fakes a "new key" recovery — which
# cancels the takeover hold and stands the live successor down while the app is still walled.

FAKE_KI_SESSION = """
import os
def probe_claude_cli(env):
    return {"app": "claude-code", "host": "gw", "hint": env.get("FAKE_HINT", "")} if env.get("FAKE_HINT") else None

def live_key_for_session(env, session_id, config_dir=None):
    if os.environ.get("FAKE_KI_RECORD"):
        with open(os.environ["FAKE_KI_RECORD"], "w") as f:
            f.write((session_id or "") + chr(10) + str(env.get("COST_TRACKER_SESSIONS_DIR") or ""))
    return {"app": "claude-code", "host": "gw",
            "hint": env.get("FAKE_HINT", "") or "AAAA", "basis": "keyswitch-state+session"}
"""


def test_hook_passes_the_session_id_to_the_session_scoped_probe(tmp_path):
    root = tmp_path / "takeovers"
    jwall(root, SRC, SRC, hint="AAAA")
    jlaunch(root, SRC, "tk-1", SUCC)
    _session_file(tmp_path, os.getpid())
    rec = tmp_path / "recorded-sid.txt"
    ki = tmp_path / "key_identity.py"
    ki.write_text(FAKE_KI_SESSION)
    text = notice(run_as(tmp_path, SRC, token=None, FA_KEY_IDENTITY=str(ki),
                         FAKE_KI_RECORD=str(rec)))
    lines = rec.read_text().splitlines() if rec.exists() else []
    assert lines[:1] == [SRC]                      # the probe was asked ABOUT THIS SESSION
    assert lines[1:] == [str(tmp_path / "home" / ".claude" / "sessions")]  # QC: same registry dir
    assert "could not be read" not in text


FAKE_KI_GUARD = """
def probe_claude_cli(env):
    return {"app": "claude-code", "host": "gw", "hint": "BBBB", "basis": "keyswitch-state"}

def live_key_for_session(env, session_id, config_dir=None):
    return {"app": "claude-code", "host": "gw", "hint": "AAAA", "basis": "keyswitch-state+session"}
"""


def test_session_scoped_probe_prevents_a_false_new_key_recovery(tmp_path):
    """probe_claude_cli alone names the post-switch state key (BBBB != wall AAAA) — with the
    session-scoped correction the spawn-time key (AAAA) wins and the revival stays short."""
    root = tmp_path / "takeovers"
    jwall(root, SRC, SRC, hint="AAAA")
    jlaunch(root, SRC, "tk-1", SUCC)
    _session_file(tmp_path, os.getpid())
    ki = tmp_path / "key_identity.py"
    ki.write_text(FAKE_KI_GUARD)
    text = notice(run_as(tmp_path, SRC, token=None, FA_KEY_IDENTITY=str(ki)))
    assert "working again" not in text               # no false "new key" recovery
    events = fl.read(root, SRC)
    revs = [e for e in events if e["kind"] == "revived"]   # 0.93.0: the arming delta may follow
    assert len(revs) == 1 and revs[0]["class"] == "short"  # the spawn-time key is still the wall's key
    assert not any(e.get("kind") == "recovered" for e in events)


# --- 0.93.0: poka-yoke B — the short-revival arming note ---------------------------------

def test_short_revival_delivers_arming_note_to_driver(tmp_path):
    """Same key, no reset since the wall -> the live successor is ARMED via its lineage inbox
    (keep driving; a stand-down is valid only via the lineage) and the source's prose drops the
    'Do NOT tell' prohibition for a status line + the takeback verb."""
    root = tmp_path / "takeovers"
    jwall(root, SRC, SRC, hint="AAAA")
    jlaunch(root, SRC, "tk-1", SUCC)
    _session_file(tmp_path, os.getpid())                        # successor alive
    text = notice(run_as(tmp_path, SRC))                        # same key, pre-reset
    assert "takeback" in text and "armed" in text
    assert "Do NOT tell the successor" not in text
    inbox = root / "inbox" / SUCC
    files = list(inbox.glob("*.md"))
    assert len(files) == 1, files
    body = files[0].read_text()
    assert "keep driving" in body.lower() and "handover" in body
    # QC 0.93.0 finding 1: the clause that arms the recipient against the exact threat
    assert "not a handover" in body
    evs = fl.read(root, SRC)
    delta = next(e for e in evs if e["kind"] == "delta" and e.get("what") == "sourcerevived")
    assert delta["to"] == SUCC
    assert not (root / "hold.log").exists()                     # env_for: FA_HOLD_SPAWN=0


def test_short_revival_without_live_driver_writes_no_inbox(tmp_path):
    """Guard: no live successor -> the classification still happens (marker), nothing is
    delivered, and with a readable same-key token the source gets no prose at all."""
    root = tmp_path / "takeovers"
    jwall(root, SRC, SRC, hint="AAAA")
    jlaunch(root, SRC, "tk-1", SUCC)                            # no session file -> SUCC dead
    run_as(tmp_path, SRC)                       # the launch notice to the source may fire; the
    assert not (root / "inbox" / SUCC).exists() # GUARD is: a dead driver is never delivered to
    assert (root / ".revival-classified" / SRC).is_file()


def test_sourcerevived_kind_never_spawns_hold(tmp_path, monkeypatch):
    """The arming note is informational: the driver is alive and driving, so the no-ack
    force-launch fallback must never arm for it (same rationale as standdown/handover, 0.82.0)."""
    spawned = []

    class FakePopen:
        def __init__(self, argv, **kw):
            spawned.append((argv, kw))

    monkeypatch.setattr("subprocess.Popen", FakePopen)
    monkeypatch.setenv("FA_HOLD_SPAWN", "1")                    # even with spawning enabled
    fl.deliver(tmp_path / "takeovers", SRC, SUCC, "sourcerevived", "body")
    assert spawned == [], spawned


def test_legacy_notice_unifies_role_change_advice(tmp_path):
    """0.93.0: the legacy (.launched) path must not advise raw SendMessage coordination while
    the journal path prohibits it — one policy: coordinate by any channel; the driver role
    moves only through the journal."""
    plant(tmp_path)
    text = notice(run(tmp_path, payload()))
    assert "fa-takeover takeback" in text and "fa-takeover handover" in text
    assert "SendMessage if it is alive" not in text
    assert "handoff.md" in text
