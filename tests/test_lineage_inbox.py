"""Tests for Task 6 (delta delivery to a live successor) and Task 7 (inbox hooks).

Delta: built from the source transcript's records after manifest line_count; delivered to
<root>/inbox/<sid>/<delta_id>.md when it fits the successor's window; too big -> superseded +
force-launch. The ack watcher (takeover-hold.py --await-ack) force-launches S2 on no ack.
Every test uses tmp_path roots (FA_TAKEOVER_DIR / HOME); nothing opens a window or touches the
live root.

Run: pytest tests/test_lineage_inbox.py -q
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
th = _load("takeover_hold", REPO / "bin" / "takeover-hold.py")

FIX = REPO / "tests" / "fixtures" / "transcripts"
T0 = datetime(2026, 12, 7, 12, 0, tzinfo=timezone.utc)
SID = "aaaaaaaa-1111-2222-3333-444444444444"
SUCC = "bbbbbbbb-5555-6666-7777-888888888888"


def iso(dt):
    return dt.isoformat(timespec="seconds").replace("+00:00", "Z")


def make_package(root_dir, *, line_count=None, window_tokens=None):
    root = root_dir / "takeovers"
    route = fa_capture.resolve_takeover_route(None)
    pkg = fa_capture.build_package(
        str(FIX / "budget_wall.jsonl"), cwd="/tmp", dest_route=route.alias,
        dest_window_tokens=route.window_tokens,
        base_overhead_tokens=fa_capture.DEFAULT_BASE_OVERHEAD_TOKENS,
        reason="budget wall test", scanner=None, mode="continue")
    fa_capture.write_package(pkg, root)
    if line_count is not None or window_tokens is not None:
        mp = root / pkg.takeover_id / "manifest.json"
        m = json.loads(mp.read_text())
        if line_count is not None:
            m["source"]["line_count"] = line_count
        if window_tokens is not None:
            m["dest"]["window_tokens"] = window_tokens
        mp.write_text(json.dumps(m))
    return pkg, root


def auto_env(tmp_path, monkeypatch, sink, *, spawn="0", ledger=None):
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


def session_file(tmp_path, sid, pid):
    d = tmp_path / ".claude" / "sessions"
    d.mkdir(parents=True, exist_ok=True)
    (d / f"{pid}.json").write_text(json.dumps({"pid": pid, "sessionId": sid, "name": "t"}))


def jwall(root, lineage, sid, tk="tk-1"):
    return fl.append(root, lineage, {"kind": "wall", "sid": sid, "key_hint": "YxHg",
                                     "tk": tk, "line": 1, "uuid": None, "ts": iso(T0)})


def jlaunch(root, lineage, tk, succ):
    return fl.append(root, lineage, {"kind": "launch", "tk": tk, "successor": succ,
                                     "route": "r", "ts": iso(T0)})


def clock_from(t0=T0):
    box = [t0]
    return lambda: box[0], (lambda s: box.__setitem__(0, box[0] + timedelta(seconds=s))), box


# --- build_delta / fits ---------------------------------------------------------------


def test_delta_contains_only_records_after_line_count(tmp_path):
    tr = tmp_path / "src.jsonl"
    recs = []
    for i in range(1, 7):
        role = "user" if i % 2 else "assistant"
        recs.append({"type": role, "sessionId": SID, "timestamp": iso(T0),
                     "message": {"role": role, "content": [{"type": "text", "text": f"line-{i}"}]}})
    tr.write_text("".join(json.dumps(r) + "\n" for r in recs))
    manifest = {"source": {"session_id": SID, "transcript_path": str(tr), "line_count": 3}}
    md, tokens = fl.build_delta(manifest)
    assert "line-4" in md and "line-6" in md
    assert "line-1" not in md and "line-3" not in md
    assert tokens == fa_capture.estimate_tokens(md) and tokens > 0


def test_fits_margin():
    assert fl.fits(100, 1000, 100)                       # 100 <= (1000-100)*0.85
    assert not fl.fits(800, 1000, 100)                   # 800 > 765
    assert fl.fits(0, 0, 0)                              # an empty delta fits trivially;
    # cmd_auto guards `window > 0` before calling fits, so a zero window never delivers


# --- cmd_auto deliver branch -----------------------------------------------------------


def test_small_delta_delivered_not_launched(tmp_path, monkeypatch):
    pkg, root = make_package(tmp_path)
    sid = pkg.manifest["source"]["session_id"]
    lineage = pkg.manifest.get("lineage_root") or sid
    jwall(root, lineage, sid)
    jlaunch(root, lineage, pkg.takeover_id, SUCC)
    session_file(tmp_path, SUCC, os.getpid())           # live driver
    sink = tmp_path / "sink.jsonl"
    auto_env(tmp_path, monkeypatch, sink, ledger=tmp_path / "no-ledger")
    assert ft.main(["auto", pkg.takeover_id]) == 0
    kinds = [e["kind"] for e in fl.read(root, lineage)]
    assert kinds == ["wall", "launch", "delta"], kinds  # delivered, NOT launched again
    d = next(e for e in fl.read(root, lineage) if e["kind"] == "delta")
    assert d["to"] == SUCC and d["delta_id"] and d["tokens"] >= 0
    inbox = root / "inbox" / SUCC
    files = list(inbox.glob("*.md"))
    assert len(files) == 1 and files[0].stem == d["delta_id"]
    assert files[0].read_text().startswith("## Delta from source")


def test_delta_too_big_launches_s2(tmp_path, monkeypatch):
    pkg, root = make_package(tmp_path, window_tokens=1)   # window far too small to fit
    sid = pkg.manifest["source"]["session_id"]
    lineage = pkg.manifest.get("lineage_root") or sid
    jwall(root, lineage, sid)
    jlaunch(root, lineage, pkg.takeover_id, SUCC)
    session_file(tmp_path, SUCC, os.getpid())
    sink = tmp_path / "sink.jsonl"
    auto_env(tmp_path, monkeypatch, sink, ledger=tmp_path / "no-ledger")
    assert ft.main(["auto", pkg.takeover_id]) == 0
    evs = fl.read(root, lineage)
    kinds = [e["kind"] for e in evs]
    assert "superseded" in kinds and kinds[-1] == "launch", kinds   # S2 force-launched
    sup = next(e for e in evs if e["kind"] == "superseded")
    assert sup["sid"] == SUCC and sup["by"] == "pending"
    assert not (root / "inbox" / SUCC).exists() or not list((root / "inbox" / SUCC).glob("*.md"))


# --- the ack watcher (takeover-hold.py --await-ack) ------------------------------------


def test_no_ack_launches_s2(tmp_path, monkeypatch):
    """No ack within FA_DELTA_ACK_S -> superseded{to, by:"pending"} + auto <newest tk>
    --released --force-launch (S2). Injected clock; no real sleeps."""
    root = tmp_path / "takeovers"
    jwall(root, "L", "sessA", tk="tk-1")
    jlaunch(root, "L", "tk-1", SUCC)
    fl.append(root, "L", {"kind": "delta", "to": SUCC, "delta_id": "d1",
                          "path": "/x", "tokens": 10, "ts": iso(T0)})
    monkeypatch.setenv("FA_DELTA_ACK_S", "60")   # two 30 s polls, then timeout
    monkeypatch.setenv("FA_HOLD_POLL_S", "30")
    now, sleep, box = clock_from()
    ran = []
    out = th.run_await_ack(root, "L", "d1", now=now, sleep=sleep,
                           run=lambda argv, **k: ran.append(argv))
    assert out == "timeout"
    evs = fl.read(root, "L")
    sup = next(e for e in evs if e["kind"] == "superseded")
    assert sup["sid"] == SUCC and sup["by"] == "pending"
    assert ran and ran[0][-4:] == ["auto", "tk-1", "--released", "--force-launch"], ran


def test_ack_stops_the_wait(tmp_path, monkeypatch):
    root = tmp_path / "takeovers"
    jwall(root, "L", "sessA", tk="tk-1")
    fl.append(root, "L", {"kind": "delta", "to": SUCC, "delta_id": "d1",
                          "path": "/x", "tokens": 10, "ts": iso(T0)})
    monkeypatch.setenv("FA_DELTA_ACK_S", "3600")
    now, sleep, box = clock_from()
    polls = [0]

    def sleep_then_ack(s):
        polls[0] += 1
        sleep(s)
        if polls[0] == 2:
            fl.append(root, "L", {"kind": "ack", "sid": SUCC, "delta_id": "d1"})

    ran = []
    out = th.run_await_ack(root, "L", "d1", now=now, sleep=sleep_then_ack,
                           run=lambda argv, **k: ran.append(argv))
    assert out == "acked"
    assert ran == []                                   # no S2 when the ack landed
    assert not any(e["kind"] == "superseded" for e in fl.read(root, "L"))


def test_await_ack_mode_help_and_exit(tmp_path):
    exe = [sys.executable, str(REPO / "bin" / "takeover-hold.py")]
    env = {"PATH": "/usr/bin:/bin", "HOME": str(tmp_path),
           "FA_TAKEOVER_DIR": str(tmp_path / "takeovers")}
    r = subprocess.run(exe + ["--help"], capture_output=True, text=True, env=env)
    assert r.returncode == 0 and "--await-ack" in r.stdout
    r = subprocess.run(exe + ["--await-ack", "L"], capture_output=True, text=True, env=env)
    assert r.returncode == 2 and "usage" in r.stderr.lower()
    r = subprocess.run(exe + ["--bogus"], capture_output=True, text=True, env=env)
    assert r.returncode == 2


# --- Task 7: the inbox hooks -----------------------------------------------------------

INBOX_HOOK = REPO / "hooks" / "inbox-notice.py"
STOP_HOOK = REPO / "hooks" / "lineage-stop.py"
SN_HOOK = REPO / "hooks" / "superseded-notice.py"


def hook_env(tmp_path, **extra):
    env = {k: v for k, v in os.environ.items()
           if k not in ("FA_TAKEOVER_DIR", "XDG_STATE_HOME",
                        "ANTHROPIC_AUTH_TOKEN", "ANTHROPIC_API_KEY")}
    env.update(HOME=str(tmp_path), FA_TAKEOVER_DIR=str(tmp_path / "takeovers"))
    env.update(extra)
    return env


def run_hook(hook, tmp_path, payload, *args, **env_extra):
    return subprocess.run([sys.executable, str(hook), *args], input=json.dumps(payload),
                          capture_output=True, text=True, env=hook_env(tmp_path, **env_extra),
                          timeout=30)


def plant_inbox(root, lineage, sid=SUCC, delta_id="d1", body="## Delta from source aaaaaaaa\n\nhello"):
    d = root / "inbox" / sid
    d.mkdir(parents=True, exist_ok=True)
    (d / f"{delta_id}.md").write_text(body)
    fl.append(root, lineage, {"kind": "delta", "to": sid, "delta_id": delta_id,
                              "path": str(d / f"{delta_id}.md"), "tokens": 5, "ts": iso(T0)})
    return root


def test_inbox_hook_silent_without_mail(tmp_path):
    root = tmp_path / "takeovers"
    jwall(root, "L", "sessA")
    r = run_hook(INBOX_HOOK, tmp_path, {"session_id": SUCC, "hook_event_name": "PostToolUse"})
    assert r.returncode == 0 and r.stdout.strip() == "", (r.returncode, r.stdout)


def test_inbox_hook_emits_additional_context_json_and_acks(tmp_path):
    root = tmp_path / "takeovers"
    jwall(root, "L", "sessA")
    jlaunch(root, "L", "tk-1", SUCC)
    plant_inbox(root, "L")
    r = run_hook(INBOX_HOOK, tmp_path, {"session_id": SUCC, "hook_event_name": "PostToolUse"})
    assert r.returncode == 0, r.stderr
    out = json.loads(r.stdout)
    assert out["hookSpecificOutput"]["hookEventName"] == "PostToolUse"
    assert "hello" in out["hookSpecificOutput"]["additionalContext"]
    evs = fl.read(root, "L")
    assert any(e["kind"] == "ack" and e["delta_id"] == "d1" and e["sid"] == SUCC for e in evs)
    assert not list((root / "inbox" / SUCC).glob("*.md"))          # moved to done/
    assert (root / "inbox" / SUCC / "done" / "d1.md").is_file()


def test_inbox_hook_help_and_bad_flag(tmp_path):
    r = run_hook(INBOX_HOOK, tmp_path, {"session_id": SUCC}, "--help")
    assert r.returncode == 0 and "inbox-notice" in r.stdout
    r = run_hook(INBOX_HOOK, tmp_path, {"session_id": SUCC}, "--bogus")
    assert r.returncode == 2 and "usage" in r.stderr.lower()


def test_stop_hook_blocks_once_then_caps(tmp_path):
    root = tmp_path / "takeovers"
    jwall(root, "L", "sessA")
    jlaunch(root, "L", "tk-1", SUCC)          # SUCC is a lineage successor
    r = run_hook(STOP_HOOK, tmp_path, {"session_id": SUCC, "hook_event_name": "Stop"})
    assert r.returncode == 0, r.stderr
    out = json.loads(r.stdout)
    assert out["decision"] == "block"
    assert "run_in_background" in out["reason"] and "inbox" in out["reason"]
    assert (root / ".stop-nudged" / SUCC).is_file()
    r2 = run_hook(STOP_HOOK, tmp_path, {"session_id": SUCC, "hook_event_name": "Stop"})
    assert r2.returncode == 0 and r2.stdout.strip() == "", r2.stdout   # capped: once per 10 min


def test_stop_hook_silent_for_non_member(tmp_path):
    root = tmp_path / "takeovers"
    jwall(root, "L", "sessA")
    r = run_hook(STOP_HOOK, tmp_path, {"session_id": "cccccccc-0000-0000-0000-000000000000",
                                       "hook_event_name": "Stop"})
    assert r.returncode == 0 and r.stdout.strip() == ""


def test_stop_hook_silent_when_armed_pid_alive(tmp_path):
    root = tmp_path / "takeovers"
    jwall(root, "L", "sessA")
    jlaunch(root, "L", "tk-1", SUCC)
    armed = root / "inbox" / SUCC
    armed.mkdir(parents=True, exist_ok=True)
    (armed / ".armed").write_text(f"{os.getpid()}\n")
    r = run_hook(STOP_HOOK, tmp_path, {"session_id": SUCC, "hook_event_name": "Stop"})
    assert r.returncode == 0 and r.stdout.strip() == ""


def test_userpromptsubmit_drains_inbox(tmp_path):
    root = tmp_path / "takeovers"
    jwall(root, "L", "sessA")
    jlaunch(root, "L", "tk-1", SUCC)
    plant_inbox(root, "L")
    r = run_hook(SN_HOOK, tmp_path, {"session_id": SUCC, "hook_event_name": "UserPromptSubmit",
                                     "prompt": "x"})
    assert r.returncode == 0, r.stderr
    out = json.loads(r.stdout)
    assert "hello" in out["hookSpecificOutput"]["additionalContext"]
    assert any(e["kind"] == "ack" and e["delta_id"] == "d1" for e in fl.read(root, "L"))
    assert not list((root / "inbox" / SUCC).glob("*.md"))


def test_hooks_json_registers_both():
    doc = json.loads((REPO / "hooks" / "hooks.json").read_text())
    pt = [h for m in doc["hooks"]["PostToolUse"] if m.get("matcher") == ""
          for h in m["hooks"]]
    assert any("inbox-notice.py" in h["command"] for h in pt), pt
    st = [h for m in doc["hooks"]["Stop"] for h in m["hooks"]]
    assert any("lineage-stop.py" in h["command"] for h in st), st
    assert INBOX_HOOK.is_file() and STOP_HOOK.is_file()
