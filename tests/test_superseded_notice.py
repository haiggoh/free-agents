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
from datetime import datetime, timedelta, timezone
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
# SN_HOOK overrides the hook path for the RED-on-db471d5 receipt (handoff ruling 8)
HOOK = Path(os.environ.get("SN_HOOK") or (REPO / "hooks" / "superseded-notice.py"))
SID = "87ea7ac0-832e-4312-b8db-02a06b2509e4"
SUCC = "5da120e3-47ee-4b65-b3cd-56a8b3f34912"
TK = "tk-20261206080759-6330391b-fa-0721-free-session-takeovers-after-b"


def _iso(dt):
    return dt.isoformat().replace("+00:00", "Z")


def env_for(tmp_path, **extra):
    # key vars are stripped so a test sets the fake token explicitly (Task 4: own hint)
    env = {k: v for k, v in os.environ.items()
           if k not in ("FA_TAKEOVER_DIR", "XDG_STATE_HOME", "ANTHROPIC_AUTH_TOKEN", "ANTHROPIC_API_KEY")}
    env.update(HOME=str(tmp_path / "home"), FA_TAKEOVER_DIR=str(tmp_path / "takeovers"))
    env.update(extra)
    return env


def run(tmp_path, stdin, *args, **env_extra):
    (tmp_path / "home").mkdir(exist_ok=True)
    return subprocess.run([sys.executable, str(HOOK), *args], input=stdin, capture_output=True,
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
    assert hit[0][1] is not None and hit[0][1] <= 5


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


# --- 0.75.0 Task 4: revival classification from the lineage journal ----------------------
#
# The hook reads the journal of lineage_root_for(root, sid): the newest `wall` with sid == sid
# (fallback: a wall whose uuid appears in this transcript — a resumed/forked transcript carries
# it verbatim, §4.1a.1). Once per wall (.revival-classified/<sid> = wall uuid) it classifies
# own-key-vs-wall-key + reset and journals revived / recovered (+ cancelled for an open hold).
# The successor side replaces slice-1's transcript trigger: a lineage member that is not the
# driver, with a driver-moving event newer than its last notice, gets the stand-down (recovered)
# or superseded (newer launch) text. `fa-takeover takeback <sid>` appends recovered(manual).

SRC = "11111111-2222-3333-4444-555555555555"
S2 = "22222222-6666-7777-8888-999999999999"
WALL_UUID = "wall-uuid-1"
TOKEN_AAAA = "sk-test-xxxxAAAA"  # key hint AAAA — never more than 4 chars are read
TOKEN_BBBB = "sk-test-yyyyBBBB"  # key hint BBBB


def plant_events(base, lineage, events):
    """Append journal lines for `lineage` under base/"takeovers"."""
    d = base / "takeovers" / "lineage"
    d.mkdir(parents=True, exist_ok=True)
    with open(d / f"{lineage}.jsonl", "a", encoding="utf-8") as fh:
        for ev in events:
            fh.write(json.dumps(ev) + "\n")
    return base / "takeovers"


def journal(base, lineage):
    p = base / "takeovers" / "lineage" / f"{lineage}.jsonl"
    if not p.exists():
        return []
    return [json.loads(line) for line in p.read_text(encoding="utf-8").splitlines() if line.strip()]


def _wall_ev(sid=SID, key_hint="AAAA", ts=None, uuid=WALL_UUID, tk=TK, line=2):
    return {"kind": "wall", "sid": sid, "key_hint": key_hint, "line": line, "uuid": uuid,
            "cost": 40.0, "tk": tk, "ts": ts or _iso(datetime.now(timezone.utc) - timedelta(minutes=30))}


def _launch_ev(succ=SUCC, tk=TK, ts=None):
    return {"kind": "launch", "tk": tk, "successor": succ, "route": "r",
            "ts": ts or _iso(datetime.now(timezone.utc) - timedelta(minutes=20))}


def _held_ev(tk="tk-held", ts=None):
    return {"kind": "held", "tk": tk, "ts": ts or _iso(datetime.now(timezone.utc) - timedelta(minutes=10))}


def test_short_revival_does_not_stand_down_successor(tmp_path):
    plant_events(tmp_path, SID, [_wall_ev(), _launch_ev()])
    _session_file(tmp_path, os.getpid())  # the successor is alive
    text = notice(run(tmp_path, payload(), ANTHROPIC_AUTH_TOKEN=TOKEN_AAAA))
    assert "superseded" in text.lower() and f"fa-takeover takeback {SID[:8]}" in text
    revs = [e for e in journal(tmp_path, SID) if e["kind"] == "revived"]
    assert len(revs) == 1 and revs[0]["class"] == "short" and revs[0]["sid"] == SID
    assert not [e for e in journal(tmp_path, SID) if e["kind"] == "recovered"]  # driver unchanged
    assert (tmp_path / "takeovers" / ".revival-classified" / SID).read_text().strip() == WALL_UUID
    silent(run(tmp_path, payload(sid=SUCC)))  # the successor is NOT told to stand down


def test_true_recovery_new_key_stands_down_successor(tmp_path):
    plant_events(tmp_path, SID, [_wall_ev(), _launch_ev()])
    _session_file(tmp_path, os.getpid())
    text = notice(run(tmp_path, payload(), ANTHROPIC_AUTH_TOKEN=TOKEN_BBBB))
    assert "This session is working again (new key) and is the driver again." in text
    assert f"Its successor {SUCC[:8]} was asked to stand down." in text
    (rec,) = [e for e in journal(tmp_path, SID) if e["kind"] == "recovered"]
    assert rec["sid"] == SID and rec["why"] == "new key"
    # the stand-down reaches the successor through the JOURNAL (integrator ruling 1)
    stext = notice(run(tmp_path, payload(sid=SUCC)))
    assert f"Your source session {SID[:8]} is working again (new key)." in stext
    assert "Please stop driving the branch: keep your work committed, then wait for instructions." in stext
    assert (tmp_path / "takeovers" / ".stand-down-noticed" / SUCC).read_text().strip() == rec["ts"]


def test_reset_passed_same_key_is_true_recovery(tmp_path):
    old = _iso(datetime.now(timezone.utc) - timedelta(days=2))
    plant_events(tmp_path, SID, [_wall_ev(ts=old), _launch_ev(ts=old)])
    _session_file(tmp_path, os.getpid())
    text = notice(run(tmp_path, payload(), ANTHROPIC_AUTH_TOKEN=TOKEN_AAAA))
    assert "working again (budget reset)" in text
    (rec,) = [e for e in journal(tmp_path, SID) if e["kind"] == "recovered"]
    assert rec["why"] == "budget reset"


def test_unknown_key_is_short_and_says_so(tmp_path):
    plant_events(tmp_path, SID, [_wall_ev(), _launch_ev()])
    _session_file(tmp_path, os.getpid())
    text = notice(run(tmp_path, payload()))  # no key in env: own hint unknown
    assert "(The key this session uses could not be read.)" in text
    (rev,) = [e for e in journal(tmp_path, SID) if e["kind"] == "revived"]
    assert rev["class"] == "short"


def test_true_recovery_cancels_open_hold(tmp_path):
    plant_events(tmp_path, SID, [_wall_ev(), _launch_ev(), _held_ev()])
    _session_file(tmp_path, os.getpid())
    notice(run(tmp_path, payload(), ANTHROPIC_AUTH_TOKEN=TOKEN_BBBB))
    (can,) = [e for e in journal(tmp_path, SID) if e["kind"] == "cancelled"]
    assert can["tk"] == "tk-held" and can["why"] == "recovered"


def test_resumed_successor_after_newer_launch_gets_superseded(tmp_path):
    """§4.1a.2: a resumed successor after a NEWER launch is told it is superseded."""
    t20 = _iso(datetime.now(timezone.utc) - timedelta(minutes=20))
    t10 = _iso(datetime.now(timezone.utc) - timedelta(minutes=10))
    plant_events(tmp_path, SRC, [_wall_ev(sid=SRC, uuid="w-src"), _launch_ev(succ=SUCC, tk="tk-1", ts=t20),
                                 _launch_ev(succ=S2, tk="tk-2", ts=t10)])
    _session_file(tmp_path, os.getpid())  # the resumed SUCC is alive
    text = notice(run(tmp_path, payload(sid=SUCC)))
    assert "superseded" in text.lower() and S2[:8] in text and "tk-2" in text
    assert (tmp_path / "takeovers" / ".stand-down-noticed" / SUCC).read_text().strip() == t10
    silent(run(tmp_path, payload(sid=SUCC)))  # once per driver-moving event


def test_classified_once_per_wall(tmp_path):
    plant_events(tmp_path, SID, [_wall_ev(), _launch_ev()])
    _session_file(tmp_path, os.getpid())
    notice(run(tmp_path, payload(), ANTHROPIC_AUTH_TOKEN=TOKEN_AAAA))
    silent(run(tmp_path, payload(), ANTHROPIC_AUTH_TOKEN=TOKEN_AAAA))  # same wall: once only
    assert len([e for e in journal(tmp_path, SID) if e["kind"] == "revived"]) == 1
    plant_events(tmp_path, SID, [_wall_ev(uuid="wall-uuid-2",
                                          ts=_iso(datetime.now(timezone.utc) - timedelta(minutes=5)))])
    notice(run(tmp_path, payload(), ANTHROPIC_AUTH_TOKEN=TOKEN_AAAA))  # a new wall classifies again
    assert len([e for e in journal(tmp_path, SID) if e["kind"] == "revived"]) == 2
    assert (tmp_path / "takeovers" / ".revival-classified" / SID).read_text().strip() == "wall-uuid-2"


FORBIDDEN_ORDERS = ("STAND DOWN", "must", "Check that window")


def test_notice_wording_has_no_orders(tmp_path):
    """User rule: notices are suggestions, never orders — no shouting, no "must". Every notice
    path the hook can emit is collected here and checked."""
    texts = []
    a = tmp_path / "a"; a.mkdir()
    plant_events(a, SID, [_wall_ev(), _launch_ev(), _held_ev()])
    _session_file(a, os.getpid())
    texts.append(notice(run(a, payload())))  # short revival: unknown key + open hold + live successor
    b = tmp_path / "b"; b.mkdir()
    plant_events(b, SID, [_wall_ev(), _launch_ev()])
    _session_file(b, os.getpid())
    texts.append(notice(run(b, payload(), ANTHROPIC_AUTH_TOKEN=TOKEN_BBBB)))  # true recovery, new key
    texts.append(notice(run(b, payload(sid=SUCC))))  # successor stand-down (recovered)
    c = tmp_path / "c"; c.mkdir()
    t20 = _iso(datetime.now(timezone.utc) - timedelta(minutes=20))
    t10 = _iso(datetime.now(timezone.utc) - timedelta(minutes=10))
    plant_events(c, SRC, [_wall_ev(sid=SRC, uuid="w-src"), _launch_ev(succ=SUCC, tk="tk-1", ts=t20),
                          _launch_ev(succ=S2, tk="tk-2", ts=t10)])
    _session_file(c, os.getpid())
    texts.append(notice(run(c, payload(sid=SUCC))))  # successor superseded (newer launch)
    d = tmp_path / "d"; d.mkdir()
    plant(d)  # old package, no journal: the 0.74.5 .launched path still notices
    texts.append(notice(run(d, payload(), ANTHROPIC_AUTH_TOKEN=TOKEN_AAAA)))
    assert texts and all(t.strip() for t in texts)
    for t in texts:
        for bad in FORBIDDEN_ORDERS:
            assert bad not in t, (bad, t)


def test_standdown_second_prompt_is_silent(tmp_path):
    plant_events(tmp_path, SID, [_wall_ev(), _launch_ev()])
    _session_file(tmp_path, os.getpid())
    notice(run(tmp_path, payload(), ANTHROPIC_AUTH_TOKEN=TOKEN_BBBB))  # source recovers
    notice(run(tmp_path, payload(sid=SUCC)))  # successor told once
    silent(run(tmp_path, payload(sid=SUCC)))


def test_standdown_silent_when_driver_is_me(tmp_path):
    plant_events(tmp_path, SID, [_wall_ev(), _launch_ev()])
    silent(run(tmp_path, payload(sid=SUCC)))  # SUCC still drives: nothing to say


def test_standdown_silent_when_not_a_lineage_member(tmp_path):
    plant_events(tmp_path, SRC, [_wall_ev(sid=SRC, uuid="w-src"), _launch_ev(succ=S2, tk="tk-9")])
    silent(run(tmp_path, payload(sid=SUCC)))  # SUCC appears in no journal


def test_standdown_new_driver_event_notices_again(tmp_path):
    plant_events(tmp_path, SRC, [_wall_ev(sid=SRC, uuid="w-src"), _launch_ev(succ=SUCC, tk="tk-1")])
    t_rec = _iso(datetime.now(timezone.utc) - timedelta(minutes=10))
    plant_events(tmp_path, SRC, [{"kind": "recovered", "sid": SRC, "why": "new key", "ts": t_rec}])
    text = notice(run(tmp_path, payload(sid=SUCC)))
    assert f"Your source session {SRC[:8]} is working again (new key)." in text
    t_l2 = _iso(datetime.now(timezone.utc) - timedelta(minutes=5))
    plant_events(tmp_path, SRC, [_launch_ev(succ=S2, tk="tk-2", ts=t_l2)])
    text2 = notice(run(tmp_path, payload(sid=SUCC)))
    assert "superseded" in text2.lower() and S2[:8] in text2
    assert (tmp_path / "takeovers" / ".stand-down-noticed" / SUCC).read_text().strip() == t_l2


def test_journal_notice_survives_an_ascii_stdout(tmp_path):
    plant_events(tmp_path, SID, [_wall_ev(), _launch_ev()])
    _session_file(tmp_path, os.getpid())
    text = notice(run(tmp_path, payload(), ANTHROPIC_AUTH_TOKEN=TOKEN_BBBB, PYTHONIOENCODING="ascii"))
    assert "working again (new key)" in text
    assert (tmp_path / "takeovers" / ".revival-classified" / SID).exists()


def test_wall_fallback_via_transcript_uuid(tmp_path):
    """§4.1a.1: a resumed/forked transcript carries the wall record's uuid verbatim, so a wall
    whose uuid appears in THIS transcript classifies even when the session id changed."""
    tr = tmp_path / "resumed.jsonl"
    tr.write_text(json.dumps({"type": "assistant", "sessionId": "other", "uuid": "wall-uuid-9",
                              "timestamp": _iso(datetime.now(timezone.utc) - timedelta(minutes=25)),
                              "message": {"role": "assistant", "content": []}}) + "\n")
    plant_events(tmp_path, SID, [_wall_ev(sid="old-sid", uuid="wall-uuid-9"), _launch_ev()])
    _session_file(tmp_path, os.getpid())
    stdin = json.dumps({"session_id": "new-sid", "hook_event_name": "UserPromptSubmit",
                        "prompt": "x", "transcript_path": str(tr)})
    text = notice(run(tmp_path, stdin, ANTHROPIC_AUTH_TOKEN=TOKEN_AAAA))
    assert "superseded" in text.lower() and "fa-takeover takeback new-sid" in text
    revs = [e for e in journal(tmp_path, SID) if e["kind"] == "revived"]
    assert len(revs) == 1 and revs[0]["sid"] == "new-sid"
    assert (tmp_path / "takeovers" / ".revival-classified" / "new-sid").read_text().strip() == "wall-uuid-9"
