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
HOOK = REPO / "hooks" / "superseded-notice.py"
SID = "87ea7ac0-832e-4312-b8db-02a06b2509e4"
SUCC = "5da120e3-47ee-4b65-b3cd-56a8b3f34912"
TK = "tk-20261206080759-6330391b-fa-0721-free-session-takeovers-after-b"


def _iso(dt):
    return dt.isoformat().replace("+00:00", "Z")


def env_for(tmp_path, **extra):
    env = {k: v for k, v in os.environ.items() if k not in ("FA_TAKEOVER_DIR", "XDG_STATE_HOME")}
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
