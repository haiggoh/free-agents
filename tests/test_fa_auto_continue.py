"""fa-auto-continue (user 2026-12-24 "Build auto-continue"): after keyswitch answers `swapped` for a
wall, wait out the key helper's TTL, then send the walled session ONE "continue" message through a
headless free-lane messenger (SendMessage), so the walled turn resumes on the new key with nobody
typing. Measured 2026-12-24 00:35Z: 748a88f9 continued in the same process on its next input.

Every test runs the REAL script as a subprocess (spawn seam). The launcher is a stub (never a real
lane), HOME / KEYSWITCH_CONFIG_DIR / FA_TAKEOVER_DIR are tmp, FA_NOTIFY_SINK records notices."""
import json
import os
import subprocess
import sys
from pathlib import Path

SCRIPT = Path(__file__).resolve().parent.parent / "bin" / "fa-auto-continue.py"
SID = "11111111-2222-3333-4444-555555555555"
WALL = {"type": "assistant", "timestamp": "2026-12-24T00:35:07Z", "isApiErrorMessage": True,
        "apiErrorStatus": 422,
        "message": {"role": "assistant",
                    "content": [{"type": "text", "text": "API Error: 422 Budget has been exceeded!"}]}}
REPLY = {"type": "assistant", "timestamp": "2026-12-24T00:36:00Z",
         "message": {"role": "assistant", "model": "m-x", "content": [{"type": "text", "text": "ok"}]}}

STUB = r'''#!/usr/bin/env python3
"""Stub remote-session.sh: records the lane, and in 'deliver' mode appends a user record with the
messenger nonce to the target transcript (what a real SendMessage delivery produces)."""
import json, os, re, sys
alias = sys.argv[1]
with open(os.environ["STUB_LOG"], "a") as fh:
    fh.write(alias + "\n")
if alias in os.environ.get("STUB_FAIL", "").split(","):
    sys.exit(1)
prompt = open(sys.argv[sys.argv.index("--prompt-file") + 1]).read()
nonce = re.search(r"auto-continue ([0-9a-f]{12})", prompt).group(1)
to = re.search(r'to = "([^"]+)"', prompt).group(1)
with open(os.environ["STUB_SEEN_TO"], "a") as fh:
    fh.write(to + "\n")
with open(os.environ["STUB_TRANSCRIPT"], "a") as fh:
    fh.write(json.dumps({"type": "user", "message": {"role": "user", "content":
             "Another Claude session sent a message: continue [auto-continue " + nonce + "]"}}) + "\n")
'''


def _setup(tmp_path, recs=(WALL,), verdict="swapped", alive=True, fail=""):
    tr = tmp_path / "t.jsonl"
    tr.write_text("".join(json.dumps(r) + "\n" for r in recs))
    kcfg = tmp_path / "ks"
    (kcfg / "verdicts").mkdir(parents=True)
    wall_id = f"{SID}-{len(recs)}"
    if verdict:
        (kcfg / "verdicts" / wall_id).write_text(json.dumps(
            {"verdict": verdict, "key": "Joyia-CodeB", "app": "desktop", "wall_id": wall_id}))
    sess = tmp_path / "home" / ".claude" / "sessions"
    sess.mkdir(parents=True)
    pid = os.getpid() if alive else 999999
    (sess / f"{pid}.json").write_text(json.dumps(
        {"sessionId": SID, "pid": pid, "name": "walled one",
         "messagingSocketPath": "/tmp/cc-socks/4242.sock"}))
    stub = tmp_path / "launcher"
    stub.write_text(STUB)
    stub.chmod(0o755)
    env = {"PATH": "/usr/bin:/bin", "HOME": str(tmp_path / "home"),
           "KEYSWITCH_CONFIG_DIR": str(kcfg), "FA_TAKEOVER_DIR": str(tmp_path / "takeovers"),
           "FA_NOTIFY_SINK": str(tmp_path / "notify.jsonl"), "FA_AUTO_CONTINUE_DELAY_S": "0",
           "FA_AUTO_CONTINUE_CONFIRM_S": "2", "FA_AUTO_CONTINUE_LAUNCHER": str(stub),
           "FA_AUTO_CONTINUE_LANES": "lane-a,lane-b", "STUB_LOG": str(tmp_path / "lanes.log"),
           "STUB_SEEN_TO": str(tmp_path / "to.log"), "STUB_TRANSCRIPT": str(tr), "STUB_FAIL": fail,
           "FA_SWAP_WATCHDOG": "0"}
    return tr, wall_id, env


def _run(tmp_path, wall_id, tr, env, *extra):
    return subprocess.run([sys.executable, str(SCRIPT), "run", "--session", SID, "--wall-id", wall_id,
                           "--transcript", str(tr), *extra], env=env, capture_output=True, text=True,
                          timeout=60)


def _lines(p):
    return p.read_text().split() if p.exists() else []


def _notices(tmp_path):
    p = tmp_path / "notify.jsonl"
    return [json.loads(x) for x in p.read_text().splitlines()] if p.exists() else []


def test_help_and_unknown_flag():
    r = subprocess.run([sys.executable, str(SCRIPT), "--help"], capture_output=True, text=True)
    assert r.returncode == 0 and "FA_AUTO_CONTINUE_LANES" in r.stdout
    r = subprocess.run([sys.executable, str(SCRIPT), "run", "--bogus"], capture_output=True, text=True)
    assert r.returncode == 2 and "usage" in r.stderr.lower()


def test_swapped_wall_sends_one_continue_to_the_sessions_socket(tmp_path):
    tr, wall_id, env = _setup(tmp_path)
    r = _run(tmp_path, wall_id, tr, env)
    assert r.returncode == 0, r.stderr
    assert _lines(tmp_path / "lanes.log") == ["lane-a"]            # first lane delivered
    assert _lines(tmp_path / "to.log") == ["uds:/tmp/cc-socks/4242.sock"]  # deterministic address
    assert _notices(tmp_path) == []


def test_once_per_wall_id(tmp_path):
    tr, wall_id, env = _setup(tmp_path)
    assert _run(tmp_path, wall_id, tr, env).returncode == 0
    r = _run(tmp_path, wall_id, tr, env)
    assert r.returncode == 0 and _lines(tmp_path / "lanes.log") == ["lane-a"], r.stderr
    log = (tmp_path / "takeovers" / "auto-continue" / "auto-continue.log").read_text()
    assert f"{wall_id}: already handled" in log, log     # the per-wall claim, not only the key guard


def test_once_per_session_per_new_key_across_wall_ids(tmp_path):
    """Loop guard (2026-12-24): a continue that lands in a process still holding the OLD key walls
    again with a NEW wall id but the SAME verdict key (already-rotated). That must not resend."""
    tr, wall_id, env = _setup(tmp_path)
    assert _run(tmp_path, wall_id, tr, env).returncode == 0
    wall2 = f"{SID}-99"
    (Path(env["KEYSWITCH_CONFIG_DIR"]) / "verdicts" / wall2).write_text(json.dumps(
        {"verdict": "swapped", "key": "Joyia-CodeB", "action": "already-rotated", "wall_id": wall2}))
    tr.write_text(tr.read_text() + json.dumps(WALL) + "\n")          # walled again after the continue
    r = _run(tmp_path, wall2, tr, env)
    assert r.returncode == 0 and _lines(tmp_path / "lanes.log") == ["lane-a"], r.stderr
    log = (tmp_path / "takeovers" / "auto-continue" / "auto-continue.log").read_text()
    assert "Joyia-CodeB" in log and "already sent" in log, log
    wall3 = f"{SID}-100"                                              # a NEW key -> one more send
    (Path(env["KEYSWITCH_CONFIG_DIR"]) / "verdicts" / wall3).write_text(json.dumps(
        {"verdict": "swapped", "key": "Joyia-CodeC", "wall_id": wall3}))
    assert _run(tmp_path, wall3, tr, env).returncode == 0
    assert _lines(tmp_path / "lanes.log") == ["lane-a", "lane-a"]


def test_never_when_the_session_already_answered_after_the_wall(tmp_path):
    tr, wall_id, env = _setup(tmp_path, recs=(WALL, REPLY))
    r = _run(tmp_path, wall_id, tr, env)
    assert r.returncode == 0 and _lines(tmp_path / "lanes.log") == [], r.stderr


def test_never_when_the_verdict_is_not_swapped(tmp_path):
    for v in ("handover", "stop", "switch", None):
        sub = tmp_path / str(v)
        sub.mkdir()
        tr, wall_id, env = _setup(sub, verdict=v)
        r = _run(sub, wall_id, tr, env)
        assert r.returncode == 0 and _lines(sub / "lanes.log") == [], (v, r.stderr)


def test_never_when_the_session_is_gone(tmp_path):
    tr, wall_id, env = _setup(tmp_path, alive=False)
    r = _run(tmp_path, wall_id, tr, env)
    assert r.returncode == 0 and _lines(tmp_path / "lanes.log") == [], r.stderr


def test_falls_over_to_the_next_lane(tmp_path):
    tr, wall_id, env = _setup(tmp_path, fail="lane-a")
    r = _run(tmp_path, wall_id, tr, env)
    assert r.returncode == 0, r.stderr
    assert _lines(tmp_path / "lanes.log") == ["lane-a", "lane-b"]


def test_a_lane_that_claims_success_without_delivery_is_not_trusted(tmp_path):
    """Delivery is proven by the nonce landing in the walled transcript, never by exit 0."""
    tr, wall_id, env = _setup(tmp_path)
    env["STUB_TRANSCRIPT"] = str(tmp_path / "elsewhere.jsonl")   # stub exits 0, delivers nowhere
    r = _run(tmp_path, wall_id, tr, env)
    assert r.returncode == 1
    assert _lines(tmp_path / "lanes.log") == ["lane-a", "lane-b"]


def test_every_lane_failing_is_loud(tmp_path):
    tr, wall_id, env = _setup(tmp_path, fail="lane-a,lane-b")
    r = _run(tmp_path, wall_id, tr, env)
    assert r.returncode == 1
    notes = _notices(tmp_path)
    assert len(notes) == 1 and SID[:8] in notes[0]["text"] and "send" in notes[0]["text"], notes
    log = (tmp_path / "takeovers" / "auto-continue" / "auto-continue.log").read_text()
    assert "MISSED" in log and wall_id in log


def test_set_but_invalid_override_aborts_naming_it(tmp_path):
    tr, wall_id, env = _setup(tmp_path)
    env["FA_AUTO_CONTINUE_DELAY_S"] = "soon"
    r = _run(tmp_path, wall_id, tr, env)
    assert r.returncode == 2 and "FA_AUTO_CONTINUE_DELAY_S" in r.stderr
    assert _lines(tmp_path / "lanes.log") == []
    # QC D6 (Gemini 3.8 Flash, 2026-12-24): detached, stderr goes nowhere — the log and a notice
    # must carry a config error too
    log = (tmp_path / "takeovers" / "auto-continue" / "auto-continue.log").read_text()
    assert "FA_AUTO_CONTINUE_DELAY_S" in log and "nothing sent" in log, log
    assert any("FA_AUTO_CONTINUE_DELAY_S" in n["text"] for n in _notices(tmp_path)), _notices(tmp_path)


def _module():
    import importlib.util
    spec = importlib.util.spec_from_file_location("fa_auto_continue", SCRIPT)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def test_defaults_are_the_documented_ones(tmp_path, monkeypatch):
    """QC M1/M2/M4: the defaults are part of the contract (helper TTL 60 s + margin, two lanes)."""
    for k in ("FA_AUTO_CONTINUE_DELAY_S", "FA_AUTO_CONTINUE_CONFIRM_S", "FA_AUTO_CONTINUE_LANES",
              "FA_AUTO_CONTINUE_LAUNCHER", "KEYSWITCH_CONFIG_DIR"):
        monkeypatch.delenv(k, raising=False)
    monkeypatch.setenv("HOME", str(tmp_path))
    mod = _module()
    st = mod._settings()
    assert st["delay"] == 75.0 and st["confirm"] == 60.0
    assert st["lanes"] == ["nvidia-glm53", "gemini-3.8-flash"]
    vdir = tmp_path / ".config" / "joyia-keyswitch" / "verdicts"
    vdir.mkdir(parents=True)
    (vdir / "w-1").write_text('{"verdict": "swapped"}')
    assert mod._verdict("w-1") == {"verdict": "swapped"}


# ---- swapped-wall watchdog (user 2026-12-24 "Build the watchdog") ---------------------------------

REPLAY = """#!/bin/sh
echo "$@" >> "$STUB_REPLAY_LOG"
"""


def _watch(tmp_path, tr, wall_id, env, keep=True):
    stub = tmp_path / "replay"
    stub.write_text(REPLAY)
    stub.chmod(0o755)
    env.update({"FA_SWAP_WATCHDOG": "1", "FA_SWAP_WATCHDOG_S": "0", "FA_AUTO_CONTINUE": "0",
                "FA_SWAP_WATCHDOG_REPLAY": str(stub), "STUB_REPLAY_LOG": str(tmp_path / "replay.log")})
    wdir = tmp_path / "takeovers" / "auto-continue" / "watch"
    wdir.mkdir(parents=True, exist_ok=True)
    if keep:
        (wdir / f"{wall_id}.json").write_text("#fa-endpoint https://llmgw.example/v1\n{}\n")
    return wdir / f"{wall_id}.json"


def test_watchdog_launches_a_takeover_when_the_swap_did_not_revive(tmp_path):
    tr, wall_id, env = _setup(tmp_path)
    kept = _watch(tmp_path, tr, wall_id, env)
    r = _run(tmp_path, wall_id, tr, env)
    assert r.returncode == 0, r.stderr
    assert (tmp_path / "replay.log").read_text().split() == [str(kept)]
    assert _lines(tmp_path / "lanes.log") == []             # FA_AUTO_CONTINUE=0: no message
    notes = _notices(tmp_path)
    assert len(notes) == 1 and SID[:8] in notes[0]["text"] and "takeover" in notes[0]["text"], notes
    log = (tmp_path / "takeovers" / "auto-continue" / "auto-continue.log").read_text()
    assert "WATCHDOG FIRED" in log


def test_watchdog_stays_quiet_when_the_session_recovered(tmp_path):
    tr, wall_id, env = _setup(tmp_path, recs=(WALL, REPLY))
    kept = _watch(tmp_path, tr, wall_id, env)
    assert _run(tmp_path, wall_id, tr, env).returncode == 0
    assert not (tmp_path / "replay.log").exists() and _notices(tmp_path) == []
    assert not kept.exists()          # the kept payload is not left lying around


def test_watchdog_fires_once_per_session_per_key(tmp_path):
    tr, wall_id, env = _setup(tmp_path)
    _watch(tmp_path, tr, wall_id, env)
    assert _run(tmp_path, wall_id, tr, env).returncode == 0
    wall2 = f"{SID}-77"
    (Path(env["KEYSWITCH_CONFIG_DIR"]) / "verdicts" / wall2).write_text(json.dumps(
        {"verdict": "swapped", "key": "Joyia-CodeB", "wall_id": wall2}))
    _watch(tmp_path, tr, wall2, env)
    assert _run(tmp_path, wall2, tr, env).returncode == 0
    assert len((tmp_path / "replay.log").read_text().split()) == 1


def test_watchdog_without_a_kept_spool_is_loud(tmp_path):
    tr, wall_id, env = _setup(tmp_path)
    _watch(tmp_path, tr, wall_id, env, keep=False)
    assert _run(tmp_path, wall_id, tr, env).returncode == 1
    assert not (tmp_path / "replay.log").exists()
    notes = _notices(tmp_path)
    assert len(notes) == 1 and "no takeover" in notes[0]["text"].lower(), notes


def test_watchdog_off_switch_and_invalid_value(tmp_path):
    tr, wall_id, env = _setup(tmp_path)
    _watch(tmp_path, tr, wall_id, env)
    env["FA_SWAP_WATCHDOG"] = "0"
    assert _run(tmp_path, wall_id, tr, env).returncode == 0
    assert not (tmp_path / "replay.log").exists()
    tr2, w2, env2 = _setup(tmp_path / "b" if (tmp_path / "b").mkdir() is None else tmp_path)
    _watch(tmp_path / "b", tr2, w2, env2)
    env2["FA_SWAP_WATCHDOG"] = "maybe"
    r = _run(tmp_path / "b", w2, tr2, env2)
    assert r.returncode == 2 and "FA_SWAP_WATCHDOG" in r.stderr


SLOW_STUB = STUB.replace('''with open(os.environ["STUB_TRANSCRIPT"], "a") as fh:''', '''import subprocess, time
time.sleep(float(os.environ.get("STUB_SLEEP", "0")))  # a slow lane: delivery lands late
reply = os.environ.get("STUB_REPLY_AFTER")
if reply:  # the woken session answers a little after the message lands
    subprocess.Popen([sys.executable, "-c", "import json,sys,time; time.sleep(float(sys.argv[1]));"
                      "open(sys.argv[2],'a').write(json.dumps(json.loads(sys.argv[3]))+'\\\\n')",
                      reply, os.environ["STUB_TRANSCRIPT"], os.environ["STUB_REPLY_JSON"]])
with open(os.environ["STUB_TRANSCRIPT"], "a") as fh:''')


def test_watchdog_counts_from_a_late_continue_not_from_the_wall(tmp_path):
    """Review 2026-12-28 P2-4: t0 was taken at the wall, so a continue delivered after the watchdog
    window made the watchdog check at once and launch a takeover while the woken session was about to
    answer: two drivers on one task. After a delivered continue the window starts at the delivery."""
    tr, wall_id, env = _setup(tmp_path)
    (tmp_path / "launcher").write_text(SLOW_STUB)
    _watch(tmp_path, tr, wall_id, env)
    # margins load cannot erase (0.105.44 gate: 1 s margins flaked when python startup took >1 s):
    # delivery at 7 s is past the 6 s window; the reply lands 2 s after it. Old code checks AT delivery
    # (reply 2 s away -> takeover, RED); fixed code checks 6 s after delivery (reply 4 s in, GREEN).
    env.update({"FA_AUTO_CONTINUE": "1", "FA_SWAP_WATCHDOG_S": "6", "STUB_SLEEP": "7",
                "STUB_REPLY_AFTER": "2", "STUB_REPLY_JSON": json.dumps(REPLY)})
    r = _run(tmp_path, wall_id, tr, env)
    assert r.returncode == 0, r.stderr
    assert _lines(tmp_path / "lanes.log") == ["lane-a"]
    assert not (tmp_path / "replay.log").exists(), "a takeover fired on top of a delivered continue"
    log = (tmp_path / "takeovers" / "auto-continue" / "auto-continue.log").read_text()
    assert "the session recovered" in log, log


def test_watchdog_still_fires_after_a_late_continue_that_got_no_reply(tmp_path):
    """Control: the continue landed, but the session never answered within the window -> takeover."""
    tr, wall_id, env = _setup(tmp_path)
    (tmp_path / "launcher").write_text(SLOW_STUB)
    kept = _watch(tmp_path, tr, wall_id, env)
    env.update({"FA_AUTO_CONTINUE": "1", "FA_SWAP_WATCHDOG_S": "1", "STUB_SLEEP": "2"})
    r = _run(tmp_path, wall_id, tr, env)
    assert r.returncode == 0, r.stderr
    assert (tmp_path / "replay.log").read_text().split() == [str(kept)]


LATE_STUB = STUB.replace('''with open(os.environ["STUB_TRANSCRIPT"], "a") as fh:''', '''import subprocess
# the lane hands the message over, but it lands only after the confirm window, then the woken session replies
subprocess.Popen([sys.executable, "-c", "import json,sys,time; time.sleep(5);"
                  "open(sys.argv[1],'a').write(json.dumps({'type':'user','message':{'role':'user','content':"
                  "'Another Claude session sent a message: continue [auto-continue '+sys.argv[2]+']'}})+'\\\\n');"
                  "time.sleep(3); open(sys.argv[1],'a').write(json.dumps(json.loads(sys.argv[3]))+'\\\\n')",
                  os.environ["STUB_TRANSCRIPT"], nonce, os.environ["STUB_REPLY_JSON"]],
                 stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
sys.exit(0)
with open(os.environ["STUB_TRANSCRIPT"], "a") as fh:''')


def test_a_continue_confirmed_too_late_still_gets_the_full_window(tmp_path):
    """QC 2026-12-28 (waypoint fa-auto-continue-double-drive, 1): a lane whose message lands after the
    confirm window reads as MISSED, so the watchdog counted from the wall and replayed on top of the
    session that message just woke. The window now starts at the last delivery attempt.
    Margins (timing-tests-two-sided): attempt ends ~4.2 s, reply at ~8 s, window 6 s -> old check at
    6 s (2 s before the reply: takeover, RED), fixed check at ~10.2 s (2.2 s after it: GREEN)."""
    tr, wall_id, env = _setup(tmp_path)
    (tmp_path / "launcher").write_text(LATE_STUB)
    _watch(tmp_path, tr, wall_id, env)
    env.update({"FA_AUTO_CONTINUE": "1", "FA_AUTO_CONTINUE_LANES": "lane-a", "FA_AUTO_CONTINUE_CONFIRM_S": "4",
                "FA_SWAP_WATCHDOG_S": "6", "STUB_REPLY_JSON": json.dumps(REPLY)})
    _run(tmp_path, wall_id, tr, env)
    assert not (tmp_path / "replay.log").exists(), "a takeover fired on top of a late-delivered continue"
    log = (tmp_path / "takeovers" / "auto-continue" / "auto-continue.log").read_text()
    assert "MISSED" in log and "the session recovered" in log, log


def test_the_watchdog_judges_its_own_wall_not_a_later_one(tmp_path):
    """QC 2026-12-28 (waypoint fa-auto-continue-double-drive, 2): the watchdog checked for a reply after
    the LAST wall. A session that recovered from wall 1 and then hit wall 2 looked unanswered to wall 1's
    watchdog, which replayed on top of wall 2's own continue."""
    wall2 = dict(WALL, timestamp="2026-12-24T00:40:00Z")
    tr, _w3, env = _setup(tmp_path, recs=(WALL, REPLY, wall2))
    wall1 = f"{SID}-1"
    (tmp_path / "ks" / "verdicts" / wall1).write_text(json.dumps(
        {"verdict": "swapped", "key": "Joyia-CodeA", "app": "desktop", "wall_id": wall1}))
    _watch(tmp_path, tr, wall1, env)
    _run(tmp_path, wall1, tr, env)
    assert not (tmp_path / "replay.log").exists(), "wall 1's watchdog replayed after wall 2"
    log = (tmp_path / "takeovers" / "auto-continue" / "auto-continue.log").read_text()
    assert "the session recovered" in log, log
