"""0.77.0 Task 6: paid successor launch + hold by the gateway's wall verdict.

keyswitch 0.3.0 writes {verdict, wall, key, route, headroom_usd} into the manifest's
`keyswitch` block (Task 5). `fa-takeover auto` then: verdict=switch -> no hold, a PAID
successor (`<gateway-cli> agent claude --resume <sid> --fork-session`) from the source cwd, or a
fresh session reading handoff.md when the source context is huge; otherwise the hold
follows the wall verdict (real -> none, premature -> hold, unknown -> today's evidence).
Every window goes through FA_NOTIFY_SINK; nothing opens, nothing touches live state.

Run: pytest tests/test_takeover_paid.py -q
"""
import shlex
import json
import os
import shutil
import subprocess
import sys
import uuid
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent))
import test_takeover_hold as H  # noqa: E402  (fixtures: package, env, ledger, journal)

ft, fl = H.ft, H.fl


def _paid_pkg(tmp_path, monkeypatch, *, verdict="switch", wall="real", key: "str | None" = "Joyia-Code3",
              launch=None, others=False):
    pkg, root = H.make_package(tmp_path)
    sid = pkg.manifest["source"]["session_id"]
    lineage = pkg.manifest.get("lineage_root") or sid
    H.wall(root, lineage, sid, pkg.takeover_id, hint="YxHg", ts=H.iso(H.T0))
    mpath = root / pkg.takeover_id / "manifest.json"
    m = json.loads(mpath.read_text())
    m["keyswitch"] = {"verdict": verdict, "wall": wall, "key": key, "route": "joyia",
                      "headroom_usd": 27.5 if key else None}
    m["launch"] = launch or {"profile": None, "via": None}
    mpath.write_text(json.dumps(m))
    entries = {sid: [H.ledger_line(sid, 5.0)]}
    if others:
        entries["sess-live"] = [H.ledger_line("sess-live", 9.0)]
    led = H.write_ledger(tmp_path / "led", entries)
    sink = tmp_path / "sink.jsonl"
    H.auto_env(tmp_path, monkeypatch, sink, ledger=led)
    monkeypatch.delenv("FA_PAID_RESUME_MAX_CTX", raising=False)
    return pkg, root, sid, lineage, sink


def _windows(sink):
    return H.window_records(sink)


def test_switch_resume_argv_has_fork_session(tmp_path, monkeypatch):
    pkg, root, sid, lineage, sink = _paid_pkg(tmp_path, monkeypatch)
    assert ft.main(["auto", pkg.takeover_id]) == 0
    (w,) = _windows(sink)
    argv = w["argv"]
    assert argv[:6] == ["joyia", "agent", "claude", "--resume", sid, "--fork-session"]
    assert argv[6] == "--session-id" and uuid.UUID(argv[7]) and len(argv) == 8
    assert w["cwd"] == os.path.realpath("/tmp")     # K5a: the cwd is realpath'd on the kit route; the gateway CLI resolves the folder's key link from it
    launch = [e for e in fl.read(root, lineage) if e["kind"] == "launch"][-1]
    assert launch["route"] == "paid:Joyia-Code3" and launch["successor"] == argv[7]
    rec = json.loads((root / pkg.takeover_id / "launch.json").read_text())
    assert rec["route"] == "paid:Joyia-Code3" and rec["window"] == "terminal"


def test_profile_marker_relaunches_through_claude_projects(tmp_path, monkeypatch):
    pkg, root, sid, lineage, sink = _paid_pkg(tmp_path, monkeypatch,
                                              launch={"profile": "deep", "via": None})
    assert ft.main(["auto", pkg.takeover_id]) == 0
    argv = _windows(sink)[0]["argv"]
    assert argv[:11] == ["claude-projects", "/tmp", "--profile", "deep", "--via", "joyia",
                         "--exec", "--", "--resume", sid, "--fork-session"]
    assert argv[11] == "--session-id" and len(argv) == 13


def test_switch_huge_ctx_launches_fresh_with_handoff(tmp_path, monkeypatch):
    pkg, root, sid, lineage, sink = _paid_pkg(tmp_path, monkeypatch)
    proj = tmp_path / ".claude" / "projects" / "-tmp"
    proj.mkdir(parents=True)
    (proj / f"{sid}.jsonl").write_text(json.dumps(
        {"type": "user", "message": {"role": "user", "content": "x" * 4000}}) + "\n")
    monkeypatch.setenv("FA_PAID_RESUME_MAX_CTX", "100")
    ks = tmp_path / "bin" / "joyia-keyswitch"
    ks.parent.mkdir()
    ks.write_text("#!/bin/sh\n")
    ks.chmod(0o755)
    monkeypatch.setenv("FA_TAKEOVER_KEYSWITCH", str(ks))
    assert ft.main(["auto", pkg.takeover_id]) == 0
    argv = _windows(sink)[0]["argv"]
    # `joyia agent claude <prompt>` is refused by joyia (positional = unknown command, and
    # -p means headless print mode), so the fresh path execs keyswitch's own claude launcher.
    assert argv[:3] == [str(ks), "launch", "--"] and "--resume" not in argv
    assert str(root / pkg.takeover_id / "handoff.md") in argv[3]
    assert argv[4:] == ["--session-id", argv[5]] and len(argv) == 6


def test_switch_huge_ctx_without_keyswitch_refuses_loudly(tmp_path, monkeypatch, capsys):
    pkg, root, sid, lineage, sink = _paid_pkg(tmp_path, monkeypatch)
    proj = tmp_path / ".claude" / "projects" / "-tmp"
    proj.mkdir(parents=True)
    (proj / f"{sid}.jsonl").write_text(json.dumps(
        {"type": "user", "message": {"role": "user", "content": "x" * 4000}}) + "\n")
    monkeypatch.setenv("FA_PAID_RESUME_MAX_CTX", "100")
    monkeypatch.setenv("FA_TAKEOVER_KEYSWITCH", str(tmp_path / "nope" / "joyia-keyswitch"))
    assert ft.main(["auto", pkg.takeover_id]) != 0
    assert "FA_TAKEOVER_KEYSWITCH" in capsys.readouterr().err
    assert _windows(sink) == []
    assert not (root / ".launched" / sid).exists(), "a refused launch releases its claim"


def test_invalid_max_ctx_aborts_loudly(tmp_path, monkeypatch, capsys):
    pkg, root, sid, lineage, sink = _paid_pkg(tmp_path, monkeypatch)
    monkeypatch.setenv("FA_PAID_RESUME_MAX_CTX", "lots")
    assert ft.main(["auto", pkg.takeover_id]) != 0
    assert "FA_PAID_RESUME_MAX_CTX" in capsys.readouterr().err
    assert _windows(sink) == []
    assert not (root / ".launched" / sid).exists(), "a refused launch releases its claim"


def test_switch_skips_hold(tmp_path, monkeypatch):
    pkg, root, sid, lineage, sink = _paid_pkg(tmp_path, monkeypatch, wall="premature",
                                              others=True)
    assert ft.main(["auto", pkg.takeover_id]) == 0
    assert [e["kind"] for e in fl.read(root, lineage)] == ["wall", "launch"]
    assert _windows(sink)[0]["argv"][0] == "joyia"


def test_real_wall_free_path_no_hold(tmp_path, monkeypatch):
    pkg, root, sid, lineage, sink = _paid_pkg(tmp_path, monkeypatch, verdict="handover",
                                              wall="real", key=None, others=True)
    assert ft.main(["auto", pkg.takeover_id]) == 0     # same-key evidence overridden: real
    argv = _windows(sink)[0]["argv"]
    assert argv[0] == str(tmp_path / "stub-launcher")  # today's free-lane launcher
    assert [e["kind"] for e in fl.read(root, lineage)] == ["wall", "launch"]


def test_premature_single_key_holds(tmp_path, monkeypatch):
    pkg, root, sid, lineage, sink = _paid_pkg(tmp_path, monkeypatch, verdict="handover",
                                              wall="premature", key=None, others=False)
    assert ft.main(["auto", pkg.takeover_id]) == ft.fa_lineage.EXIT_HELD
    assert [e["kind"] for e in fl.read(root, lineage)] == ["wall", "held"]
    assert _windows(sink) == []


@pytest.mark.parametrize("others,expect", [(False, 0), (True, 7)])
def test_unknown_keeps_same_key_evidence(tmp_path, monkeypatch, others, expect):
    pkg, root, sid, lineage, sink = _paid_pkg(tmp_path, monkeypatch, verdict="handover",
                                              wall="unknown", key=None, others=others)
    assert ft.main(["auto", pkg.takeover_id]) == expect


def test_recovered_source_never_launches_paid(tmp_path, monkeypatch):
    pkg, root, sid, lineage, sink = _paid_pkg(tmp_path, monkeypatch)
    monkeypatch.setattr(ft, "_source_recovered_after_wall", lambda _tp: True)
    assert ft.main(["auto", pkg.takeover_id]) != 0
    assert _windows(sink) == []
    assert json.loads((root / pkg.takeover_id / "launch.json").read_text())["outcome"] \
        == "SOURCE_RECOVERED"


def test_live_driver_gate_still_refuses_paid(tmp_path, monkeypatch):
    """The one-driver gate stays in front of the paid launch (--released never skips it)."""
    pkg, root, sid, lineage, sink = _paid_pkg(tmp_path, monkeypatch)
    monkeypatch.setattr(ft, "_gate", lambda r, m: (lineage, [], "deliver", "drv-live-1234"))
    assert ft.main(["auto", pkg.takeover_id, "--released"]) != 0
    assert _windows(sink) == []


# --- Herdr (user 2026-12-10): a source that ran in a Herdr tab gets its successor in a new tab
# of the SAME space — paid and free alike, through the one window path.

def _with_herdr(root, pkg, space="spTEST1"):
    mpath = root / pkg.takeover_id / "manifest.json"
    m = json.loads(mpath.read_text())
    m["herdr"] = {"space": space}
    mpath.write_text(json.dumps(m))


def _hc_stub(tmp_path, monkeypatch, *, herdr_env=False, run_fails=False):
    """K5a: the kit verifies the Herdr id via `hc get <id> --json` and opens the tab via
    `hc run …`; the stub answers `get` with a live space (and fails `run` on demand)."""
    body = ('#!/bin/sh\nif [ "$1" = "get" ]; then\n'
            '  printf \'%s\\n\' \'{"state":"live","labels":{"herdr.space":"spTEST1"}}\'\n'
            '  exit 0\nfi\n')
    body += "exit 1\n" if run_fails else "echo tb123\nexit 0\n"
    stub = tmp_path / "hc"
    stub.write_text(body)
    stub.chmod(0o755)
    monkeypatch.setenv("FA_HC_BIN", str(stub))
    if herdr_env:
        monkeypatch.setenv("SPAWN_HC_BIN", str(stub))
        monkeypatch.setenv("HC_TERMINAL_ID", "t1")
        monkeypatch.delenv("CLAUDE_CODE_ENTRYPOINT", raising=False)
    else:
        monkeypatch.delenv("HC_TERMINAL_ID", raising=False)
        monkeypatch.delenv("SPAWN_HC_BIN", raising=False)
        monkeypatch.delenv("CLAUDE_CODE_ENTRYPOINT", raising=False)
    return str(stub)


def _kit_lines(sink):
    if not Path(sink).exists():
        return []
    return [json.loads(ln) for ln in Path(sink).read_text().splitlines()
            if ln.strip() and '"surface"' in ln]


@pytest.mark.parametrize("verdict,space", [("switch", "spTEST1"), ("handover", "free")])
def test_herdr_source_opens_a_herdr_tab(tmp_path, monkeypatch, verdict, space):
    pkg, root, sid, lineage, sink = _paid_pkg(tmp_path, monkeypatch, verdict=verdict,
                                              key="Joyia-Code3" if verdict == "switch" else None)
    _with_herdr(root, pkg)
    _hc_stub(tmp_path, monkeypatch, herdr_env=True)
    assert ft.main(["auto", pkg.takeover_id]) == 0
    (k,) = _kit_lines(sink)                       # K5a: one spawn-kit sink line, surface herdr
    assert k["surface"] == "herdr"
    cmd = k["command"]
    toks = shlex.split(cmd)                       # the kit shell-quotes label values
    # the space routing (route 1 phase 2): a PAID takeover inherits the source's space; a FREE
    # takeover (the handover verdict rides the free path) opens in the `free` space instead.
    assert "run" in toks and f"herdr.space={space}" in toks and any(x.startswith("herdr.tab=tb") for x in toks)
    assert "/bin/zsh -lic" in cmd
    (w,) = _windows(sink)
    assert w["argv"][0] in cmd                    # the successor command runs inside the tab


def test_no_herdr_keeps_terminal_window(tmp_path, monkeypatch):
    pkg, root, sid, lineage, sink = _paid_pkg(tmp_path, monkeypatch)
    _hc_stub(tmp_path, monkeypatch)               # no live Herdr id in the env
    assert ft.main(["auto", pkg.takeover_id]) == 0
    (k,) = _kit_lines(sink)
    assert k["surface"] == "terminal"
    assert "herdr" not in _windows(sink)[0]


def test_hc_failure_falls_back_to_terminal(tmp_path, monkeypatch, capsys):
    """K5a: the kit itself falls back herdr -> terminal (FELL_BACK herdr terminal hc-run-failed)
    and fa-takeover surfaces that line. Under a sink the kit runs no `hc`, so this test runs
    the REAL route with a failing stub `hc` and a recording stub `osascript` on PATH."""
    hc = _hc_stub(tmp_path, monkeypatch, herdr_env=True, run_fails=True)
    drivers = tmp_path / "drivers"
    drivers.mkdir()
    rec = tmp_path / "osascript.log"
    osa = drivers / "osascript"
    osa.write_text('#!/bin/sh\nprintf "%s\\n" "$*" >> "' + str(rec) + '"\necho "tab 1 of window id 4242"\n')
    osa.chmod(0o755)
    monkeypatch.setenv("PATH", f"{drivers}:{os.environ['PATH']}")
    monkeypatch.delenv("FA_NOTIFY_SINK", raising=False)
    monkeypatch.delenv("SPAWN_SINK", raising=False)
    (tmp_path / "cfg").mkdir()
    monkeypatch.setenv("CLAUDE_CONFIG_DIR", str(tmp_path / "cfg"))
    ft._open_terminal_window(["joyia", "agent", "claude"], window_title="t", cwd="/tmp",
                             herdr_space="spTEST1", hc_bin=hc)
    assert "FELL_BACK herdr terminal" in capsys.readouterr().err
    assert rec.exists() and "do script" in rec.read_text()     # the Terminal route ran (stubbed)


# --- M2/M3 QC (GLM 5.3, 2026-12-10)

def test_hc_success_opens_no_terminal_window(tmp_path, monkeypatch):
    """Row 20: a Herdr tab that opened must be the ONLY window (two windows = two drivers)."""
    sink = tmp_path / "sink.jsonl"
    hc = _hc_stub(tmp_path, monkeypatch, herdr_env=True)
    monkeypatch.setenv("FA_NOTIFY_SINK", str(sink))
    (tmp_path / "cfg").mkdir()
    monkeypatch.setenv("CLAUDE_CONFIG_DIR", str(tmp_path / "cfg"))
    ft._open_terminal_window(["joyia", "agent", "claude"], window_title="t", cwd="/tmp",
                             herdr_space="spTEST1", hc_bin=hc)
    kit = _kit_lines(sink)
    assert len(kit) == 1 and kit[0]["surface"] == "herdr"   # exactly one open, in the tab
    assert "herdr.space=spTEST1" in shlex.split(kit[0]["command"])
    assert os.path.realpath("/tmp") in kit[0]["command"] and "joyia" in kit[0]["command"]


@pytest.mark.parametrize("ctx,fresh", [(100, False), (101, True)])
def test_resume_threshold_is_strictly_greater(tmp_path, monkeypatch, ctx, fresh):
    """Row 10: ctx == FA_PAID_RESUME_MAX_CTX still resumes; one token more starts fresh."""
    pkg, root, sid, lineage, sink = _paid_pkg(tmp_path, monkeypatch)
    monkeypatch.setenv("FA_PAID_RESUME_MAX_CTX", "100")
    monkeypatch.setattr(ft.fa_lineage, "successor_ctx_tokens", lambda _sid: ctx)
    assert ft.main(["auto", pkg.takeover_id]) == 0
    argv = _windows(sink)[0]["argv"]
    assert ("--resume" not in argv) is fresh
    assert argv[-2] == "--session-id"


def test_profile_via_marker_is_passed_through(tmp_path, monkeypatch):
    """Row 9: the recorded launch route (#fa-launch-via) is replayed, not forced to the gateway CLI."""
    pkg, root, sid, lineage, sink = _paid_pkg(tmp_path, monkeypatch,
                                              launch={"profile": "deep", "via": "keyswitch"})
    assert ft.main(["auto", pkg.takeover_id]) == 0
    argv = _windows(sink)[0]["argv"]
    assert argv[argv.index("--via") + 1] == "keyswitch"


def test_fresh_argv_parses_in_the_real_keyswitch(tmp_path, monkeypatch):
    """Spawn seam: the argv _paid_argv builds must pass keyswitch's REAL parser (dry-run,
    spawner-like PATH) with the prompt positional — the argv-shape test alone stayed green
    while joyia refused every launch."""
    real = shutil.which("joyia-keyswitch") or os.path.expanduser("~/.local/bin/joyia-keyswitch")
    if not os.access(real, os.X_OK):
        pytest.skip("joyia-keyswitch not installed on this machine")
    pkg, root, sid, lineage, sink = _paid_pkg(tmp_path, monkeypatch)
    proj = tmp_path / ".claude" / "projects" / "-tmp"
    proj.mkdir(parents=True)
    (proj / f"{sid}.jsonl").write_text(json.dumps(
        {"type": "user", "message": {"role": "user", "content": "x" * 4000}}) + "\n")
    monkeypatch.setenv("FA_PAID_RESUME_MAX_CTX", "100")
    monkeypatch.setenv("FA_TAKEOVER_KEYSWITCH", real)
    assert ft.main(["auto", pkg.takeover_id]) == 0
    argv = _windows(sink)[0]["argv"]
    cfg = tmp_path / "kscfg"
    cfg.mkdir()
    env = {"PATH": "/usr/bin:/bin", "HOME": os.environ["HOME"], "KEYSWITCH_CONFIG_DIR": str(cfg)}
    r = subprocess.run([argv[0], argv[1], "--dry-run", *argv[2:]], capture_output=True,
                       text=True, timeout=60, env=env)
    assert r.returncode == 0, r.stderr
    line = [ln for ln in r.stdout.splitlines() if ln.startswith("argv: ")][0]
    assert line.startswith("argv: claude ") and "handoff.md" in line
    assert line.endswith(f"--session-id {argv[5]}")
