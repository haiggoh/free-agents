"""hooks/lineage-message-log.py — a PostToolUse hook journaling member→member SendMessage
attempts into the lineage journal (0.93.0 A): an off-journal stand-down order becomes a
visible, handover-intent event instead of a blind spot. Every test runs the hook as a
subprocess against a TEMP takeover root and a TEMP HOME; the seam test runs the exact command
hooks.json builds (spawn-seam rule: wrapper + parser are part of the contract)."""
import json
import os
import subprocess
import sys
import time
from datetime import datetime, timezone
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
HOOK = REPO / "hooks" / "lineage-message-log.py"
FA_DOOR = REPO / "bin" / "fa-door"
SID = "a1b2c3d4-0000-4000-8000-000000000001"     # the source / sender (lineage root)
SUCC = "b2c3d4e5-0000-4000-8000-000000000002"    # the driver / recipient
OUTSIDER = "cccccccc-0000-4000-8000-000000000003"


def _iso(dt):
    return dt.isoformat().replace("+00:00", "Z")


def env_for(tmp_path, **extra):
    env = {k: v for k, v in os.environ.items()
           if k not in ("FA_TAKEOVER_DIR", "XDG_STATE_HOME",
                        "ANTHROPIC_AUTH_TOKEN", "ANTHROPIC_API_KEY")}  # never leak the real key
    env.update(HOME=str(tmp_path / "home"), FA_TAKEOVER_DIR=str(tmp_path / "takeovers"),
               FA_HOLD_SPAWN="0", FA_KEY_IDENTITY="0")
    env.update(extra)
    return env


def run_hook(tmp_path, stdin, hook=None, *args, **env_extra):
    (tmp_path / "home").mkdir(exist_ok=True)
    return subprocess.run([sys.executable, str(hook or HOOK), *args], input=stdin,
                          capture_output=True, text=True, env=env_for(tmp_path, **env_extra),
                          timeout=30)


def payload(sid=SID, to=SUCC, message="please stand down", tool="SendMessage"):
    return json.dumps({"session_id": sid, "hook_event_name": "PostToolUse",
                       "tool_name": tool, "tool_input": {"to": to, "message": message}})


sys.path.insert(0, str(REPO / "bin"))
import fa_lineage as fl  # noqa: E402


def jlineage(tmp_path):
    """A lineage journal whose members are SID (source, wall) and SUCC (launched driver)."""
    root = tmp_path / "takeovers"
    now = _iso(datetime.now(timezone.utc))
    fl.append(root, SID, {"kind": "wall", "sid": SID, "key_hint": "AAAA", "tk": "tk-1",
                          "line": 1, "uuid": "w-1", "ts": now})
    fl.append(root, SID, {"kind": "launch", "tk": "tk-1", "successor": SUCC,
                          "route": "r", "ts": now})
    return root


def msgs(root):
    return [e for e in fl.read(root, SID) if e.get("kind") == "messaged"]


def silent(r):
    assert r.returncode == 0, r.stderr
    assert r.stdout.strip() == "", r.stdout


def test_journals_member_to_member_message(tmp_path):
    root = jlineage(tmp_path)
    silent(run_hook(tmp_path, payload()))
    hit = msgs(root)
    assert len(hit) == 1, hit
    assert hit[0]["from"] == SID and hit[0]["to"] == SUCC
    assert hit[0]["excerpt"] == "please stand down"
    # QC 0.93.0 finding 2: a journaled stand-down MESSAGE must never move the driver role —
    # the fold moves only on launch/recovered, whatever the message says (a message TO the
    # source must not hand the role back)
    fl.append(root, SID, {"kind": "messaged", "from": SUCC, "to": SID, "excerpt": "take it back"})
    assert fl.driver(fl.read(root, SID)) == SUCC


def test_unresolvable_recipient_is_silent(tmp_path):
    root = jlineage(tmp_path)
    silent(run_hook(tmp_path, payload(to="some-agent-name")))
    assert msgs(root) == []


def test_non_member_sender_is_silent(tmp_path):
    root = jlineage(tmp_path)
    silent(run_hook(tmp_path, payload(sid=OUTSIDER)))
    assert msgs(root) == []


def test_wrong_tool_is_silent(tmp_path):
    root = jlineage(tmp_path)
    silent(run_hook(tmp_path, payload(tool="Bash")))
    assert msgs(root) == []


def test_garbage_stdin_is_silent(tmp_path):
    root = jlineage(tmp_path)
    silent(run_hook(tmp_path, "not json at all"))
    assert msgs(root) == []


def test_huge_message_is_truncated_not_fatal(tmp_path):
    """A 10 kB message must not raise (append's MAX_LINE_BYTES guard) — excerpt capped at 80."""
    root = jlineage(tmp_path)
    silent(run_hook(tmp_path, payload(message="x" * 10_000)))
    hit = msgs(root)
    assert len(hit) == 1 and hit[0]["excerpt"] == "x" * 80
    line = (root / "lineage" / f"{SID}.jsonl").read_text().splitlines()[-1]
    assert len(line.encode()) < 4000


def test_help_runs_nothing_and_bogus_exits_2(tmp_path):
    root = jlineage(tmp_path)
    r = run_hook(tmp_path, payload(), None, "--help")
    assert r.returncode == 0 and "lineage-message-log" in r.stdout
    assert msgs(root) == []
    bad = run_hook(tmp_path, payload(), None, "--bogus")
    assert bad.returncode == 2 and "usage" in bad.stderr.lower()
    assert msgs(root) == []


def test_registered_in_hooks_json():
    hooks = json.loads((REPO / "hooks" / "hooks.json").read_text())["hooks"]["PostToolUse"]
    cmds = [(h["command"], h.get("timeout")) for m in hooks for h in m["hooks"]]
    hit = [(c, t) for c, t in cmds if "hooks/lineage-message-log.py" in c]
    assert len(hit) == 1, cmds
    assert hit[0][1] is not None and hit[0][1] <= 5


def test_not_registered_in_portable():
    """Host-only takeover feature (imports bin/): the file ships per the pinned hooks/*.py set,
    but portable's hooks.json must not register it."""
    ph = (REPO / "portable" / "hooks" / "hooks.json").read_text()
    assert (REPO / "portable" / "hooks" / "lineage-message-log.py").is_file()
    assert "lineage-message-log" not in ph


def test_fa_door_seam_delivers(tmp_path):
    """The EXACT spawn hooks.json builds — sh fa-door --hook <script> — with a real payload."""
    root = jlineage(tmp_path)
    t0 = time.monotonic()
    r = subprocess.run(["sh", str(FA_DOOR), "--hook", str(HOOK)], input=payload(),
                       capture_output=True, text=True, env=env_for(tmp_path), timeout=30)
    elapsed = time.monotonic() - t0
    assert r.returncode == 0, r.stderr
    # fa-door's own contract: on empty hook output it prints a once-per-session all-clear
    # line to STDOUT. The HOOK's contract is silence — tolerate the door line only.
    assert r.stdout.strip() == "" or "all clear" in r.stdout, r.stdout
    assert len(msgs(root)) == 1
    assert elapsed < 5.0, f"seam took {elapsed:.1f}s (registration timeout is 5 s)"
