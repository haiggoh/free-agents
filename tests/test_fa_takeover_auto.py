"""Tests for `fa-takeover auto` — the deterministic auto successor (R4 plan Task 3, NEW file).

D3/D6: auto launches in a real window (sink-recorded in tests), plan mode dropped for the
AUTO path only; D9: first prompt leads with the source topic (generic <username>-xy titles
never surfaced, no -n at launch); D10/D11: launch.json records requested_route vs
actual_model from the successor transcript's identity marker. One successor per source
session (O_EXCL claim). Opt-out via csl setting or FA_AUTO_TAKEOVER=0.

Run: pytest tests/test_fa_takeover_auto.py -v
"""
import importlib.machinery
import importlib.util
import json
import os
import pytest
import re
import shutil
import subprocess
import sys
import tempfile
import time
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO / "bin"))
FIX = REPO / "tests" / "fixtures" / "transcripts"
# M3 F10: git-init in tests must not read user/system git config
GIT_ENV = {**os.environ, "GIT_CONFIG_GLOBAL": "/dev/null", "GIT_CONFIG_SYSTEM": "/dev/null"}


def _load(name, path):
    loader = importlib.machinery.SourceFileLoader(name, str(path))
    spec = importlib.util.spec_from_file_location(name, path, loader=loader)
    assert spec is not None and spec.loader is not None
    mod = importlib.util.module_from_spec(spec)
    sys.modules[name] = mod
    spec.loader.exec_module(mod)
    return mod


ft = _load("fa_takeover", REPO / "bin" / "fa-takeover")
import fa_capture  # noqa: E402


def make_package(root_dir: Path, *, mode="reconcile", transcript=None):
    """Build + write one package directly (no hook), return (pkg, root)."""
    root = root_dir / "takeovers"
    route = fa_capture.resolve_takeover_route(None)  # first live alias of the order
    tr = str(transcript or FIX / "budget_wall.jsonl")
    pkg = fa_capture.build_package(
        tr, cwd="/tmp", dest_route=route.alias, dest_window_tokens=route.window_tokens,
        base_overhead_tokens=fa_capture.DEFAULT_BASE_OVERHEAD_TOKENS,
        reason="budget wall test", scanner=None, mode=mode)
    fa_capture.write_package(pkg, root)
    return pkg, root


def auto_env(tmp_path, monkeypatch, sink, *, auto: "str | None" = "1", config_dir=None, launcher=None):
    empty_lef = tmp_path / "last-effort-empty.json"
    empty_lef.write_text("{}")
    (tmp_path / "stub_redact_secret.py").write_text(
        (REPO / "tests" / "fixtures" / "stub_redact_secret.py").read_text())
    # 0.87.0: the arm command's watcher path is pinned too — the checkout-root path inside
    # arm_command's output used to ride in the typed launch line (same measurement bug class
    # as the scanner stub above).
    (tmp_path / "fa_lineage.py").write_text((REPO / "bin" / "fa_lineage.py").read_text())
    env = {"HOME": str(tmp_path),
           "FA_TAKEOVER_DIR": str(tmp_path / "takeovers"),
           "FA_NOTIFY_SINK": str(sink),
           "FA_TAKEOVER_DETACHED_VERIFY": "0",
           "FA_TAKEOVER_LAUNCHER": launcher or str(tmp_path / "stub-launcher"),
           # 0.87.0: the scanner stub is COPIED into the sandbox — the checkout-root path
           # used to ride in the typed launch line and made this suite measure the length
           # of the checkout path (the tty guard refused at .wt/ worktrees, passed on main).
           "FA_SECRET_SCANNER": str(tmp_path / "stub_redact_secret.py"),
           # hermetic: never read the worktree's real config/remote-last-effort.local.json
           "LA_LAST_EFFORT_FILE": str(empty_lef)}
    if auto is None:
        monkeypatch.delenv("FA_AUTO_TAKEOVER", raising=False)
    else:
        env["FA_AUTO_TAKEOVER"] = auto
    if config_dir is not None:
        env["FREE_AGENTS_CONFIG_DIR"] = str(config_dir)
    for k, v in env.items():
        monkeypatch.setenv(k, v)
    stub = tmp_path / "stub-launcher"
    stub.write_text("#!/usr/bin/env bash\nexit 0\n")
    stub.chmod(0o755)
    # M3 F11: pin the keyswitch consult to a stub (exit 4 = handover -> proceed), so the
    # hook never depends on whatever key-switch helper is on the real PATH
    ksdir = tmp_path / "stub-ks"
    ksdir.mkdir(exist_ok=True)
    (ksdir / "joyia-keyswitch").write_text("#!/usr/bin/env bash\nexit 4\n")
    (ksdir / "joyia-keyswitch").chmod(0o755)
    env["FA_KEYSWITCH_BIN"] = str(ksdir / "joyia-keyswitch")
    env["FA_LINEAGE_BIN"] = str(tmp_path / "fa_lineage.py")


def window_records(sink: Path):
    if not sink.exists():
        return []
    # K5a: the same sink also receives spawn-kit lines ({"surface": ...}); those are not
    # fa-takeover's own window records
    recs = [json.loads(ln) for ln in sink.read_text().splitlines() if ln.strip()]
    return [r for r in recs if not ("surface" in r and "kind" not in r)]


def win_argv(sink: Path):
    wins = [r for r in window_records(sink) if r.get("kind") == "window"]
    assert len(wins) == 1, f"expected exactly one window record, got {wins}"
    return wins[0]["argv"]


# --- D3/D6: window open through the sink, no plan mode on the auto path ---------

def test_auto_opens_window_through_sink(tmp_path, monkeypatch):
    pkg, root = make_package(tmp_path)
    sink = tmp_path / "sink.jsonl"
    auto_env(tmp_path, monkeypatch, sink)
    assert ft.main(["auto", pkg.takeover_id]) == 0
    argv = win_argv(sink)
    route = pkg.manifest["dest"]["route"]
    assert argv[1] == route  # argv[0] is the (stub) launcher
    assert "--effort" in argv and "--prompt" in argv
    joined = " ".join(argv)
    assert str(root / pkg.takeover_id / "handoff.md") in joined
    assert not any("--permission-mode" in a or a == "plan" for a in argv), argv
    lj = json.loads((root / pkg.takeover_id / "launch.json").read_text())
    assert lj["route"] == route == lj["requested_route"]
    assert lj["window"] == "terminal" and lj["effort"] == "max"
    assert lj["verify"] == "pending" and lj["actual_model"] == "unverified"


def test_auto_handoff_is_continue_mode(tmp_path):
    pkg_c, _ = make_package(tmp_path / "a", mode="continue")
    h = pkg_c.handoff_md
    assert "continue autonomously" in h
    assert "then wait" not in h
    pkg_m, _ = make_package(tmp_path / "b")  # manual default: reconcile-then-WAIT
    assert "WAIT" in pkg_m.handoff_md


def test_standing_rules_match_skill():
    skill = (REPO / "skills" / "free-session-handover" / "SKILL.md").read_text(encoding="utf-8")
    sec = skill.split("## Standing rules template", 1)[1].split("\n## ", 1)[0]
    # the rules are consecutive lines with wrapped continuations: start a rule on ^N. and
    # join its continuation lines, then whitespace-normalize
    rules, cur = [], None
    for ln in sec.splitlines():
        if re.match(r"^\d+\. ", ln):
            if cur is not None:
                rules.append(" ".join(cur.split()))
            cur = ln
        elif cur is not None and ln.strip():
            cur += " " + ln.strip()
    if cur is not None:
        rules.append(" ".join(cur.split()))
    assert len(rules) == 10  # 9 -> 10: rule 10, the delegate SessionStart-ritual skip line (obs 169)
    assert fa_capture.HANDOVER_STANDING_RULES == rules


def test_rule3_resolves_shipping_depth_in_order():
    """User 2026-12-01: adopt a depth the handoff already decided; LA_GH_RELEASE_DENIED caps it at
    the tag; otherwise ask as PLAIN TEXT with a 5-minute background timer (AskUserQuestion's own
    timeout never fires in a focused window — verified with the user) and ship on no answer."""
    r3 = fa_capture.HANDOVER_STANDING_RULES[2]
    for needle in ("handoff states a shipping depth", "LA_GH_RELEASE_DENIED=1", "5-minute",
                   "run_in_background", "never AskUserQuestion", "full loop"):
        assert needle in r3, (needle, r3)


def test_bad_mode_raises(tmp_path):
    import pytest
    with pytest.raises(ValueError, match="mode"):
        make_package(tmp_path / "c", mode="bogus")


# --- one successor per source session; opt-out; invalid env ----------------------

def test_one_successor_per_source_session(tmp_path, monkeypatch):
    pkg, root = make_package(tmp_path)
    sink = tmp_path / "sink.jsonl"
    auto_env(tmp_path, monkeypatch, sink)
    assert ft.main(["auto", pkg.takeover_id]) == 0
    # 0.75.0 Task 6: a second auto delivers a DELTA to the live driver — still one successor
    assert ft.main(["auto", pkg.takeover_id]) == 0
    j = root / "lineage" / f'{pkg.manifest["source"]["session_id"]}.jsonl'
    kinds = [json.loads(ln)["kind"] for ln in j.read_text().splitlines() if ln.strip()]
    assert "delta" in kinds and kinds.count("launch") == 1, kinds
    assert len([r for r in window_records(sink) if r.get("kind") == "window"]) == 1
    assert (root / ".launched" / "sess-bw").exists()


def _rewalled_transcript(tmp_path, *, resumed: bool, at=None) -> Path:
    """sess-bw after its first successor launched: either RESUMED (a real model reply, then a
    new wall) or only RETRIED into the wall (API-error records only). `at` anchors the new
    records; the default (a minute ahead) is after EVERY launch in the test, so a test whose
    later launch must out-date the reply passes a past `at` and backdates the first launch."""
    from datetime import datetime, timedelta, timezone
    t = at or datetime.now(timezone.utc) + timedelta(minutes=1)

    def ts(s):
        return (t + timedelta(seconds=s)).isoformat().replace("+00:00", "Z")
    recs = [json.loads(ln) for ln in (FIX / "budget_wall.jsonl").read_text().splitlines() if ln.strip()]
    user, wall = recs[0], recs[1]

    def reply(uuid, at):
        return {"type": "assistant", "sessionId": "sess-bw", "uuid": uuid, "timestamp": at,
                "message": {"role": "assistant", "model": "claude-opus-5-5",
                            "content": [{"type": "text", "text": "done with step 4"}]}}
    recs.insert(1, reply("a0", "2026-11-19T02:59:59.000Z"))  # real sessions reply BEFORE the first wall
    later = [dict(user, timestamp=ts(0), uuid="u2")]
    if resumed:
        later.append(reply("a2", ts(1)))
    later += [dict(user, timestamp=ts(2), uuid="u3"), dict(wall, timestamp=ts(3), uuid="a3")]
    p = tmp_path / "rewalled.jsonl"
    p.write_text("".join(json.dumps(r) + "\n" for r in recs + later))
    return p


def test_resumed_session_gets_a_new_successor_on_a_new_wall(tmp_path, monkeypatch):
    """2026-12-05: 4cbbcaf1/d9866d2e were resumed on cloud after their first takeover, walled
    again, and the never-expiring claim refused every later takeover."""
    first, root = make_package(tmp_path)
    sink = tmp_path / "sink.jsonl"
    auto_env(tmp_path, monkeypatch, sink)
    # 0.75.0 gate: a new episode launches only once the first successor has ENDED (no registry
    # entry, no startup grace); a LIVE first successor gets a delta instead (test_takeover_gate.py)
    monkeypatch.setattr(ft, "STARTUP_GRACE_S", 0)
    assert ft.main(["auto", first.takeover_id]) == 0
    second, _ = make_package(tmp_path, transcript=_rewalled_transcript(tmp_path, resumed=True))
    assert ft.main(["auto", second.takeover_id]) == 0
    assert len([r for r in window_records(sink) if r.get("kind") == "window"]) == 2
    assert (root / ".launched" / "sess-bw").read_text().strip() == second.takeover_id
    assert ft.main(["auto", second.takeover_id]) == 3  # the new episode is claimed once


def test_a_claim_whose_package_never_recorded_a_launch_is_retired_once_the_session_resumed(tmp_path, monkeypatch):
    """2026-12-24 (waypoint fa-takeover-stale-episode-claim): 748a88f9's claim was held by a package
    that was claimed but never wrote launch.json (SUPERSEDED). _resumed_since had no launch time and
    refused for ever, so every later wall's auto-launch said "already launched … one successor per
    budget-wall episode" (hook.log 00:35Z and 13:15Z). The claim's own mtime is the episode start."""
    first, root = make_package(tmp_path)
    sink = tmp_path / "sink.jsonl"
    auto_env(tmp_path, monkeypatch, sink)
    monkeypatch.setattr(ft, "STARTUP_GRACE_S", 0)
    assert ft.main(["auto", first.takeover_id]) == 0
    (root / first.takeover_id / "launch.json").unlink()          # the planted stale claim
    (root / first.takeover_id / "SUPERSEDED").write_text("")
    old = time.time() - 3600                                       # claimed an hour ago, never launched
    os.utime(root / ".launched" / "sess-bw", (old, old))
    second, _ = make_package(tmp_path, transcript=_rewalled_transcript(tmp_path, resumed=True))
    assert ft.main(["auto", second.takeover_id]) == 0
    assert (root / ".launched" / "sess-bw").read_text().strip() == second.takeover_id


def test_a_never_launched_claim_still_refuses_while_the_session_only_retried(tmp_path, monkeypatch):
    first, root = make_package(tmp_path)
    sink = tmp_path / "sink.jsonl"
    auto_env(tmp_path, monkeypatch, sink)
    monkeypatch.setattr(ft, "STARTUP_GRACE_S", 0)
    assert ft.main(["auto", first.takeover_id]) == 0
    (root / first.takeover_id / "launch.json").unlink()
    second, _ = make_package(tmp_path, transcript=_rewalled_transcript(tmp_path, resumed=False))
    assert ft.main(["auto", second.takeover_id]) == 3          # same episode: still one successor


def test_a_fresh_claim_without_launch_record_is_an_inflight_launch_and_still_refuses(tmp_path, monkeypatch):
    first, root = make_package(tmp_path)
    sink = tmp_path / "sink.jsonl"
    auto_env(tmp_path, monkeypatch, sink)
    monkeypatch.setattr(ft, "STARTUP_GRACE_S", 0)
    assert ft.main(["auto", first.takeover_id]) == 0
    (root / first.takeover_id / "launch.json").unlink()            # claimed seconds ago, no record yet
    second, _ = make_package(tmp_path, transcript=_rewalled_transcript(tmp_path, resumed=True))
    assert ft.main(["auto", second.takeover_id]) == 3


def test_retry_into_the_wall_is_not_a_new_episode(tmp_path, monkeypatch):
    first, _root = make_package(tmp_path)
    sink = tmp_path / "sink.jsonl"
    auto_env(tmp_path, monkeypatch, sink)
    assert ft.main(["auto", first.takeover_id]) == 0
    second, _ = make_package(tmp_path, transcript=_rewalled_transcript(tmp_path, resumed=False))
    assert ft.main(["auto", second.takeover_id]) == 0   # Task 6: delta, not a new episode/launch
    assert len([r for r in window_records(sink) if r.get("kind") == "window"]) == 1


def test_claim_without_prior_launch_record_still_refuses(tmp_path, monkeypatch):
    first, root = make_package(tmp_path)
    sink = tmp_path / "sink.jsonl"
    auto_env(tmp_path, monkeypatch, sink)
    assert ft.main(["auto", first.takeover_id]) == 0
    (root / first.takeover_id / "launch.json").unlink()  # unknown launch time: stay conservative
    for f in (root / "lineage").glob("*.jsonl"):
        f.unlink()          # and NO launch record in the journal: only the claim stands
    second, _ = make_package(tmp_path, transcript=_rewalled_transcript(tmp_path, resumed=True))
    assert ft.main(["auto", second.takeover_id]) == 3      # claim held -> refused


def test_auto_refuses_superseded(tmp_path, monkeypatch, capsys):
    pkg, root = make_package(tmp_path)
    fa_capture.mark_superseded(root, pkg.takeover_id, "tk-newer")
    sink = tmp_path / "sink.jsonl"
    auto_env(tmp_path, monkeypatch, sink)
    assert ft.main(["auto", pkg.takeover_id]) == 3
    assert "tk-newer" in capsys.readouterr().err
    assert window_records(sink) == []


def test_auto_refuses_when_opted_out(tmp_path, monkeypatch, capsys):
    import session_menu_state as sms
    pkg, root = make_package(tmp_path)
    cfg = tmp_path / "cfg"
    assert sms.save_auto_takeover(cfg, False) is None
    sink = tmp_path / "sink.jsonl"
    auto_env(tmp_path, monkeypatch, sink, auto=None, config_dir=cfg)
    assert ft.main(["auto", pkg.takeover_id]) == 3
    err = capsys.readouterr().err
    assert "auto-launch off (csl)" in err and "fa-takeover launch" in err
    assert window_records(sink) == []


def test_invalid_env_aborts_loudly(tmp_path, monkeypatch, capsys):
    pkg, _root = make_package(tmp_path)
    sink = tmp_path / "sink.jsonl"
    auto_env(tmp_path, monkeypatch, sink, auto="yes")
    assert ft.main(["auto", pkg.takeover_id]) == 3
    assert "FA_AUTO_TAKEOVER" in capsys.readouterr().err
    assert window_records(sink) == []


# --- effort resolution: last-launch for the route if recorded, else max -----------

def test_effort_resolution(tmp_path, monkeypatch):
    pkg, root = make_package(tmp_path)
    sink = tmp_path / "sink.jsonl"
    auto_env(tmp_path, monkeypatch, sink)
    assert ft.main(["auto", pkg.takeover_id]) == 0
    lj = json.loads((root / pkg.takeover_id / "launch.json").read_text())
    assert lj["effort"] == "max"  # nothing recorded -> max
    # a recorded last-launch effort for the route wins over max (existing launcher behaviour)
    pkg2, root2 = make_package(tmp_path / "b")
    lef = tmp_path / "last-effort.json"
    lef.write_text(json.dumps({pkg2.manifest["dest"]["route"]: "high"}))
    monkeypatch.setenv("LA_LAST_EFFORT_FILE", str(lef))
    monkeypatch.setenv("FA_TAKEOVER_DIR", str(root2))
    assert ft.main(["auto", pkg2.takeover_id]) == 0
    lj2 = json.loads((root2 / pkg2.takeover_id / "launch.json").read_text())
    assert lj2["effort"] == "high"


# --- the hook notice after an auto launch (D3 end-to-end through the worker) ------

def _hook_env(tmp_path, sink, *, auto="1"):
    ksdir = tmp_path / "stub-ks"  # M3 F11: pin the keyswitch consult (exit 4 = proceed)
    ksdir.mkdir(exist_ok=True)
    (ksdir / "joyia-keyswitch").write_text("#!/usr/bin/env bash\nexit 4\n")
    (ksdir / "joyia-keyswitch").chmod(0o755)
    return {"HOME": str(tmp_path),
            "FA_TAKEOVER_DIR": str(tmp_path / "takeovers"),
            "ANTHROPIC_BASE_URL": "https://llmgw.example/v1",
            "FA_SECRET_SCANNER": str(REPO / "tests" / "fixtures" / "stub_redact_secret.py"),
            "FA_NOTIFY_SINK": str(sink),
            "FA_TAKEOVER_DETACHED_VERIFY": "0",
            "FA_TAKEOVER_LAUNCHER": str(tmp_path / "stub-launcher"),
            "FA_AUTO_TAKEOVER": auto,
            "FA_KEYSWITCH_BIN": str(ksdir / "joyia-keyswitch"),
            "FA_ENSURE_WATCHER": "0"}


def test_auto_notice_line_through_hook(tmp_path, monkeypatch):
    bwc = _load("budget_wall_capture", REPO / "bin" / "budget-wall-capture.py")
    import io
    sink = tmp_path / "sink.jsonl"
    pl = {"hook_event_name": "StopFailure", "session_id": "sess-bw",
          "transcript_path": str(FIX / "budget_wall.jsonl"),
          "last_assistant_message": "API Error: 422 Budget has been exceeded! Key=Test-Key",
          "cwd": "/tmp"}
    for k, v in _hook_env(tmp_path, sink).items():
        monkeypatch.setenv(k, v)
    monkeypatch.setattr("sys.stdin", io.StringIO(json.dumps(pl)))
    out = io.StringIO()
    monkeypatch.setattr("sys.stdout", out)
    assert bwc.main([]) == 0
    (line,) = json.loads(out.getvalue())["systemMessage"].splitlines()
    root = tmp_path / "takeovers"
    (pkg_dir,) = list(root.glob("tk-*"))
    route = fa_capture.resolve_takeover_route(None).alias
    assert line == (bwc.NOTICE_PREFIX
                    + f"successor launched ({route}) for session sess-bw. "
                      f"Verify: fa-takeover verify {pkg_dir.name}")
    assert len([r for r in window_records(sink) if r.get("kind") == "window"]) == 1
    # D6: the AUTO-launched package is built in continue mode on disk (the successor must
    # not be told to WAIT by its own handoff)
    handoff = (pkg_dir / "handoff.md").read_text()
    assert "continue autonomously" in handoff and "then wait" not in handoff


def test_a_wall_without_keyswitch_installed_gets_the_same_free_successor(tmp_path, monkeypatch):
    """S1 (user 12-24: free-agents must work the same WITHOUT the private key-rotation helper): no FA_KEYSWITCH_BIN,
    no keyswitch on PATH or in ~/.local/bin. The wall still launches the free successor with the same notice, and
    nothing it launches names keyswitch."""
    bwc = _load("budget_wall_capture", REPO / "bin" / "budget-wall-capture.py")
    import io
    import shutil as _sh
    sink = tmp_path / "sink.jsonl"
    pl = {"hook_event_name": "StopFailure", "session_id": "sess-nk",
          "transcript_path": str(FIX / "budget_wall.jsonl"),
          "last_assistant_message": "API Error: 422 Budget has been exceeded! Key=Test-Key",
          "cwd": "/tmp"}
    env = _hook_env(tmp_path, sink)
    del env["FA_KEYSWITCH_BIN"]
    for k, v in env.items():
        monkeypatch.setenv(k, v)
    monkeypatch.delenv("FA_TAKEOVER_KEYSWITCH", raising=False)
    monkeypatch.setenv("PATH", "/usr/bin:/bin")
    assert _sh.which("joyia-keyswitch") is None and not (tmp_path / ".local" / "bin" / "joyia-keyswitch").exists()
    monkeypatch.setattr("sys.stdin", io.StringIO(json.dumps(pl)))
    out = io.StringIO()
    monkeypatch.setattr("sys.stdout", out)
    assert bwc.main([]) == 0
    (line,) = json.loads(out.getvalue())["systemMessage"].splitlines()
    (pkg_dir,) = list((tmp_path / "takeovers").glob("tk-*"))
    route = fa_capture.resolve_takeover_route(None).alias
    assert line == (bwc.NOTICE_PREFIX
                    + f"successor launched ({route}) for session sess-nk. "
                      f"Verify: fa-takeover verify {pkg_dir.name}")
    windows = [r for r in window_records(sink) if r.get("kind") == "window"]
    assert len(windows) == 1
    blob = json.dumps(windows).replace(str(tmp_path), "<tmp>")  # the tmp dir is named after this test
    at = blob.find("keyswitch")
    assert at < 0, blob[max(0, at - 120):at + 60]


# --- D9: the first prompt leads with the source topic ------------------------------

def test_first_prompt_leads_with_source_topic(tmp_path, monkeypatch):
    pkg, root = make_package(tmp_path, transcript=FIX / "budget_wall_titled.jsonl")
    sink = tmp_path / "sink.jsonl"
    auto_env(tmp_path, monkeypatch, sink)
    assert ft.main(["auto", pkg.takeover_id]) == 0
    argv = win_argv(sink)
    prompt = argv[argv.index("--prompt") + 1]
    assert prompt.startswith('Continue tmp — "Fix parser timeout" — ')
    assert str(root / pkg.takeover_id / "handoff.md") in prompt
    # no custom/ai title -> the first meaningful prompt (picker precedence), quoted
    pkg2, _r2 = make_package(tmp_path / "b", transcript=FIX / "budget_wall.jsonl")
    sink2 = tmp_path / "sink2.jsonl"
    auto_env(tmp_path, monkeypatch, sink2)
    monkeypatch.setenv("FA_TAKEOVER_DIR", str(tmp_path / "b" / "takeovers"))
    assert ft.main(["auto", pkg2.takeover_id]) == 0
    argv2 = win_argv(sink2)
    prompt2 = argv2[argv2.index("--prompt") + 1]
    assert prompt2.startswith('Continue tmp — "keep going" — ')


def test_generic_username_title_is_not_surfaced(tmp_path, monkeypatch):
    import getpass
    user = getpass.getuser()
    tr = tmp_path / "generic.jsonl"
    tr.write_text(json.dumps({"type": "user", "sessionId": "sess-bw", "customTitle": f"{user}-05",
                              "message": {"role": "user", "content": "keep going"}}) + "\n"
                   + json.dumps({"type": "assistant", "sessionId": "sess-bw", "isApiErrorMessage": True,
                                 "apiErrorStatus": 422,
                                 "message": {"role": "assistant", "content": [{"type": "text",
                                     "text": "API Error: 422 Budget has been exceeded!"}]}}) + "\n")
    pkg, _root = make_package(tmp_path / "g", transcript=tr)
    sink = tmp_path / "sink.jsonl"
    auto_env(tmp_path, monkeypatch, sink)
    monkeypatch.setenv("FA_TAKEOVER_DIR", str(tmp_path / "g" / "takeovers"))
    assert ft.main(["auto", pkg.takeover_id]) == 0
    argv = win_argv(sink)
    prompt = argv[argv.index("--prompt") + 1]
    # generic <user>-<suffix> customTitle is skipped; the first prompt becomes the title
    assert prompt.startswith('Continue tmp — "keep going" — ')
    # the generic title form must not leak into argv (the tmp PATH may contain the username,
    # so assert on the title, not the bare name)
    assert f'"{user}-05"' not in prompt and f"{user}-05" not in prompt.split(" — ")[0]
    # a title that merely CONTAINS the username is kept intact (no partial stripping)
    tr2 = tmp_path / "partial.jsonl"
    tr2.write_text(json.dumps({"type": "user", "sessionId": "sess-bw", "customTitle": f"Fix {user} auth",
                               "message": {"role": "user", "content": "keep going"}}) + "\n"
                   + json.dumps({"type": "assistant", "sessionId": "sess-bw", "isApiErrorMessage": True,
                                 "apiErrorStatus": 422,
                                 "message": {"role": "assistant", "content": [{"type": "text",
                                     "text": "API Error: 422 Budget has been exceeded!"}]}}) + "\n")
    pkg2, _r = make_package(tmp_path / "p", transcript=tr2)
    sink2 = tmp_path / "sink2.jsonl"
    auto_env(tmp_path, monkeypatch, sink2)
    monkeypatch.setenv("FA_TAKEOVER_DIR", str(tmp_path / "p" / "takeovers"))
    assert ft.main(["auto", pkg2.takeover_id]) == 0
    argv2 = win_argv(sink2)
    prompt2 = argv2[argv2.index("--prompt") + 1]
    assert f'Continue tmp — "Fix {user} auth" — ' == prompt2[: len(f'Continue tmp — "Fix {user} auth" — ')]
    # exact-match boundary: "<user>-05 notes" is NOT a whole-string match -> kept intact
    tr3 = tmp_path / "boundary.jsonl"
    tr3.write_text(json.dumps({"type": "user", "sessionId": "sess-bw", "customTitle": f"{user}-05 notes",
                               "message": {"role": "user", "content": "keep going"}}) + "\n"
                   + json.dumps({"type": "assistant", "sessionId": "sess-bw", "isApiErrorMessage": True,
                                 "apiErrorStatus": 422,
                                 "message": {"role": "assistant", "content": [{"type": "text",
                                     "text": "API Error: 422 Budget has been exceeded!"}]}}) + "\n")
    pkg3, _r3 = make_package(tmp_path / "bd", transcript=tr3)
    sink3 = tmp_path / "sink3.jsonl"
    auto_env(tmp_path, monkeypatch, sink3)
    monkeypatch.setenv("FA_TAKEOVER_DIR", str(tmp_path / "bd" / "takeovers"))
    assert ft.main(["auto", pkg3.takeover_id]) == 0
    argv3 = win_argv(sink3)
    prompt3 = argv3[argv3.index("--prompt") + 1]
    assert prompt3.startswith(f'Continue tmp — "{user}-05 notes" — ')


# --- D9/D10: no launch-time name; session-title-prefix untouched --------------------

def test_no_launch_time_name(tmp_path, monkeypatch):
    pkg, _root = make_package(tmp_path)
    sink = tmp_path / "sink.jsonl"
    auto_env(tmp_path, monkeypatch, sink)
    assert ft.main(["auto", pkg.takeover_id]) == 0
    argv = win_argv(sink)
    assert not any(a in ("-n", "--name") for a in argv)
    # 0.92.0: a "title hook byte-identical to origin/main" assertion used to live here. It was
    # the takeover PR's own scope guard: it can never fail on main and it fails every later
    # branch that legitimately edits the hook (0.92.0 added the swap relabel). The behaviour
    # it protected, no launch-time name, is the argv assertion above.


# --- D11: launch.json records the ACTUAL model from the successor's marker ----------

def _write_successor(tmp_path, handoff: Path, nonce: str, *, marker_model=None):
    succ_dir = tmp_path / ".claude" / "projects" / "x"
    succ_dir.mkdir(parents=True, exist_ok=True)
    recs = [{"type": "user", "sessionId": "succ",
             "message": {"role": "user", "content": f"read {handoff} first and follow it"}}]
    if marker_model:
        recs.append({"type": "system", "sessionId": "succ",
                     "message": {"role": "system", "content":
                                 'FREE_AGENTS_SESSION_IDENTITY_V1|{"session_kind":"remote_free","model":"%s"}' % marker_model}})
    recs += [
        {"type": "assistant", "sessionId": "succ",
         "message": {"role": "assistant", "content": [
             {"type": "tool_use", "id": "t1", "name": "Read", "input": {"file_path": str(handoff)}}]}},
        {"type": "user", "sessionId": "succ",
         "message": {"role": "user", "content": [
             {"type": "tool_result", "tool_use_id": "t1", "content": f"TAKEOVER-NONCE: {nonce}"}]}},
    ]
    (succ_dir / "succ.jsonl").write_text("\n".join(json.dumps(r) for r in recs) + "\n")


def test_launch_json_records_actual_model(tmp_path, monkeypatch, capsys):
    pkg, root = make_package(tmp_path)
    sink = tmp_path / "sink.jsonl"
    auto_env(tmp_path, monkeypatch, sink)
    assert ft.main(["auto", pkg.takeover_id]) == 0
    handoff = root / pkg.takeover_id / "handoff.md"
    nonce = next(ln.split(": ", 1)[1] for ln in handoff.read_text().splitlines()
                 if ln.startswith("TAKEOVER-NONCE: "))
    _write_successor(tmp_path, handoff, nonce, marker_model="fake-model-x")
    assert ft.main(["verify", pkg.takeover_id, "--timeout", "5"]) == 0
    lj = json.loads((root / pkg.takeover_id / "launch.json").read_text())
    assert lj["requested_route"] == pkg.manifest["dest"]["route"]
    assert lj["actual_model"] == "fake-model-x"  # from the marker, never copied from the route
    assert lj["verify"] == "DELIVERED+READ"
    assert lj["successor_session_id"] == "succ"
    capsys.readouterr()
    assert ft.main(["show", pkg.takeover_id]) == 0
    shown = capsys.readouterr().out
    assert "fake-model-x" in shown and pkg.manifest["dest"]["route"] in shown


def test_launch_json_unverified_without_marker(tmp_path, monkeypatch):
    pkg, root = make_package(tmp_path)
    sink = tmp_path / "sink.jsonl"
    auto_env(tmp_path, monkeypatch, sink)
    assert ft.main(["auto", pkg.takeover_id]) == 0
    handoff = root / pkg.takeover_id / "handoff.md"
    nonce = next(ln.split(": ", 1)[1] for ln in handoff.read_text().splitlines()
                 if ln.startswith("TAKEOVER-NONCE: "))
    _write_successor(tmp_path, handoff, nonce, marker_model=None)
    assert ft.main(["verify", pkg.takeover_id, "--timeout", "5"]) == 0
    lj = json.loads((root / pkg.takeover_id / "launch.json").read_text())
    assert lj["actual_model"] == "unverified"
    assert lj["verify"] == "DELIVERED+READ"


# --- 0.71.0 Task 1: a keyswitch verdict landing between capture and launch aborts --

def _wall_id_for_fixture():
    """Derive the wall-id the same way the product does: last budget-wall record line."""
    import fa_transcript
    records, _m = fa_transcript.load_records(str(FIX / "budget_wall.jsonl"))
    walls = [e for e in fa_transcript.api_errors(records) if e.kind == "budget_wall"]
    return f"sess-bw-{walls[-1].line}"


def _write_verdict(tmp_path, monkeypatch, wall_id, verdict):
    kcfg = tmp_path / "kswitch-config"
    vdir = kcfg / "verdicts"
    vdir.mkdir(parents=True, exist_ok=True)
    (vdir / wall_id).write_text(json.dumps({"verdict": verdict, "key": "Joyia-Code9",
                                             "wall_id": wall_id, "ts": "2026-12-05T00:00:00Z"}))
    monkeypatch.setenv("KEYSWITCH_CONFIG_DIR", str(kcfg))


def test_late_verdict_aborts_launch(tmp_path, monkeypatch, capsys):
    pkg, root = make_package(tmp_path)
    sink = tmp_path / "sink.jsonl"
    auto_env(tmp_path, monkeypatch, sink)
    _write_verdict(tmp_path, monkeypatch, _wall_id_for_fixture(), "swapped")
    assert ft.main(["auto", pkg.takeover_id]) == 3
    assert window_records(sink) == []                          # no window opened
    assert not (root / ".launched" / "sess-bw").exists()       # claim released
    lj = json.loads((root / pkg.takeover_id / "launch.json").read_text())
    assert lj.get("outcome") == "ABORTED_BY_KEYSWITCH"
    assert lj.get("keyswitch_verdict") == "swapped"
    assert "swapped" in capsys.readouterr().err


def test_late_stop_verdict_aborts_launch(tmp_path, monkeypatch):
    pkg, root = make_package(tmp_path)
    sink = tmp_path / "sink.jsonl"
    auto_env(tmp_path, monkeypatch, sink)
    _write_verdict(tmp_path, monkeypatch, _wall_id_for_fixture(), "stop")
    assert ft.main(["auto", pkg.takeover_id]) == 3
    assert window_records(sink) == []
    assert not (root / ".launched" / "sess-bw").exists()


def test_handover_verdict_still_launches(tmp_path, monkeypatch):
    pkg, root = make_package(tmp_path)
    sink = tmp_path / "sink.jsonl"
    auto_env(tmp_path, monkeypatch, sink)
    _write_verdict(tmp_path, monkeypatch, _wall_id_for_fixture(), "handover")
    assert ft.main(["auto", pkg.takeover_id]) == 0
    assert len([r for r in window_records(sink) if r.get("kind") == "window"]) == 1


def test_late_verdict_abort_frees_the_claim_for_a_later_wall(tmp_path, monkeypatch):
    """M1 finding 4/13: after an ABORTED_BY_KEYSWITCH launch, a later wall of the same
    session must be able to launch (the claim was really released)."""
    pkg, root = make_package(tmp_path)
    sink = tmp_path / "sink.jsonl"
    auto_env(tmp_path, monkeypatch, sink)
    _write_verdict(tmp_path, monkeypatch, _wall_id_for_fixture(), "swapped")
    assert ft.main(["auto", pkg.takeover_id]) == 3
    assert not (root / ".launched" / "sess-bw").exists()
    monkeypatch.delenv("KEYSWITCH_CONFIG_DIR", raising=False)  # no verdict for the new wall
    second, _ = make_package(tmp_path)  # a later, plain wall of the same session
    assert ft.main(["auto", second.takeover_id]) == 0
    assert len([r for r in window_records(sink) if r.get("kind") == "window"]) == 1


# --- 0.71.0 Task 3: human-legible takeovers (prompt, window title, H1, list) --------

def _pkg_with_cwd(tmp_path, cwd, transcript=None):
    root = tmp_path / "takeovers"
    route = fa_capture.resolve_takeover_route(None)
    tr = str(transcript or FIX / "budget_wall.jsonl")
    pkg = fa_capture.build_package(tr, cwd=str(cwd), dest_route=route.alias,
                                   dest_window_tokens=route.window_tokens,
                                   base_overhead_tokens=fa_capture.DEFAULT_BASE_OVERHEAD_TOKENS,
                                   reason="budget wall test", scanner=None, mode="continue")
    fa_capture.write_package(pkg, root)
    return pkg, root


def test_prompt_names_project_branch_title(tmp_path, monkeypatch):
    import emoji_constants as ec
    # 0.87.0: the launch line's tty budget is 1000 bytes and pytest's tmp_path root (~110
    # chars, drifting with the run number) rode in it 3x — pin a SHORT root so this test
    # measures the prompt, not the machine's temp-dir depth (1004 bytes here vs green on
    # shorter checkouts: the checkout/temp path was the test state).
    short = Path(tempfile.mkdtemp(prefix="fa-tk-"))
    try:
        # The arm command is baked into the package at build time — the override must be
        # set BEFORE _pkg_with_cwd builds it, not only for the launch.
        monkeypatch.setenv("FA_LINEAGE_BIN", str(short / "fa_lineage.py"))
        repo = short / "proj"
        repo.mkdir()
        subprocess.run(["git", "init", "-q", "-b", "feat-x"], cwd=repo, check=True, env=GIT_ENV)
        pkg, root = _pkg_with_cwd(short, repo, FIX / "budget_wall_titled.jsonl")
        sink = short / "sink.jsonl"
        auto_env(short, monkeypatch, sink)
        assert ft.main(["auto", pkg.takeover_id]) == 0
        argv = win_argv(sink)
        prompt = argv[argv.index("--prompt") + 1]
        assert prompt.startswith('Continue proj (feat-x) — "Fix parser timeout" — ')
        # The arm command honors FA_LINEAGE_BIN: the watcher path in the prompt is the
        # sandbox copy, never the checkout path (the tty budget must not measure the
        # checkout's location — mutation-verified: ignoring the env fails this assert).
        assert str(short / "fa_lineage.py") in prompt
        # M3 F3 ruling: the window title carries branch too (acceptance 6)
        (win,) = [r for r in window_records(sink) if r.get("kind") == "window"]
        assert win["window_title"] == \
            f"{ec.SESSION_EMOJI_FREE_API_STR} takeover: proj (feat-x) — Fix parser timeout"
    finally:
        shutil.rmtree(short, True)


def test_window_title_is_recorded_in_sink(tmp_path, monkeypatch):
    import emoji_constants as ec
    pkg, root = make_package(tmp_path, transcript=FIX / "budget_wall_titled.jsonl")
    sink = tmp_path / "sink.jsonl"
    auto_env(tmp_path, monkeypatch, sink)
    assert ft.main(["auto", pkg.takeover_id]) == 0
    (win,) = [r for r in window_records(sink) if r.get("kind") == "window"]
    assert win["window_title"] == f"{ec.SESSION_EMOJI_FREE_API_STR} takeover: tmp — Fix parser timeout"


def test_handoff_h1_names_title_and_project(tmp_path):
    pkg, _ = make_package(tmp_path, transcript=FIX / "budget_wall_titled.jsonl")
    assert pkg.handoff_md.splitlines()[0] == \
        "# Takeover of Fix parser timeout (tmp) — from session sess-bw"


def test_list_shows_title_project_branch(tmp_path, monkeypatch, capsys):
    repo = tmp_path / "proj"
    repo.mkdir()
    subprocess.run(["git", "init", "-q", "-b", "feat-x"], cwd=repo, check=True, env=GIT_ENV)
    pkg, root = _pkg_with_cwd(tmp_path, repo, FIX / "budget_wall_titled.jsonl")
    auto_env(tmp_path, monkeypatch, tmp_path / "sink.jsonl")
    assert ft.main(["list"]) == 0
    out = capsys.readouterr().out
    assert pkg.takeover_id in out and "Fix parser timeout" in out and "proj" in out and "feat-x" in out


# --- 0.71.0 Task 2: recovered source is skipped; a failed start releases the claim --

def _recovered_after_wall_transcript(tmp_path) -> Path:
    """sess-bw produced a real reply AFTER its wall record: the source recovered alone."""
    recs = [json.loads(ln) for ln in (FIX / "budget_wall.jsonl").read_text().splitlines() if ln.strip()]
    recs.append({"type": "assistant", "sessionId": "sess-bw", "uuid": "a9",
                 "timestamp": "2026-11-19T03:05:00.000Z",  # wall record is at 03:00:01
                 "message": {"role": "assistant", "model": "claude-opus-5-5",
                             "content": [{"type": "text", "text": "resumed and answered"}]}})
    p = tmp_path / "recovered.jsonl"
    p.write_text("".join(json.dumps(r) + "\n" for r in recs))
    return p


def test_recovered_source_is_skipped(tmp_path, monkeypatch, capsys):
    pkg, root = make_package(tmp_path, transcript=_recovered_after_wall_transcript(tmp_path))
    sink = tmp_path / "sink.jsonl"
    auto_env(tmp_path, monkeypatch, sink)
    assert ft.main(["auto", pkg.takeover_id]) == 3
    assert window_records(sink) == []
    assert not (root / ".launched" / "sess-bw").exists()  # claim released
    assert "recovered" in capsys.readouterr().err
    lj = json.loads((root / pkg.takeover_id / "launch.json").read_text())
    assert lj.get("outcome") == "SOURCE_RECOVERED"


def test_recovered_source_releases_claim_for_a_later_wall(tmp_path, monkeypatch):
    first, root = make_package(tmp_path, transcript=_recovered_after_wall_transcript(tmp_path))
    sink = tmp_path / "sink.jsonl"
    auto_env(tmp_path, monkeypatch, sink)
    assert ft.main(["auto", first.takeover_id]) == 3       # recovered: skipped
    second, _ = make_package(tmp_path)                       # a later, plain wall launches
    assert ft.main(["auto", second.takeover_id]) == 0
    assert len([r for r in window_records(sink) if r.get("kind") == "window"]) == 1
    assert (root / ".launched" / "sess-bw").read_text().strip() == second.takeover_id


def test_failed_start_releases_claim(tmp_path, monkeypatch):
    pkg, root = make_package(tmp_path)
    sink = tmp_path / "sink.jsonl"
    auto_env(tmp_path, monkeypatch, sink)
    assert ft.main(["auto", pkg.takeover_id]) == 0
    assert (root / ".launched" / "sess-bw").exists()
    assert ft.main(["verify", pkg.takeover_id, "--timeout", "2"]) == 5  # no successor appears
    assert not (root / ".launched" / "sess-bw").exists()  # NOT_STARTED releases the claim
    lj = json.loads((root / pkg.takeover_id / "launch.json").read_text())
    assert lj.get("outcome") == "NOT_STARTED"


def test_not_started_release_keeps_a_newer_claim(tmp_path, monkeypatch):
    """M2 F1: pkg1 launched, pkg2 launched after a resume (claim now names pkg2);
    pkg1's verify timing out must NOT release pkg2's live claim."""
    first, root = make_package(tmp_path)
    sink = tmp_path / "sink.jsonl"
    auto_env(tmp_path, monkeypatch, sink)
    # 0.75.0 gate: a new episode launches only once the first successor has ENDED (no registry
    # entry, no startup grace); a LIVE first successor gets a delta instead (test_takeover_gate.py)
    monkeypatch.setattr(ft, "STARTUP_GRACE_S", 0)
    assert ft.main(["auto", first.takeover_id]) == 0
    second, _ = make_package(tmp_path, transcript=_rewalled_transcript(tmp_path, resumed=True))
    assert ft.main(["auto", second.takeover_id]) == 0
    assert (root / ".launched" / "sess-bw").read_text().strip() == second.takeover_id
    assert ft.main(["verify", first.takeover_id, "--timeout", "2"]) == 5  # no successor for pkg1
    assert (root / ".launched" / "sess-bw").read_text().strip() == second.takeover_id  # kept
    lj1 = json.loads((root / first.takeover_id / "launch.json").read_text())
    assert lj1.get("outcome") == "NOT_STARTED"


def test_verify_keeps_terminal_outcome_of_unlaunched_package(tmp_path, monkeypatch):
    """M2 F3: a SOURCE_RECOVERED package is terminal; verify must not relabel it NOT_STARTED."""
    pkg, root = make_package(tmp_path, transcript=_recovered_after_wall_transcript(tmp_path))
    sink = tmp_path / "sink.jsonl"
    auto_env(tmp_path, monkeypatch, sink)
    assert ft.main(["auto", pkg.takeover_id]) == 3
    assert ft.main(["verify", pkg.takeover_id, "--timeout", "2"]) == 5
    lj = json.loads((root / pkg.takeover_id / "launch.json").read_text())
    assert lj["outcome"] == "SOURCE_RECOVERED" and lj["verify"] == "not_launched"


def test_recovered_check_degrades_to_launch_without_wall_timestamp(tmp_path, monkeypatch):
    """M2 F4: missing wall-timestamp evidence -> NOT recovered -> launch (pinned decision:
    the wall record exists and the package was already built, so fail open)."""
    recs = [json.loads(ln) for ln in (FIX / "budget_wall.jsonl").read_text().splitlines() if ln.strip()]
    for r in recs:
        r.pop("timestamp", None)
    recs.append({"type": "assistant", "sessionId": "sess-bw", "uuid": "a9",
                 "message": {"role": "assistant", "model": "claude-opus-5-5",
                             "content": [{"type": "text", "text": "reply without timestamp"}]}})
    tr = tmp_path / "no-ts.jsonl"
    tr.write_text("".join(json.dumps(r) + "\n" for r in recs))
    pkg, root = make_package(tmp_path, transcript=tr)
    sink = tmp_path / "sink.jsonl"
    auto_env(tmp_path, monkeypatch, sink)
    assert ft.main(["auto", pkg.takeover_id]) == 0  # fail-open: launches
    assert len([r for r in window_records(sink) if r.get("kind") == "window"]) == 1


def test_late_successor_upgrades_not_started_record(tmp_path, monkeypatch):
    """M5 F5: verify times out (NOT_STARTED), the successor starts later, a second verify
    upgrades the record to DELIVERED+READ instead of leaving a contradictory NOT_STARTED."""
    pkg, root = make_package(tmp_path)
    sink = tmp_path / "sink.jsonl"
    auto_env(tmp_path, monkeypatch, sink)
    assert ft.main(["auto", pkg.takeover_id]) == 0
    assert ft.main(["verify", pkg.takeover_id, "--timeout", "2"]) == 5
    lj = json.loads((root / pkg.takeover_id / "launch.json").read_text())
    assert lj["outcome"] == "NOT_STARTED" and lj["verify"] == "timeout"
    handoff = root / pkg.takeover_id / "handoff.md"
    nonce = next(ln.split(": ", 1)[1] for ln in handoff.read_text().splitlines()
                 if ln.startswith("TAKEOVER-NONCE: "))
    _write_successor(tmp_path, handoff, nonce)
    assert ft.main(["verify", pkg.takeover_id, "--timeout", "5"]) == 0
    lj = json.loads((root / pkg.takeover_id / "launch.json").read_text())
    assert lj["verify"] == "DELIVERED+READ"
    assert lj["outcome"] != "NOT_STARTED"
    events = _journal(root, pkg)
    assert ft.fa_lineage.driver(events) == _launched_succ(events, pkg)  # driver again


def _journal(root, pkg):
    manifest = json.loads((root / pkg.takeover_id / "manifest.json").read_text())
    return ft.fa_lineage.read(root, ft._lineage_of(root, manifest))


def _launched_succ(events, pkg):
    return next(e["successor"] for e in events
                if e.get("kind") == "launch" and e.get("tk") == pkg.takeover_id)


def test_not_started_launch_is_retracted_in_the_journal(tmp_path, monkeypatch):
    """Ghost successors (2026-12-17, fb1c6b01/d57c9c70): verify proved NOT_STARTED, but the journal
    still named the never-started session as driver, so later hooks superseded it and delivered
    deltas into a dead inbox. NOT_STARTED must reach the journal."""
    pkg, root = make_package(tmp_path)
    sink = tmp_path / "sink.jsonl"
    auto_env(tmp_path, monkeypatch, sink)
    manifest = json.loads((root / pkg.takeover_id / "manifest.json").read_text())
    source = ft.source_sid_of(manifest)  # production: budget-wall-capture journals the wall first
    ft.fa_lineage.append(root, ft._lineage_of(root, manifest), {"kind": "wall", "sid": source})
    assert ft.main(["auto", pkg.takeover_id]) == 0
    ghost = _launched_succ(_journal(root, pkg), pkg)
    assert ft.fa_lineage.driver(_journal(root, pkg)) == ghost
    assert ft.main(["verify", pkg.takeover_id, "--timeout", "2"]) == 5
    assert ft.main(["verify", pkg.takeover_id, "--timeout", "2"]) == 5  # re-run: idempotent
    events = _journal(root, pkg)
    failed = [e for e in events if e.get("kind") == "launch_failed"]
    assert [(e["successor"], e["tk"]) for e in failed] == [(ghost, pkg.takeover_id)]
    assert ft.fa_lineage.driver(events) == source  # back to the walled source, not None


def _synthetic(tmp_path, *events):
    root = tmp_path / "takeovers"
    for ev in events:
        ft.fa_lineage.append(root, "A", ev)
    return root, {"lineage_root": "A"}


def test_late_start_reasserts_its_launch(tmp_path):
    root, manifest = _synthetic(tmp_path, {"kind": "wall", "sid": "A"},
                                {"kind": "launch", "tk": "tk-1", "successor": "S1"},
                                {"kind": "launch_failed", "tk": "tk-1", "successor": "S1"})
    ft._journal_launch_outcome(root, manifest, "tk-1", started=True)
    assert ft.fa_lineage.driver(ft.fa_lineage.read(root, "A")) == "S1"


def test_late_start_never_reasserts_over_a_newer_launch(tmp_path):
    """GLM review F2: tk-1 failed, auto launched S2 (tk-2); S1 turning up late must not steal the
    driver from S2 — that would be split-brain with the OLDER session driving."""
    root, manifest = _synthetic(tmp_path, {"kind": "wall", "sid": "A"},
                                {"kind": "launch", "tk": "tk-1", "successor": "S1"},
                                {"kind": "launch_failed", "tk": "tk-1", "successor": "S1"},
                                {"kind": "launch", "tk": "tk-2", "successor": "S2"})
    ft._journal_launch_outcome(root, manifest, "tk-1", started=True)
    events = ft.fa_lineage.read(root, "A")
    assert len(events) == 4  # nothing appended
    assert ft.fa_lineage.driver(events) == "S2"


def test_successful_start_keeps_claim(tmp_path, monkeypatch):
    pkg, root = make_package(tmp_path)
    sink = tmp_path / "sink.jsonl"
    auto_env(tmp_path, monkeypatch, sink)
    assert ft.main(["auto", pkg.takeover_id]) == 0
    handoff = root / pkg.takeover_id / "handoff.md"
    nonce = next(ln.split(": ", 1)[1] for ln in handoff.read_text().splitlines()
                 if ln.startswith("TAKEOVER-NONCE: "))
    _write_successor(tmp_path, handoff, nonce)
    assert ft.main(["verify", pkg.takeover_id, "--timeout", "5"]) == 0
    assert (root / ".launched" / "sess-bw").exists()       # kept after a real start
    second, _ = make_package(tmp_path, transcript=_rewalled_transcript(tmp_path, resumed=False))
    assert ft.main(["auto", second.takeover_id]) == 0      # Task 6: delta to the live driver
    assert (root / ".launched" / "sess-bw").exists()       # claim still kept
    assert len([r for r in window_records(sink) if r.get("kind") == "window"]) == 1


# --- verify must wait for the READ, not just for the successor transcript ------------

def _write_successor_cold(tmp_path, handoff: Path) -> Path:
    """Successor transcript exists (launch prompt names the handoff) but the Read has
    not happened yet — the cold-start state cmd_verify must survive."""
    succ_dir = tmp_path / ".claude" / "projects" / "x"
    succ_dir.mkdir(parents=True, exist_ok=True)
    recs = [{"type": "user", "sessionId": "succ",
             "message": {"role": "user", "content": f"read {handoff} first and follow it"}}]
    succ_jsonl = succ_dir / "succ.jsonl"
    succ_jsonl.write_text("\n".join(json.dumps(r) for r in recs) + "\n")
    return succ_jsonl


def _append_read(succ_jsonl: Path, handoff: Path, nonce: str):
    recs = [
        {"type": "assistant", "sessionId": "succ",
         "message": {"role": "assistant", "content": [
             {"type": "tool_use", "id": "t1", "name": "Read", "input": {"file_path": str(handoff)}}]}},
        {"type": "user", "sessionId": "succ",
         "message": {"role": "user", "content": [
             {"type": "tool_result", "tool_use_id": "t1", "content": f"TAKEOVER-NONCE: {nonce}"}]}},
    ]
    with succ_jsonl.open("a") as f:
        for r in recs:
            f.write(json.dumps(r) + "\n")


def test_verify_waits_for_the_read_not_just_the_transcript(tmp_path, monkeypatch, capsys):
    """Cold-start race: the successor transcript exists before the handoff is read.
    verify must keep polling until the nonce tool_result lands, not fail instantly."""
    pkg, root = make_package(tmp_path)
    sink = tmp_path / "sink.jsonl"
    auto_env(tmp_path, monkeypatch, sink)
    assert ft.main(["auto", pkg.takeover_id]) == 0
    handoff = root / pkg.takeover_id / "handoff.md"
    nonce = next(ln.split(": ", 1)[1] for ln in handoff.read_text().splitlines()
                 if ln.startswith("TAKEOVER-NONCE: "))
    succ_jsonl = _write_successor_cold(tmp_path, handoff)

    def sleep_then_read(_seconds):
        _append_read(succ_jsonl, handoff, nonce)  # the successor reads the handoff mid-wait
    monkeypatch.setattr("time.sleep", sleep_then_read)

    assert ft.main(["verify", pkg.takeover_id, "--timeout", "30"]) == 0
    out = capsys.readouterr().out
    assert "READ: yes" in out
    lj = json.loads((root / pkg.takeover_id / "launch.json").read_text())
    assert lj["verify"] == "DELIVERED+READ"


def test_verify_times_out_when_the_handoff_is_never_read(tmp_path, monkeypatch, capsys):
    """A successor transcript that never reads the handoff must still end READ: no /
    exit 5 at the deadline — the wait-for-read fix must not hang forever."""
    pkg, root = make_package(tmp_path)
    sink = tmp_path / "sink.jsonl"
    auto_env(tmp_path, monkeypatch, sink)
    assert ft.main(["auto", pkg.takeover_id]) == 0
    handoff = root / pkg.takeover_id / "handoff.md"
    _write_successor_cold(tmp_path, handoff)
    rc = ft.main(["verify", pkg.takeover_id, "--timeout", "1"])
    assert rc == 5
    out = capsys.readouterr().out
    assert "READ: no" in out
    lj = json.loads((root / pkg.takeover_id / "launch.json").read_text())
    assert lj["verify"] == "timeout"



# --- merged from origin/main: verify waits for the READ, not just the transcript ---


# --- 0.72.1 Task 2: the .launched claim retire+create is serialised (waypoint fa-launched-claim-rename)
# The stale-prev steal: racers that all re-read the OLD holder each rename the claim away — the
# second one renames the FIRST winner's fresh claim — and every one of them opens a window.

def _race_new_episode(tmp_path, monkeypatch, n=4):
    import itertools
    import threading
    import time as _time
    first, root = make_package(tmp_path)
    sink = tmp_path / "sink.jsonl"
    auto_env(tmp_path, monkeypatch, sink)
    # 0.75.0 gate: a new episode launches only once the first successor has ENDED (no registry
    # entry, no startup grace); a LIVE first successor gets a delta instead (test_takeover_gate.py)
    monkeypatch.setattr(ft, "STARTUP_GRACE_S", 0)
    assert ft.main(["auto", first.takeover_id]) == 0          # the old episode holds the claim
    second, _ = make_package(tmp_path, transcript=_rewalled_transcript(tmp_path, resumed=True))
    monkeypatch.setattr(ft, "_resumed_since", lambda *_a, **_k: True)
    real_holder = ft._claim_holder
    local, order = threading.local(), itertools.count()

    def slow_holder(claim):
        v = real_holder(claim)
        local.n = getattr(local, "n", 0) + 1
        if local.n == 2:                                   # the re-check right before the rename
            _time.sleep(0.05 * next(order))                # staggered: steals happen in turn
        return v
    monkeypatch.setattr(ft, "_claim_holder", slow_holder)
    barrier, rcs = threading.Barrier(n), []

    def worker():
        barrier.wait()
        rcs.append(ft.main(["auto", second.takeover_id]))
    threads = [threading.Thread(target=worker) for _ in range(n)]
    for t in threads:
        t.start()
    for t in threads:
        t.join(30)
    wins = [r for r in window_records(sink) if r.get("kind") == "window"]
    return rcs, wins, root, second


def test_concurrent_new_episode_launches_once(tmp_path, monkeypatch):
    rcs, wins, root, second = _race_new_episode(tmp_path, monkeypatch)
    assert len(rcs) == 4, rcs
    assert len(wins) == 2, wins            # the old episode's window + exactly ONE new one
    assert sorted(rcs) == [0, 3, 3, 3], rcs
    assert (root / ".launched" / "sess-bw").read_text().strip() == second.takeover_id


def test_lock_open_failure_falls_back(tmp_path, monkeypatch, capsys):
    import fcntl
    pkg, root = make_package(tmp_path)
    sink = tmp_path / "sink.jsonl"
    auto_env(tmp_path, monkeypatch, sink)

    def broken(*_a, **_k):
        raise OSError(45, "Operation not supported")
    monkeypatch.setattr(fcntl, "flock", broken)
    assert ft.main(["auto", pkg.takeover_id]) == 0     # the claim still works without the lock
    assert "claim lock unavailable" in capsys.readouterr().err


def test_busy_lock_refuses_after_a_bounded_wait(tmp_path, monkeypatch, capsys):
    """QC: a stalled holder must not hang the watcher — wait a bounded time, then refuse."""
    import fcntl
    first, root = make_package(tmp_path)
    sink = tmp_path / "sink.jsonl"
    auto_env(tmp_path, monkeypatch, sink)
    (root / ".locks").mkdir(parents=True, exist_ok=True)
    held = os.open(str(root / ".locks" / "sess-bw.lock"), os.O_CREAT | os.O_RDWR, 0o600)
    fcntl.flock(held, fcntl.LOCK_EX)
    monkeypatch.setattr(ft, "CLAIM_LOCK_WAIT_S", 0.3)
    try:
        assert ft.main(["auto", first.takeover_id]) == 3
        assert "in progress" in capsys.readouterr().err
        assert [r for r in window_records(sink) if r.get("kind") == "window"] == []
    finally:
        os.close(held)


def test_distinct_id_racers_launch_once(tmp_path, monkeypatch):
    """QC: two DIFFERENT packages for the same new wall, racing, with the REAL _resumed_since —
    the second must see the first's fresh claim (no reply after its launch) and refuse."""
    import threading
    first, root = make_package(tmp_path)
    sink = tmp_path / "sink.jsonl"
    auto_env(tmp_path, monkeypatch, sink)
    # 0.75.0 gate: a new episode launches only once the first successor has ENDED (no registry
    # entry, no startup grace); a LIVE first successor gets a delta instead (test_takeover_gate.py)
    monkeypatch.setattr(ft, "STARTUP_GRACE_S", 0)
    assert ft.main(["auto", first.takeover_id]) == 0
    # real clock order: first launch < resumed reply < new wall < the racers' launches. A reply
    # stamped in the future reads as "after" racer A's claim, and B launches on timing alone.
    from datetime import datetime, timedelta, timezone
    now = datetime.now(timezone.utc)
    lj_path = root / first.takeover_id / "launch.json"
    lj = json.loads(lj_path.read_text())
    lj["launched_at"] = (now - timedelta(minutes=2)).isoformat().replace("+00:00", "Z")
    lj_path.write_text(json.dumps(lj))
    tr = _rewalled_transcript(tmp_path, resumed=True, at=now - timedelta(minutes=1))
    a, _ = make_package(tmp_path, transcript=tr)
    b, _ = make_package(tmp_path, transcript=tr)
    barrier, rcs = threading.Barrier(2), []

    def worker(tid):
        barrier.wait()
        rcs.append(ft.main(["auto", tid]))
    ts = [threading.Thread(target=worker, args=(p.takeover_id,)) for p in (a, b)]
    for t in ts:
        t.start()
    for t in ts:
        t.join(30)
    wins = [r for r in window_records(sink) if r.get("kind") == "window"]
    assert len(wins) == 2, wins            # the old episode's + exactly one new
    assert sorted(rcs) == [0, 3], rcs


# --- 0.76.0 Task 2: the successor arms its inbox watcher at launch ---------------------

def _arm_sid(prompt):
    m = re.search(r'fa_lineage\.py" watch ([0-9a-f-]{36})', prompt)
    assert m, prompt
    return m.group(1)


def test_auto_prompt_arms_watcher_for_launched_sid(tmp_path, monkeypatch):
    pkg, root = make_package(tmp_path)
    sink = tmp_path / "sink.jsonl"
    auto_env(tmp_path, monkeypatch, sink)
    assert ft.main(["auto", pkg.takeover_id]) == 0
    argv = win_argv(sink)
    prompt = argv[argv.index("--prompt") + 1]
    assert "start your lineage inbox watcher with run_in_background" in prompt
    assert _arm_sid(prompt) == argv[argv.index("--session-id") + 1]


def test_incident_launch_line_fits_the_tty_1024_limit():
    """2026-12-17: the typed Terminal line was cut at 1024 bytes (tty MAX_CANON), leaving an open
    quote — every takeover window hung. Rebuild the incident's exact inputs."""
    import shlex
    import fa_lineage as fl
    home = "/" + "h" * 14   # same length as the incident's real home dir
    handoff = Path(home + "/.local/state/free-agents/takeovers/tk-20261217012608-4b86600a-"
                   "cost-tracker-cost-tracker-statusline-failur/handoff.md")
    arm = fl.arm_command("334da481-f571-499d-8e45-a9086abed0ef").replace(
        str(Path(fl.__file__).resolve()), home + "/.claude/plugins/cache/haiggoh/free-agents/"
        "0.86.0/bin/fa_lineage.py")
    prompt = ft._auto_prompt("Cost-tracker statusline failure", handoff, "cost-tracker", "main",
                             arm=arm)
    line = ("cd " + shlex.quote(home + "/ClaudeWorkspace/cost-tracker") + " && " + shlex.join([
        home + "/.claude/plugins/cache/haiggoh/free-agents/0.86.0/bin/launch-remote-window.sh",
        "nvidia-mistral-large4", "--effort", "max", "--prompt", prompt]))
    assert len(line.encode()) <= ft.TTY_LINE_MAX, len(line.encode())


def _no_herdr(tmp_path, monkeypatch):
    """Herdr INSTALLED but not answering (the machine running the test may really have it):
    the kit announces the fallback and takes the Terminal route."""
    hcdir = tmp_path / "hcdown"
    hcdir.mkdir()
    (hcdir / "hc").write_text("#!/bin/sh\nexit 1\n")
    (hcdir / "hc").chmod(0o755)
    (tmp_path / "home").mkdir(exist_ok=True)
    monkeypatch.setenv("HOME", str(tmp_path / "home"))
    monkeypatch.setenv("PATH", f"{hcdir}:{os.environ['PATH']}")
    for k in ("HC_TERMINAL_ID", "SPAWN_HC_BIN", "TERM_PROGRAM"):
        monkeypatch.delenv(k, raising=False)


def test_overlong_launch_line_is_carried_by_the_kit_not_refused(tmp_path, monkeypatch):
    """1.19.0: an `auto` launch no longer hits fa-takeover's 1000-byte guard. The vendored kit
    (>= 1.18.1) writes a command over 700 bytes to a private script and types only the short
    `. script` line; Herdr takes argv. Refusing it here would reject launches the kit can carry."""
    sink = tmp_path / "sink.jsonl"
    monkeypatch.setenv("FA_NOTIFY_SINK", str(sink))
    monkeypatch.setenv("CLAUDE_CONFIG_DIR", str(tmp_path / "cfg"))
    (tmp_path / "cfg").mkdir()
    _no_herdr(tmp_path, monkeypatch)
    monkeypatch.setattr(ft, "_kit_detect", lambda env: "none")
    final = ft._open_terminal_window(["/bin/launcher", "--prompt", "x" * 1100], cwd=str(tmp_path))
    assert final.startswith("SPAWNED terminal"), final
    recs = [json.loads(ln) for ln in sink.read_text().splitlines() if ln.strip()]
    (kit,) = [r for r in recs if "surface" in r]
    assert "x" * 1100 not in kit["command"], "the long argv was TYPED into the window"
    assert ". '" in kit["command"], kit["command"][:200]  # the trampoline: source a private script


def test_overlong_launch_line_is_still_refused_for_an_explicit_terminal_request(tmp_path, monkeypatch):
    """The guard stays where it is true: a Desktop parent with no Herdr falls to surface=terminal."""
    monkeypatch.setenv("FA_NOTIFY_SINK", str(tmp_path / "sink.jsonl"))
    _no_herdr(tmp_path, monkeypatch)
    monkeypatch.setattr(ft, "_kit_detect", lambda env: "desktop")
    monkeypatch.setattr(ft.fa_capture, "resolve_hc_bin", lambda: None)  # no Herdr to prefer
    with pytest.raises(RuntimeError, match="1024"):
        ft._open_terminal_window(["/bin/launcher", "--prompt", "x" * 1100], cwd=str(tmp_path))


def test_manual_prompt_arms_watcher(tmp_path, monkeypatch, capsys):
    import shlex
    pkg, root = make_package(tmp_path)
    auto_env(tmp_path, monkeypatch, tmp_path / "sink.jsonl")
    monkeypatch.setattr(ft.sys, "stdin", type("NoTty", (), {"isatty": staticmethod(lambda: False)})())
    ft.main(["launch", pkg.takeover_id])          # no TTY: prints the command, launches nothing
    line = [ln for ln in capsys.readouterr().out.splitlines() if "--session-id" in ln][0]
    argv = shlex.split(line)
    prompt = argv[argv.index("--prompt") + 1]
    assert _arm_sid(prompt) == argv[argv.index("--session-id") + 1]


def test_arm_command_survives_window_quoting(tmp_path, monkeypatch):
    """K5a: the real window path goes through the vendored spawn kit. The prompt must survive
    the kit's AppleScript quoting end to end — read it back from the kit's own sink record
    (the exact string it would hand to osascript), with a handoff path holding a space and a
    double quote."""
    import shlex
    import fa_lineage as fl
    sink = tmp_path / "sink.jsonl"
    (tmp_path / "cfg").mkdir()
    monkeypatch.setenv("FA_NOTIFY_SINK", str(sink))
    monkeypatch.setenv("CLAUDE_CONFIG_DIR", str(tmp_path / "cfg"))
    monkeypatch.delenv("CLAUDE_CODE_ENTRYPOINT", raising=False)
    monkeypatch.delenv("HC_TERMINAL_ID", raising=False)
    monkeypatch.delenv("SPAWN_HC_BIN", raising=False)
    # keep the command INLINE: over 700 bytes the kit moves it to a spawn-cmd trampoline file, and the
    # length grows with tmp_path + checkout path (a long worktree name under xdist crossed it, 2026-12-25)
    monkeypatch.setenv("SPAWN_LONG_CMD_BYTES", "100000")
    # this test is about the TERMINAL route's AppleScript quoting; rtc 1.19.0 prefers Herdr whenever it
    # answers, and the machine running the test may have it: model "installed but not answering"
    hcdir = tmp_path / "hcdown"
    hcdir.mkdir()
    (hcdir / "hc").write_text("#!/bin/sh\nexit 1\n")
    (hcdir / "hc").chmod(0o755)
    monkeypatch.setenv("PATH", f"{hcdir}:{os.environ['PATH']}")
    handoff = tmp_path / 'odd "dir" x' / "handoff.md"
    prompt = ft._auto_prompt("t", handoff, "proj", "br", arm=fl.arm_command(SID_FIXED))
    argv = ["/bin/launcher", "route", "--prompt", prompt, "--", "--session-id", SID_FIXED]
    ft._open_terminal_window(argv)
    recs = [json.loads(ln) for ln in sink.read_text().splitlines() if ln.strip()]
    (kit,) = [r for r in recs if "surface" in r]
    (win,) = [r for r in recs if r.get("kind") == "window"]
    assert win["argv"] == argv
    assert kit["surface"] == "terminal"
    cmd = kit["command"]
    marker = 'do script "'
    i = cmd.index(marker) + len(marker)
    body = cmd[i:cmd.index('"\n', i)]
    body = re.sub(r'\\(.)', r'\1', body)      # undo the kit's AppleScript escaping
    inner = body.split(" && ", 1)[1]          # strip the kit's `cd <cwd> && ` prefix
    assert shlex.split(inner) == argv


SID_FIXED = "dddddddd-1111-2222-3333-444444444444"
