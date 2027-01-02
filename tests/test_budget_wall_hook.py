"""Tests for bin/budget-wall-capture.py — the budget-wall capture worker (plan v2 Task 1.4)."""
import importlib.machinery
import importlib.util
import io
import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[1]
HOOK = REPO / "bin" / "budget-wall-capture.py"
FIX = Path(__file__).parent / "fixtures" / "transcripts"

_loader = importlib.machinery.SourceFileLoader("budget_wall_capture", str(HOOK))
spec = importlib.util.spec_from_file_location("budget_wall_capture", HOOK, loader=_loader)
assert spec is not None and spec.loader is not None
bwc = importlib.util.module_from_spec(spec)
sys.modules["budget_wall_capture"] = bwc
spec.loader.exec_module(bwc)

BUDGET_TEXT = ("API Error: 422 Budget has been exceeded! Key=Test-Key (sk-...test) "
               "Current cost: 40.00000000000001, Max budget: 40.0")
OVERLOADED_TEXT = 'API Error: 529 {"error":{"message":"Service temporarily overloaded"}}'


def payload(text=BUDGET_TEXT, transcript=None, sid="sess-bw"):
    return {"hook_event_name": "StopFailure", "session_id": sid,
            "transcript_path": str(transcript or FIX / "budget_wall.jsonl"),
            "last_assistant_message": text, "cwd": "/tmp",
            "effort": {"level": "medium"}, "prompt_id": "p1"}


def run_hook(pl, env, monkeypatch):
    """Run the hook's capture path in-process: one payload on stdin (default mode)."""
    for k, v in env.items():
        monkeypatch.setenv(k, v)
    monkeypatch.setattr("sys.stdin", io.StringIO(json.dumps(pl)))
    out = io.StringIO()
    monkeypatch.setattr("sys.stdout", out)
    rc = bwc.main([])
    return rc, out.getvalue()


def base_env(tmp_path):
    # HOME points at an empty temp dir so the external scanner is NOT resolved (hermetic)
    # FA_SECRET_SCANNER = the hermetic stub (scan is mandatory since the PR #7 review)
    return {"HOME": str(tmp_path), "FA_TAKEOVER_DIR": str(tmp_path / "takeovers"),
            "ANTHROPIC_BASE_URL": "https://llmgw.example/v1",
            "FA_SECRET_SCANNER": str(Path(__file__).parent / "fixtures" / "stub_redact_secret.py"),
            # R4: these pre-R4 tests pin the MANUAL path — auto-launch off via the env override
            "FA_AUTO_TAKEOVER": "0",
            # 0.71.0 Task 4 fence: never reach the real launchctl from hook tests (tmp HOME
            # would look like a fresh install)
            "FA_ENSURE_WATCHER": "0",
            # 2026-12-24 fence: a `swapped` verdict must not start a real auto-continue messenger
            "FA_AUTO_CONTINUE": "0", "FA_SWAP_WATCHDOG": "0"}


def packages(tmp_path):
    root = tmp_path / "takeovers"
    return sorted(root.glob("tk-*")) if root.is_dir() else []


# --- Step 1 pinned tests -----------------------------------------------------

def test_budget_wall_writes_package(tmp_path, monkeypatch):
    rc, out = run_hook(payload(), base_env(tmp_path), monkeypatch)
    assert rc == 0
    pkgs = packages(tmp_path)
    assert len(pkgs) == 1
    seen = list((tmp_path / "takeovers" / ".seen").glob("sess-bw-*"))
    assert len(seen) == 1  # err line 2 from the fixture
    msg = json.loads(out)["systemMessage"]
    assert "budget wall" in msg and "Nothing was launched" in msg
    assert "fa-takeover launch " + pkgs[0].name in msg
    m = json.loads((pkgs[0] / "manifest.json").read_text())
    assert m["source"]["session_id"] == "sess-bw"
    assert "budget wall" in m["reason"] and "line 2" in m["reason"]


def test_overloaded_is_not_budget_wall(tmp_path, monkeypatch):
    rc, out = run_hook(payload(text=OVERLOADED_TEXT), base_env(tmp_path), monkeypatch)
    assert rc == 0
    assert packages(tmp_path) == []
    assert out == ""  # silent: not a budget wall


def test_loopback_endpoint_ignored(tmp_path, monkeypatch):
    env = base_env(tmp_path)
    env["ANTHROPIC_BASE_URL"] = "http://127.0.0.1:9999"
    rc, out = run_hook(payload(), env, monkeypatch)
    assert rc == 0
    assert packages(tmp_path) == []
    assert out == ""
    # explicit probe override re-enables it (documented, used by the delivery-level probe)
    env["FA_TAKEOVER_ALLOW_LOOPBACK"] = "1"
    rc, out = run_hook(payload(), env, monkeypatch)
    assert rc == 0
    assert len(packages(tmp_path)) == 1


def test_idempotent_second_fire(tmp_path, monkeypatch):
    env = base_env(tmp_path)
    rc1, out1 = run_hook(payload(), env, monkeypatch)
    rc2, out2 = run_hook(payload(), env, monkeypatch)
    assert rc1 == rc2 == 0
    assert len(packages(tmp_path)) == 1  # one package per (session_id, error line)
    # D1 (R4): the second fire of an already-claimed wall is SILENT on stdout — the old
    # equality asserted the duplication bug itself. Pinned properly in
    # tests/test_budget_wall_notices.py::test_already_claimed_wall_is_silent.
    assert json.loads(out1)["systemMessage"]
    assert out2 == ""


# --- 0.75.0 Task 2: the capture journals the wall; the manifest names its lineage ---------

def _lineage():
    sys.path.insert(0, str(REPO / "bin"))
    import fa_lineage
    return fa_lineage


def test_manifest_has_lineage_root(tmp_path, monkeypatch):
    fl = _lineage()
    rc, _ = run_hook(payload(), base_env(tmp_path), monkeypatch)  # source = a root
    assert rc == 0
    (pkg,) = packages(tmp_path)
    assert json.loads((pkg / "manifest.json").read_text())["lineage_root"] == "sess-bw"
    # source = a successor that A's journal launched: it inherits A's lineage
    t2 = tmp_path / "t2"
    t2.mkdir()
    root = t2 / "takeovers"
    fl.append(root, "A", {"kind": "launch", "tk": "tk-x", "successor": "sess-bw", "route": "r"})
    rc, _ = run_hook(payload(), base_env(t2), monkeypatch)
    assert rc == 0
    (pkg,) = packages(t2)
    assert json.loads((pkg / "manifest.json").read_text())["lineage_root"] == "A"
    assert [e["kind"] for e in fl.read(root, "A")] == ["launch", "wall"]
    assert fl.read(root, "sess-bw") == []


def test_capture_appends_wall_event_once(tmp_path, monkeypatch):
    fl = _lineage()
    env = base_env(tmp_path)
    run_hook(payload(), env, monkeypatch)
    run_hook(payload(), env, monkeypatch)  # same wall spooled twice: the .seen claim dedupes
    walls = [e for e in fl.read(tmp_path / "takeovers", "sess-bw") if e["kind"] == "wall"]
    assert len(walls) == 1
    (w,) = walls
    (pkg,) = packages(tmp_path)
    assert w["sid"] == "sess-bw" and w["line"] == 2 and w["uuid"] == "a1"
    assert w["tk"] == pkg.name
    assert w["key_hint"] == "test"  # the fixture wall's (sk-...test); never more than 4 chars
    assert abs(w["cost"] - 40.0) < 1e-6


def test_exception_fails_open(tmp_path, monkeypatch):
    env = base_env(tmp_path)

    def boom(*_args, **_kwargs):
        raise RuntimeError("boom")

    monkeypatch.setattr(bwc.fa_capture, "build_package", boom)
    rc, _out = run_hook(payload(), env, monkeypatch)
    assert rc == 0  # fail-open: the session teardown must never stall
    log = tmp_path / "takeovers" / "hook.log"
    assert log.exists() and "boom" in log.read_text()


def test_never_launches(tmp_path, monkeypatch):
    stub = tmp_path / "stub-launcher"
    marker = tmp_path / "launched"
    stub.write_text(f'#!/usr/bin/env bash\ntouch "{marker}"\n')
    stub.chmod(0o755)
    env = base_env(tmp_path)
    env["FA_TAKEOVER_LAUNCHER"] = str(stub)
    rc, _out = run_hook(payload(), env, monkeypatch)
    assert rc == 0
    assert len(packages(tmp_path)) == 1
    assert not marker.exists()  # the hook never launches a successor


def test_spool_hook_writes_payload_instantly(tmp_path, monkeypatch):
    """The StopFailure hook is an instant shell spool (measured: only the first hook's
    ~100 ms window survives teardown — probes q1hook7/8/9), so it must stay shell-only."""
    spool = REPO / "hooks" / "budget-wall-spool.sh"
    env = {"FA_TAKEOVER_DIR": str(tmp_path / "takeovers")}
    e = {k: v for k, v in os.environ.items() if not k.startswith(("LA_", "FA_"))}
    e.update(env)
    e["ANTHROPIC_BASE_URL"] = "https://llmgw.example/v1"  # the DYING session's endpoint
    r = subprocess.run(["bash", str(spool)], input=json.dumps(payload()),
                       capture_output=True, text=True, env=e, timeout=10)
    assert r.returncode == 0, r.stderr
    pend = tmp_path / "takeovers" / ".pending"
    files = list(pend.glob("*.json"))
    assert len(files) == 1
    endpoint, raw = bwc._parse_spool(files[0].read_text())
    assert endpoint == "https://llmgw.example/v1"   # recorded for the NEXT session's worker
    assert json.loads(raw)["session_id"] == "sess-bw"
    # was `... or True` (could never fail) — PR #7 review: modes are now really pinned
    assert pend.stat().st_mode & 0o777 == 0o700
    assert files[0].stat().st_mode & 0o777 == 0o600
    e.pop("ANTHROPIC_BASE_URL")
    files[0].unlink()
    subprocess.run(["bash", str(spool)], input=json.dumps(payload()), capture_output=True,
                   text=True, env=e, timeout=10)
    (only,) = list(pend.glob("*.json"))
    assert only.read_text().startswith("#fa-endpoint-unset\n")
    r2 = subprocess.run(["bash", str(spool), "--bogus"], capture_output=True, text=True, env=e)
    assert r2.returncode == 2
    r3 = subprocess.run(["bash", str(spool), "--help"], capture_output=True, text=True, env=e)
    assert r3.returncode == 0 and "Usage" in r3.stdout


def test_pending_mode_processes_spooled_payload(tmp_path, monkeypatch):
    env = base_env(tmp_path)
    for k, v in env.items():
        monkeypatch.setenv(k, v)
    pend = tmp_path / "takeovers" / ".pending"
    pend.mkdir(parents=True)
    (pend / "111.json").write_text(json.dumps(payload()))
    out = io.StringIO()
    monkeypatch.setattr("sys.stdout", out)
    rc = bwc.main(["--pending"])
    assert rc == 0
    assert len(packages(tmp_path)) == 1          # package built from the spooled payload
    assert not list(pend.glob("*.json"))          # spool file consumed
    assert "fa-takeover launch" in out.getvalue()


def test_hooks_json_registers_once():
    cfg = json.loads((REPO / "hooks" / "hooks.json").read_text())
    sf = cfg["hooks"]["StopFailure"]
    commands = [h["command"] for matcher in sf for h in matcher["hooks"]]
    spool = [c for c in commands if "budget-wall-spool.sh" in c]
    assert len(spool) == 1
    # MEASURED 2026-11-20 (PR #7 review, engine 2.1.329, 3 hermetic runs): StopFailure hooks
    # run in PARALLEL (order A0 B A1: B wrote while A slept), so the ~100 ms teardown window
    # applies to EVERY hook and list order is irrelevant. Plan order kept: memguard first.
    # What matters is pinned instead: both registered, spool stays a fork-free shell script.
    memguard_idx = next(i for i, c in enumerate(commands) if "la-memguard-registry.py" in c)
    assert memguard_idx < commands.index(spool[0])
    assert spool[0].startswith("bash ") and spool[0].endswith("budget-wall-spool.sh\"")
    ss = cfg["hooks"]["SessionStart"]
    ss_cmds = [h["command"] for matcher in ss for h in matcher["hooks"]]
    ours = [c for c in ss_cmds if "budget-wall-capture.py" in c]
    assert len(ours) == 1 and "--pending" in ours[0]
    hook_entry = next(h for matcher in ss for h in matcher["hooks"]
                      if "budget-wall-capture.py" in h["command"])
    assert hook_entry.get("timeout") == 20


def test_hook_refuses_without_scanner(tmp_path, monkeypatch):
    """PR #7 review: the automatic route never writes an unscanned package."""
    env = base_env(tmp_path)
    env["FA_SECRET_SCANNER"] = ""
    rc, out = run_hook(payload(), env, monkeypatch)
    assert rc == 0
    assert packages(tmp_path) == []
    assert "capture refused (no_scanner)" in json.loads(out)["systemMessage"]


# --- PR #7 review: the worker runs in the NEXT session — judge the RECORDED endpoint ----

def _spool(tmp_path, name, endpoint_header, pl=None):
    pend = tmp_path / "takeovers" / ".pending"
    pend.mkdir(parents=True, exist_ok=True)
    (pend / name).write_text(endpoint_header + "\n" + json.dumps(pl or payload()) + "\n")
    return pend


def _run_pending(tmp_path, monkeypatch, env):
    for k, v in env.items():
        monkeypatch.setenv(k, v)
    out = io.StringIO()
    monkeypatch.setattr("sys.stdout", out)
    assert bwc.main(["--pending"]) == 0
    return out.getvalue()


def test_pending_wall_survives_a_free_lane_next_session(tmp_path, monkeypatch):
    """The reproduced loss: wall on the paid gateway, next session on 127.0.0.1:4141."""
    _spool(tmp_path, "1.json", "#fa-endpoint https://llmgw.example/v1")
    env = base_env(tmp_path)
    env["ANTHROPIC_BASE_URL"] = "http://127.0.0.1:4141"  # the NEXT (free) session
    out = _run_pending(tmp_path, monkeypatch, env)
    assert len(packages(tmp_path)) == 1
    assert "fa-takeover launch" in json.loads(out)["systemMessage"]


def test_pending_recorded_loopback_is_skipped(tmp_path, monkeypatch):
    pend = _spool(tmp_path, "1.json", "#fa-endpoint http://127.0.0.1:9999")
    out = _run_pending(tmp_path, monkeypatch, base_env(tmp_path))  # next session: paid
    assert packages(tmp_path) == [] and out == ""
    assert not list(pend.glob("*.json"))


def test_pending_exception_keeps_the_payload(tmp_path, monkeypatch):
    _spool(tmp_path, "1.json", "#fa-endpoint https://llmgw.example/v1")

    def boom(*_a, **_k):
        raise RuntimeError("boom")

    monkeypatch.setattr(bwc.fa_capture, "build_package", boom)
    _run_pending(tmp_path, monkeypatch, base_env(tmp_path))
    root = tmp_path / "takeovers"
    assert list((root / ".failed").glob("1.json"))          # evidence kept
    assert not list((root / ".pending").glob("*.json"))     # not retried every start
    assert not list((root / ".seen").glob("*"))             # claim released


def test_two_pending_payloads_emit_one_json_object(tmp_path, monkeypatch):
    _spool(tmp_path, "1.json", "#fa-endpoint https://llmgw.example/v1", payload(sid="s-a"))
    _spool(tmp_path, "2.json", "#fa-endpoint https://llmgw.example/v1", payload(sid="s-b"))
    out = _run_pending(tmp_path, monkeypatch, base_env(tmp_path))
    msg = json.loads(out)["systemMessage"]                 # ONE parseable object
    assert msg.count("fa-takeover launch") == 2
    assert len(packages(tmp_path)) == 2


def test_claim_in_progress_is_not_doubled(tmp_path, monkeypatch):
    """An EMPTY claim = another session is capturing this wall right now (O_EXCL race)."""
    seen = tmp_path / "takeovers" / ".seen"
    seen.mkdir(parents=True)
    (seen / "sess-bw-2").write_text("")
    rc, out = run_hook(payload(), base_env(tmp_path), monkeypatch)
    assert rc == 0 and out == "" and packages(tmp_path) == []


# --- broker loopback (the fix): Desktop walls go through 127.0.0.1:4135 via fa-broker,
#     which publishes a live llm-proxies/<port>.json. A live descriptor means the loopback
#     IS a paid gateway, so its budget wall is real — package it. Plain probes stay skipped.
def _load_local_proxy(monkeypatch):
    spec = importlib.util.spec_from_file_location("fa_local_proxy_capture_fix",
                                                  REPO / "bin" / "fa_local_proxy.py")
    assert spec and spec.loader
    mod = importlib.util.module_from_spec(spec)
    sys.modules["fa_local_proxy_capture_fix"] = mod
    spec.loader.exec_module(mod)
    return mod


def _live_descriptor(ddir, port=4135, **over):
    out = subprocess.run(["ps", "-o", "lstart=", "-p", str(os.getpid())],
                         capture_output=True, text=True,
                         env={**os.environ, "LC_ALL": "C"}).stdout
    desc = {"schema": 1, "name": "free-agents broker", "port": port, "pid": os.getpid(),
            "proc_start": "_".join(out.split()),
            "upstream": {"base_url": "https://llmgw.example.invalid"},
            "credential": {"kind": "keyswitch", "profile": "desktop"},
            "free_models": ["claude-free-x"]}
    desc.update(over)
    (ddir / f"{port}.json").write_text(json.dumps(desc))


def test_broker_loopback_endpoint_is_packaged(tmp_path, monkeypatch):
    """Regression: the broker went live 2026-12-29 and every Desktop budget wall since then
    was silently skipped because its endpoint is loopback. A LIVE descriptor reverses it."""
    env = base_env(tmp_path)
    env["ANTHROPIC_BASE_URL"] = "http://127.0.0.1:4135"
    ddir = tmp_path / "llm-proxies"; ddir.mkdir()
    monkeypatch.setenv("FA_PROXY_DESCRIPTOR_DIR", str(ddir))
    _live_descriptor(ddir)
    _load_local_proxy(monkeypatch)
    rc, out = run_hook(payload(), env, monkeypatch)
    assert rc == 0
    assert len(packages(tmp_path)) == 1, out


def test_plain_loopback_still_skipped(tmp_path, monkeypatch):
    """A loopback endpoint with NO live descriptor stays a probe: nothing packaged."""
    env = base_env(tmp_path)
    env["ANTHROPIC_BASE_URL"] = "http://127.0.0.1:9999"
    rc, out = run_hook(payload(), env, monkeypatch)
    assert rc == 0
    assert packages(tmp_path) == []
    assert out == ""


def test_pending_broker_loopback_is_packaged(tmp_path, monkeypatch):
    """--pending path: a spool whose recorded endpoint is the live broker port gets packaged."""
    pend = tmp_path / "takeovers" / ".pending"
    pend.mkdir(parents=True)
    pl = payload()
    pl["hook_event_name"] = "StopFailure"
    (pend / "1.json").write_text("#fa-endpoint http://127.0.0.1:4135\n" + json.dumps(pl) + "\n")
    env = base_env(tmp_path)
    ddir = tmp_path / "llm-proxies"; ddir.mkdir()
    monkeypatch.setenv("FA_PROXY_DESCRIPTOR_DIR", str(ddir))
    _live_descriptor(ddir)
    _load_local_proxy(monkeypatch)
    out = _run_pending(tmp_path, monkeypatch, env)
    assert len(packages(tmp_path)) == 1, out


# --- 0.71.0 Task 1: consult the key-switch helper BEFORE the .seen claim ----------------

def _stub_keyswitch(tmp_path, monkeypatch, body):
    """A stub key-switch helper on a tmp PATH (the real one is never on PATH in tests)."""
    stubdir = tmp_path / "stub-bin"
    stubdir.mkdir(exist_ok=True)
    stub = stubdir / "joyia-keyswitch"
    stub.write_text("#!/usr/bin/env bash\n" + body + "\n")
    stub.chmod(0o755)
    monkeypatch.setenv("PATH", f"{stubdir}:/usr/bin:/bin")
    return stubdir


def _ks_env(tmp_path, **extra):
    env = base_env(tmp_path)
    env.update(extra)
    return env


def test_consult_swapped_skips_capture(tmp_path, monkeypatch):
    _stub_keyswitch(tmp_path, monkeypatch, "exit 0")
    _spool(tmp_path, "1.json", "#fa-endpoint https://llmgw.example/v1")
    out = _run_pending(tmp_path, monkeypatch, _ks_env(tmp_path))
    assert packages(tmp_path) == []                                        # no package
    assert not list((tmp_path / "takeovers" / ".pending").glob("*.json"))  # spool consumed
    assert not list((tmp_path / "takeovers" / ".seen").glob("*"))          # no claim
    assert "swapped" in json.loads(out)["systemMessage"]


def test_consult_swapped_spawns_auto_continue_with_an_argv_its_parser_accepts(tmp_path, monkeypatch):
    """User 2026-12-24 "Build auto-continue": every swapped wall gets ONE detached fa-auto-continue.
    Spawn seam: the argv the hook builds is fed to the real script."""
    import subprocess
    _stub_keyswitch(tmp_path, monkeypatch, "exit 0")
    _spool(tmp_path, "1.json", "#fa-endpoint https://llmgw.example/v1")
    seen = []
    monkeypatch.setattr(bwc, "_spawn_detached", lambda argv: seen.append(argv))
    env = _ks_env(tmp_path)
    env.pop("FA_AUTO_CONTINUE")
    env.pop("FA_SWAP_WATCHDOG")
    _run_pending(tmp_path, monkeypatch, env)
    assert len(seen) == 1, seen
    argv = seen[0]
    ks = tmp_path / "ks-empty"
    ks.mkdir()
    r = subprocess.run(argv, capture_output=True, text=True, timeout=30,
                       env={"PATH": "/usr/bin:/bin", "HOME": str(tmp_path), "FA_AUTO_CONTINUE_DELAY_S": "0",
                            "KEYSWITCH_CONFIG_DIR": str(ks), "FA_TAKEOVER_DIR": str(tmp_path / "takeovers")})
    assert r.returncode == 0, r.stderr      # parsed; no verdict file -> nothing sent
    log = (tmp_path / "takeovers" / "auto-continue" / "auto-continue.log").read_text()
    assert "is not 'swapped'" in log


def test_consult_swapped_with_auto_continue_off_spawns_nothing(tmp_path, monkeypatch):
    _stub_keyswitch(tmp_path, monkeypatch, "exit 0")
    _spool(tmp_path, "1.json", "#fa-endpoint https://llmgw.example/v1")
    seen = []
    monkeypatch.setattr(bwc, "_spawn_detached", lambda argv: seen.append(argv))
    _run_pending(tmp_path, monkeypatch, _ks_env(tmp_path))
    assert seen == []


def test_an_invalid_auto_continue_switch_is_logged_and_spawns_nothing(tmp_path, monkeypatch):
    """QC D7: a set-but-invalid FA_AUTO_CONTINUE never silently means on (or off)."""
    _stub_keyswitch(tmp_path, monkeypatch, "exit 0")
    _spool(tmp_path, "1.json", "#fa-endpoint https://llmgw.example/v1")
    seen = []
    monkeypatch.setattr(bwc, "_spawn_detached", lambda argv: seen.append(argv))
    _run_pending(tmp_path, monkeypatch, _ks_env(tmp_path, FA_AUTO_CONTINUE="yes", FA_SWAP_WATCHDOG="1"))
    assert seen == []
    log = (tmp_path / "takeovers" / "hook.log").read_text()
    assert "FA_AUTO_CONTINUE='yes'" in log, log


def test_swapped_wall_keeps_its_spool_for_the_watchdog(tmp_path, monkeypatch):
    """User 2026-12-24 "Build the watchdog": the swapped wall's own spool is kept (0600) so a
    takeover can be launched later through the SAME capture path if the swap did not revive."""
    _stub_keyswitch(tmp_path, monkeypatch, "exit 0")
    _spool(tmp_path, "1.json", "#fa-endpoint https://llmgw.example/v1")
    monkeypatch.setattr(bwc, "_spawn_detached", lambda argv: None)
    env = _ks_env(tmp_path)
    env["FA_SWAP_WATCHDOG"] = "1"
    _run_pending(tmp_path, monkeypatch, env)
    kept = list((tmp_path / "takeovers" / "auto-continue" / "watch").glob("*.json"))
    assert len(kept) == 1 and (kept[0].stat().st_mode & 0o777) == 0o600, kept
    assert packages(tmp_path) == []


def test_watchdog_replay_packages_without_consulting_keyswitch(tmp_path, monkeypatch):
    marker = tmp_path / "ks-called"
    _stub_keyswitch(tmp_path, monkeypatch, f"touch {marker}; exit 0")   # would answer swapped
    pend = _spool(tmp_path, "1.json", "#fa-endpoint https://llmgw.example/v1")
    kept = tmp_path / "kept.json"
    (pend / "1.json").rename(kept)
    for k, v in _ks_env(tmp_path).items():
        monkeypatch.setenv(k, v)
    monkeypatch.setattr("sys.stdout", io.StringIO())
    assert bwc.main(["--watchdog-replay", str(kept)]) == 0
    assert len(packages(tmp_path)) == 1          # the unswapped-wall path ran
    assert not marker.exists()                   # keyswitch was NOT asked again
    assert not kept.exists()                     # the kept spool is consumed


def test_watchdog_replay_needs_an_existing_file(tmp_path, monkeypatch):
    monkeypatch.setattr("sys.stderr", io.StringIO())
    assert bwc.main(["--watchdog-replay"]) == 2
    assert bwc.main(["--watchdog-replay", str(tmp_path / "missing.json")]) == 2


def _swapped_route(route):
    return ("echo '{\"verdict\": \"swapped\", \"wall\": \"real\", \"key\": \"Joyia-CodeB\", "
            f"\"route\": \"{route}\", \"headroom_usd\": 12.5}}'; exit 0")


def test_desktop_swap_notice_asks_for_a_prompt_typed_in_the_window(tmp_path, monkeypatch):
    """Measured 2026-12-24 (748a88f9): a running Desktop process keeps the OLD key; background
    notices and messages from other sessions walled again; only a prompt TYPED in the session's
    Desktop window (a new process, startedAt 12:45:28Z) carried the new key."""
    _stub_keyswitch(tmp_path, monkeypatch, _swapped_route("desktop"))
    _spool(tmp_path, "1.json", "#fa-endpoint https://llmgw.example/v1")
    msg = json.loads(_run_pending(tmp_path, monkeypatch, _ks_env(tmp_path)))["systemMessage"]
    assert "Joyia-CodeB" in msg and "type a message in this session's Desktop window" in msg, msg
    assert "messages from other sessions" in msg and "next message" not in msg, msg


def test_cli_swap_notice_keeps_continue_in_this_window(tmp_path, monkeypatch):
    _stub_keyswitch(tmp_path, monkeypatch, _swapped_route("lean"))
    _spool(tmp_path, "1.json", "#fa-endpoint https://llmgw.example/v1")
    msg = json.loads(_run_pending(tmp_path, monkeypatch, _ks_env(tmp_path)))["systemMessage"]
    assert "continue in this window with your next message" in msg and "Desktop window" not in msg, msg


def test_watchdog_spool_is_kept_even_when_another_consumer_took_the_spool_mid_consult(tmp_path, monkeypatch):
    """2026-12-24 hook.log L4926: two consumers handled wall …-14134; the other one unlinked the
    spool while this one waited on keyswitch, and re-reading it for the watchdog copy failed with
    FileNotFoundError, so that wall had no watchdog. The bytes are captured before the consult."""
    _spool(tmp_path, "1.json", "#fa-endpoint https://llmgw.example/v1")
    spool = tmp_path / "takeovers" / ".pending" / "1.json"
    original = spool.read_bytes()

    def consult(path, *_a, **_k):
        spool.unlink()                       # the concurrent consumer finished first
        return "swapped", {}
    monkeypatch.setattr(bwc, "consult_keyswitch", consult)
    monkeypatch.setattr(bwc, "_spawn_detached", lambda argv: None)
    env = _ks_env(tmp_path)
    env["FA_SWAP_WATCHDOG"] = "1"
    _run_pending(tmp_path, monkeypatch, env)
    kept = list((tmp_path / "takeovers" / "auto-continue" / "watch").glob("*.json"))
    assert len(kept) == 1 and kept[0].read_bytes() == original, kept
    assert "spool keep FAILED" not in (tmp_path / "takeovers" / "hook.log").read_text()


def test_consult_stop_skips_capture(tmp_path, monkeypatch):
    _stub_keyswitch(tmp_path, monkeypatch, "exit 3")
    _spool(tmp_path, "1.json", "#fa-endpoint https://llmgw.example/v1")
    out = _run_pending(tmp_path, monkeypatch, _ks_env(tmp_path))
    assert packages(tmp_path) == []
    assert not list((tmp_path / "takeovers" / ".seen").glob("*"))
    assert "stop" in json.loads(out)["systemMessage"]


def test_consult_exhausted_proceeds(tmp_path, monkeypatch):
    _stub_keyswitch(tmp_path, monkeypatch, "exit 4")
    _spool(tmp_path, "1.json", "#fa-endpoint https://llmgw.example/v1")
    _run_pending(tmp_path, monkeypatch, _ks_env(tmp_path))
    assert len(packages(tmp_path)) == 1  # rc 4 = handover: today's path unchanged


def test_consult_absent_proceeds(tmp_path, monkeypatch):
    monkeypatch.setenv("PATH", "/usr/bin:/bin")  # no keyswitch anywhere
    _spool(tmp_path, "1.json", "#fa-endpoint https://llmgw.example/v1")
    _run_pending(tmp_path, monkeypatch, _ks_env(tmp_path))
    assert len(packages(tmp_path)) == 1
    assert "keyswitch" in (tmp_path / "takeovers" / "hook.log").read_text()


def test_consult_error_proceeds(tmp_path, monkeypatch):
    _stub_keyswitch(tmp_path, monkeypatch, "exit 1")
    _spool(tmp_path, "1.json", "#fa-endpoint https://llmgw.example/v1")
    _run_pending(tmp_path, monkeypatch, _ks_env(tmp_path))
    assert len(packages(tmp_path)) == 1  # fail-open: only rc 0/3 skip


@pytest.mark.load_sensitive  # 0.92.1 gate 2026-12-21: 28.5 s > the 15 s margin at load ~21 (already loosened 2026-12-11); passes solo
def test_consult_timeout_proceeds(tmp_path, monkeypatch):
    import time as _time
    _stub_keyswitch(tmp_path, monkeypatch, "sleep 30\nexit 0")
    _spool(tmp_path, "1.json", "#fa-endpoint https://llmgw.example/v1")
    t0 = _time.monotonic()
    _run_pending(tmp_path, monkeypatch, _ks_env(tmp_path, FA_KEYSWITCH_TIMEOUT_S="2"))
    dt = _time.monotonic() - t0
    assert len(packages(tmp_path)) == 1
    # hard timeout 2 s, not the stub's 30 s sleep; the margin absorbs a loaded gate
    # (2026-12-11: 6.9 s at load avg 33 failed the old `< 4`)
    assert dt < 15
    assert "timeout" in (tmp_path / "takeovers" / "hook.log").read_text()


# --- 0.84.5: the launchd watcher retries a failed-open consult -----------------------
# Incident 2026-12-16 02:29Z: a burst of walls made every 5 s consult time out, so free
# successors launched while another key still had headroom. Nobody waits on the watcher.

def _flaky_keyswitch(tmp_path, monkeypatch, first, then):
    """Stub whose FIRST call runs `first` and every later call runs `then`."""
    n = tmp_path / "ks-calls"
    return _stub_keyswitch(tmp_path, monkeypatch,
                           f'echo x >> "{n}"\n'
                           f'if [ "$(wc -l < "{n}")" -le 1 ]; then {first}; fi\n{then}')


def _run_watcher(tmp_path, monkeypatch, env):
    for k, v in env.items():
        monkeypatch.setenv(k, v)
    monkeypatch.setattr(bwc, "WATCHER_CONSULT_BACKOFF_S", 0.0)
    assert bwc.main(["--pending", "--from-watcher"]) == 0


def test_watcher_retries_consult_after_timeout(tmp_path, monkeypatch):
    _flaky_keyswitch(tmp_path, monkeypatch, "sleep 30", "exit 0")
    _spool(tmp_path, "1.json", "#fa-endpoint https://llmgw.example/v1")
    _run_watcher(tmp_path, monkeypatch, _ks_env(tmp_path, FA_KEYSWITCH_TIMEOUT_S="2"))
    assert packages(tmp_path) == []  # the retry heard "swapped": no successor
    log = (tmp_path / "takeovers" / "hook.log").read_text()
    assert "timeout" in log and "retry" in log


def test_watcher_retries_consult_after_error(tmp_path, monkeypatch):
    _flaky_keyswitch(tmp_path, monkeypatch, "exit 1", "exit 0")
    _spool(tmp_path, "1.json", "#fa-endpoint https://llmgw.example/v1")
    _run_watcher(tmp_path, monkeypatch, _ks_env(tmp_path))
    assert packages(tmp_path) == []


def test_watcher_still_fails_open_when_every_attempt_fails(tmp_path, monkeypatch):
    _stub_keyswitch(tmp_path, monkeypatch, "exit 1")
    _spool(tmp_path, "1.json", "#fa-endpoint https://llmgw.example/v1")
    _run_watcher(tmp_path, monkeypatch, _ks_env(tmp_path))
    assert len(packages(tmp_path)) == 1  # a broken helper must never strand the wall
    log = (tmp_path / "takeovers" / "hook.log").read_text()
    assert log.count("verdict=proceed rc=1") == bwc.WATCHER_CONSULT_ATTEMPTS


def test_sessionstart_does_not_retry_a_failed_consult(tmp_path, monkeypatch):
    _flaky_keyswitch(tmp_path, monkeypatch, "exit 1", "exit 0")
    _spool(tmp_path, "1.json", "#fa-endpoint https://llmgw.example/v1")
    _run_pending(tmp_path, monkeypatch, _ks_env(tmp_path))
    assert len(packages(tmp_path)) == 1  # a user waits on SessionStart: one bounded try
    assert (tmp_path / "ks-calls").read_text().count("x") == 1


def test_handover_verdict_is_not_retried(tmp_path, monkeypatch):
    _flaky_keyswitch(tmp_path, monkeypatch, "exit 4", "exit 0")
    _spool(tmp_path, "1.json", "#fa-endpoint https://llmgw.example/v1")
    _run_watcher(tmp_path, monkeypatch, _ks_env(tmp_path))
    assert len(packages(tmp_path)) == 1  # rc 4 is a real answer (no key left), not a failure
    assert (tmp_path / "ks-calls").read_text().count("x") == 1


def test_keyswitch_bin_override_missing_aborts(tmp_path, monkeypatch):
    monkeypatch.setenv("PATH", "/usr/bin:/bin")
    _spool(tmp_path, "1.json", "#fa-endpoint https://llmgw.example/v1")
    _run_pending(tmp_path, monkeypatch, _ks_env(tmp_path, FA_KEYSWITCH_BIN=str(tmp_path / "no-such-bin")))
    assert packages(tmp_path) == []
    log = (tmp_path / "takeovers" / "hook.log").read_text()
    assert "FA_KEYSWITCH_BIN" in log  # loud, never falls through to proceed
    # the payload is parked as evidence, not silently consumed
    assert list((tmp_path / "takeovers" / ".failed").glob("1.json"))


def test_timeout_env_out_of_range_aborts(tmp_path, monkeypatch):
    _stub_keyswitch(tmp_path, monkeypatch, "exit 4")
    _spool(tmp_path, "1.json", "#fa-endpoint https://llmgw.example/v1")
    _run_pending(tmp_path, monkeypatch, _ks_env(tmp_path, FA_KEYSWITCH_TIMEOUT_S="99"))
    assert packages(tmp_path) == []
    log = (tmp_path / "takeovers" / "hook.log").read_text()
    assert "FA_KEYSWITCH_TIMEOUT_S" in log
    assert list((tmp_path / "takeovers" / ".failed").glob("1.json"))


def test_team_in_earlier_transcript_error_record_skips(tmp_path, monkeypatch):
    """A Team= record classified other, followed by a clean budget wall: still skipped."""
    monkeypatch.setenv("PATH", "/usr/bin:/bin")
    recs = [json.loads(ln) for ln in (FIX / "budget_wall.jsonl").read_text().splitlines() if ln.strip()]
    team_err = {"type": "assistant", "sessionId": "sess-bw", "uuid": "a0",
                "timestamp": "2026-11-19T03:00:00.500Z", "isApiErrorMessage": True,
                "apiErrorStatus": 403,  # classified auth/other, NOT budget_wall -> not in `walls`
                "message": {"role": "assistant", "model": "claude-opus-5-5",
                            "content": [{"type": "text",
                                         "text": "API Error: 403 Forbidden Key=Team=abc (pooled)"}]}}
    recs.insert(1, team_err)  # earlier Team= error (kind budget_wall here, order matters not)
    tr = tmp_path / "team_earlier.jsonl"
    tr.write_text("".join(json.dumps(r) + "\n" for r in recs))
    _spool(tmp_path, "1.json", "#fa-endpoint https://llmgw.example/v1", payload(transcript=tr))
    _run_pending(tmp_path, monkeypatch, _ks_env(tmp_path))
    assert packages(tmp_path) == []
    assert not list((tmp_path / "takeovers" / ".seen").glob("*"))
    assert "Team=" in (tmp_path / "takeovers" / "hook.log").read_text()


def test_team_wall_skipped_without_keyswitch(tmp_path, monkeypatch):
    monkeypatch.setenv("PATH", "/usr/bin:/bin")  # keyswitch absent: fa's own classifier skips
    pl = payload(text="API Error: 422 Budget has been exceeded! Key=Team=abc "
                     "Current cost: 40.1, Max budget: 40.0")
    _spool(tmp_path, "1.json", "#fa-endpoint https://llmgw.example/v1", pl)
    _run_pending(tmp_path, monkeypatch, _ks_env(tmp_path))
    assert packages(tmp_path) == []
    assert not list((tmp_path / "takeovers" / ".seen").glob("*"))
    assert "Team=" in (tmp_path / "takeovers" / "hook.log").read_text()


def test_consult_stub_parses_the_spool_format(tmp_path, monkeypatch):
    """M5 F1: a content-asserting stub proves the contract — the file handed to
    `check --from-payload` parses as (optional '#fa-endpoint ...' header) + payload JSON;
    a malformed file exits 2 (error -> fail-open), a good wall exits 3 (stop)."""
    stubdir = tmp_path / "stub-bin"
    stubdir.mkdir()
    (stubdir / "joyia-keyswitch").write_text(
        # the interpreter RUNNING the tests, not `env python3`: under PATH=/usr/bin:/bin that is Apple's CLT
        # shim, whose startup stretches past the hook's 5 s consult limit when a gate runs 12 workers at
        # load ~30; a timed-out consult fails open and creates a takeover package (failed 2 gate runs,
        # passed solo, 2026-12-20). The stub tests the spool FORMAT, not the interpreter lookup
        "#!" + sys.executable + "\n"
        "import json, sys\n"
        "text = open(sys.argv[-1], encoding='utf-8').read()\n"
        "if text.startswith('#fa-endpoint'):\n"
        "    text = text.split('\\n', 1)[1]\n"
        "try:\n"
        "    payload = json.loads(text)\n"
        "except Exception:\n"
        "    sys.exit(2)\n"
        "sys.exit(3 if payload.get('session_id') == 'sess-bw' else 2)\n")
    (stubdir / "joyia-keyswitch").chmod(0o755)
    monkeypatch.setenv("PATH", f"{stubdir}:/usr/bin:/bin")
    _spool(tmp_path, "1.json", "#fa-endpoint https://llmgw.example/v1")
    out = _run_pending(tmp_path, monkeypatch, _ks_env(tmp_path))
    assert packages(tmp_path) == []
    assert "stop" in json.loads(out)["systemMessage"]


def test_pending_survives_concurrent_consumer_deleting_spool(tmp_path, monkeypatch):
    """M5 F2: the watcher may consume (unlink) a spool mid-retry — the SessionStart leg
    must not crash on the vanished file (fail-open, rc 0)."""
    pend = _spool(tmp_path, "1.json", "#fa-endpoint https://llmgw.example/v1")
    f = pend / "1.json"
    f.write_text("{partial json")  # unparseable -> enters the retry window
    real = bwc._try_parse_spool

    def racing(p):
        r = real(p)
        if r is None and p == f and f.exists():
            f.unlink()  # the concurrent watcher leg took it mid-retry
        return r
    monkeypatch.setattr(bwc, "_try_parse_spool", racing)
    _run_pending(tmp_path, monkeypatch, base_env(tmp_path))  # asserts rc == 0 inside


def test_consult_delivery_level_subprocess(tmp_path):
    """Delivery-shaped: bin/budget-wall-capture.py as a subprocess, stub keyswitch on PATH."""
    stubdir = tmp_path / "stub-bin"
    stubdir.mkdir()
    (stubdir / "joyia-keyswitch").write_text('#!/usr/bin/env bash\nexit "$STUB_RC"\n')
    (stubdir / "joyia-keyswitch").chmod(0o755)
    pend = tmp_path / "takeovers" / ".pending"
    pend.mkdir(parents=True)
    (pend / "1.json").write_text("#fa-endpoint https://llmgw.example/v1\n" + json.dumps(payload()) + "\n")
    e = {k: v for k, v in os.environ.items() if not k.startswith(("LA_", "FA_"))}
    e.update({"HOME": str(tmp_path), "FA_TAKEOVER_DIR": str(tmp_path / "takeovers"),
              "FA_SECRET_SCANNER": str(REPO / "tests" / "fixtures" / "stub_redact_secret.py"),
              "FA_AUTO_TAKEOVER": "0", "STUB_RC": "0",
              "PATH": f"{stubdir}:/usr/bin:/bin:/opt/homebrew/bin"})
    r = subprocess.run([sys.executable, str(HOOK), "--pending"], capture_output=True, text=True, env=e, timeout=60)
    assert r.returncode == 0, r.stderr
    assert packages(tmp_path) == []  # rc 0 swapped: no package on disk
    (pend / "2.json").write_text("#fa-endpoint https://llmgw.example/v1\n" + json.dumps(payload()) + "\n")
    e["STUB_RC"] = "4"
    r = subprocess.run([sys.executable, str(HOOK), "--pending"], capture_output=True, text=True, env=e, timeout=60)
    assert r.returncode == 0, r.stderr
    assert len(packages(tmp_path)) == 1  # rc 4 handover: package on disk


# --- 0.72.1: throwaway/probe sessions never get a successor (plan 2026-12-06, Task 1) ---------
# 2026-12-05: a motion-pipeline dogfood probe (cwd under $TMPDIR, killed by its own driver) hit
# its 422 by design and the hook launched a free successor that began driving the probe.

import shutil as _shutil
import tempfile as _tempfile


def _hook_log(tmp_path):
    p = tmp_path / "takeovers" / "hook.log"
    return p.read_text() if p.exists() else ""


def _keyswitch_stub(tmp_path):
    """A stub key-switch helper that records each call (a planted positive for 'not consulted')."""
    stub = tmp_path / "ks-stub"
    stub.write_text("#!/usr/bin/env bash\necho called >> \"$(dirname \"$0\")/ks-called\"\nexit 0\n")
    stub.chmod(0o755)
    return stub, tmp_path / "ks-called"


def test_stdin_marker_skips(tmp_path, monkeypatch):
    env = base_env(tmp_path)
    env["FA_NO_TAKEOVER"] = "1"
    rc, _out = run_hook(payload(), env, monkeypatch)
    assert rc == 0
    assert packages(tmp_path) == []
    assert "skipped: throwaway session (FA_NO_TAKEOVER=1)" in _hook_log(tmp_path)


def test_marker_zero_does_not_skip(tmp_path, monkeypatch):
    env = base_env(tmp_path)
    env["FA_NO_TAKEOVER"] = "0"
    run_hook(payload(), env, monkeypatch)
    assert len(packages(tmp_path)) == 1


def test_invalid_marker_value_skips_loudly(tmp_path, monkeypatch):
    env = base_env(tmp_path)
    env["FA_NO_TAKEOVER"] = "yes"
    run_hook(payload(), env, monkeypatch)
    assert packages(tmp_path) == []
    assert "FA_NO_TAKEOVER='yes' invalid (use 1 or 0)" in _hook_log(tmp_path)


def test_spool_marker_reaches_watcher_leg(tmp_path, monkeypatch):
    """The route test: the marker is set in the WALLED session (spool hook), the consumer runs
    later in another process without it."""
    spool = REPO / "hooks" / "budget-wall-spool.sh"
    e = {"FA_TAKEOVER_DIR": str(tmp_path / "takeovers"), "FA_NO_TAKEOVER": "1",
         "ANTHROPIC_BASE_URL": "https://llmgw.example/v1", "PATH": os.environ["PATH"]}
    r = subprocess.run(["bash", str(spool)], input=json.dumps(payload()), capture_output=True,
                       text=True, env=e)
    assert r.returncode == 0, r.stderr
    monkeypatch.delenv("FA_NO_TAKEOVER", raising=False)
    _run_pending(tmp_path, monkeypatch, base_env(tmp_path))
    assert packages(tmp_path) == []
    assert "skipped: throwaway session (FA_NO_TAKEOVER=1)" in _hook_log(tmp_path)


def test_marker_header_keeps_parse_spool_contract(tmp_path):
    text = "#fa-endpoint https://llmgw.example/v1\n#fa-no-takeover 1\n" + json.dumps(payload()) + "\n"
    endpoint, raw = bwc._parse_spool(text)
    assert endpoint == "https://llmgw.example/v1"
    assert json.loads(raw)["session_id"] == "sess-bw"
    assert bwc._spool_marker(text) == "1"
    assert bwc._spool_marker("#fa-endpoint x\n{}\n") is None


def test_tmpdir_cwd_skips(tmp_path, monkeypatch):
    proj = tmp_path / "dogfood project"
    proj.mkdir()
    pl = payload()
    pl["cwd"] = str(proj)
    env = base_env(tmp_path)
    env["TMPDIR"] = str(tmp_path)  # hermetic: pin the root, don't rely on the ambient TMPDIR
    run_hook(pl, env, monkeypatch)
    assert packages(tmp_path) == []
    assert "skipped: throwaway session (cwd under $TMPDIR" in _hook_log(tmp_path)


def test_tmpdir_rule_survives_an_unset_tmpdir(tmp_path, monkeypatch):
    """launchd's watcher may run without TMPDIR: the per-user temp dir must still be
    recognised (measured 2026-12-06: python in an empty environment -> /tmp). The throwaway
    project must therefore live under getconf's per-user temp dir — NOT under pytest's
    tmp_path, which when TMPDIR is unset resolves to /tmp, a root the rule deliberately
    never uses ("real projects live under $HOME") — so a tmp_path project would be classified
    a real session and get a package (measured 2026-12-22: exactly that, in a ship gate that
    ran without an environment)."""
    if not _shutil.which("getconf"):
        import pytest
        pytest.skip("no getconf (not macOS)")
    user_tmp = subprocess.run(["getconf", "DARWIN_USER_TEMP_DIR"], capture_output=True,
                              text=True, timeout=5).stdout.strip()
    assert user_tmp, "getconf returned nothing — the premise of this test is gone"
    proj = Path(user_tmp) / "fa-budget-wall-tmpdir-probe"
    proj.mkdir(parents=True, exist_ok=True)
    try:
        pl = payload()
        pl["cwd"] = str(proj)
        env = base_env(tmp_path)
        monkeypatch.delenv("TMPDIR", raising=False)
        monkeypatch.setattr(_tempfile, "tempdir", None)
        run_hook(pl, env, monkeypatch)
        assert packages(tmp_path) == []
        assert "skipped: throwaway session (cwd under $TMPDIR" in _hook_log(tmp_path)
    finally:
        _shutil.rmtree(proj, ignore_errors=True)


def test_tmpdir_rule_resolves_var_symlink(tmp_path, monkeypatch):
    """/var is a symlink to /private/var: a cwd spelled either way must match."""
    real = os.path.realpath(str(tmp_path))
    if not real.startswith("/private/var/"):
        import pytest
        pytest.skip("tmp_path not under /private/var")
    proj = Path(real) / "q"
    proj.mkdir()
    pl = payload()
    pl["cwd"] = str(proj)[len("/private"):]  # the /var/... spelling
    run_hook(pl, base_env(tmp_path), monkeypatch)
    assert packages(tmp_path) == []


def test_no_cwd_anywhere_is_not_throwaway(tmp_path, monkeypatch):
    pl = payload()
    pl.pop("cwd")  # the fixture transcript carries no cwd either
    run_hook(pl, base_env(tmp_path), monkeypatch)
    assert len(packages(tmp_path)) == 1


def test_probe_skip_happens_before_keyswitch(tmp_path, monkeypatch):
    stub, called = _keyswitch_stub(tmp_path)
    env = base_env(tmp_path)
    env["FA_KEYSWITCH_BIN"] = str(stub)
    run_hook(payload(), env, monkeypatch)          # planted positive: a real session consults it
    assert called.exists(), "stub keyswitch was never called — the instrument is blind"
    called.unlink()
    (tmp_path / "b").mkdir()  # FA_TAKEOVER_DIR's parent must exist, or the capture aborts
    env2 = base_env(tmp_path / "b")                 # before keyswitch and the test is vacuous
    assert (tmp_path / "b").is_dir()
    env2["FA_KEYSWITCH_BIN"] = str(stub)
    env2["FA_NO_TAKEOVER"] = "1"
    run_hook(payload(sid="sess-probe"), env2, monkeypatch)
    assert not called.exists(), "a probe consumed a keyswitch consult"


def test_tmp_fallback_is_not_the_user_temp_root(tmp_path, monkeypatch):
    """Without TMPDIR (launchd), tempfile falls back to /tmp — that fallback is NOT the user's
    temp root, so a real session in /tmp must still get its successor (found by the delivery
    test test_wall_to_successor_end_to_end, 2026-12-06)."""
    pl = payload()                      # cwd "/tmp"
    monkeypatch.delenv("TMPDIR", raising=False)
    monkeypatch.setattr(_tempfile, "tempdir", None)
    run_hook(pl, base_env(tmp_path), monkeypatch)
    assert len(packages(tmp_path)) == 1, _hook_log(tmp_path)


# --- 0.74.4 review fixes (Step 5 Preview final review 2026-12-06) — red on 0.74.3 code ------


def _real_home():
    try:
        import pwd
        return os.path.realpath(pwd.getpwuid(os.getuid()).pw_dir)
    except Exception:
        return os.path.realpath(os.path.expanduser("~"))


def test_temp_roots_drop_home_ancestors_and_tmp_fallback():
    """A root of $HOME or above (mis-set TMPDIR) would make every session a probe; /tmp is
    only the tempfile fallback. Review finding 1."""
    home = _real_home()
    assert home not in bwc._temp_roots(walled_tmpdir=home)
    parent = os.path.dirname(home)
    assert parent not in bwc._temp_roots(walled_tmpdir=parent)
    assert "/private/tmp" not in bwc._temp_roots(walled_tmpdir="/tmp")
    assert os.sep not in bwc._temp_roots(walled_tmpdir="/")


def test_tmpdir_at_home_does_not_skip_real_session(tmp_path, monkeypatch):
    """Delivery level: TMPDIR=$HOME with a cwd under $HOME must still get its successor."""
    pl = payload(sid="sess-home-tmp")
    pl["cwd"] = _real_home()
    env = base_env(tmp_path)
    env["TMPDIR"] = _real_home()
    run_hook(pl, env, monkeypatch)
    assert len(packages(tmp_path)) == 1, _hook_log(tmp_path)


def test_relative_cwd_is_not_throwaway(tmp_path, monkeypatch):
    """A relative cwd resolves against the CONSUMER's cwd — the rule applies to absolute
    paths only; fail toward the successor. Review finding 3."""
    pl = payload(sid="sess-rel-cwd")
    pl["cwd"] = "."
    env = base_env(tmp_path)
    env["TMPDIR"] = str(tmp_path)
    monkeypatch.chdir(tmp_path)  # consumer cwd under the temp root: 0.74.3 skips here
    run_hook(pl, env, monkeypatch)
    assert len(packages(tmp_path)) == 1, _hook_log(tmp_path)


def test_split_headers_first_occurrence_wins():
    """An injected duplicate header (old spool hook, newline inside the value) must not
    flip an earlier marker. Review finding 2."""
    text = "#fa-no-takeover 0\n#fa-no-takeover 1\n" + json.dumps(payload()) + "\n"
    assert bwc._spool_marker(text) == "0"


def test_spool_hook_squashes_newlines_in_header_values(tmp_path):
    """The hook must never emit a header value containing a newline — it would inject extra
    lines into the spool header block / payload. Review finding 2."""
    spool = REPO / "hooks" / "budget-wall-spool.sh"
    e = {"FA_TAKEOVER_DIR": str(tmp_path / "takeovers"),
         "FA_NO_TAKEOVER": "0\n#fa-no-takeover 1",
         "TMPDIR": "/var/folders/x\n/tmp",
         "ANTHROPIC_BASE_URL": "https://llmgw.example/v1", "PATH": os.environ["PATH"]}
    r = subprocess.run(["bash", str(spool)], input=json.dumps(payload()), capture_output=True,
                       text=True, env=e)
    assert r.returncode == 0, r.stderr
    f = sorted((tmp_path / "takeovers" / ".pending").glob("*.json"))[0]
    text = f.read_text()
    head = [ln for ln in text.split("\n") if ln.startswith("#fa-")]
    assert head == ["#fa-endpoint https://llmgw.example/v1",
                    "#fa-no-takeover 0 #fa-no-takeover 1",
                    "#fa-tmpdir /var/folders/x /tmp"], head
    assert json.loads(text.rstrip("\n").split("\n")[-1])["session_id"] == "sess-bw"


# --- 0.72.1 QC (Mistral Large 4, 2026-12-06): the walled session's TMPDIR rides the spool; no
# degenerate root; every leading header line is scanned; an empty marker is unset; one read.

def test_spool_records_walled_tmpdir(tmp_path):
    spool = REPO / "hooks" / "budget-wall-spool.sh"
    e = {"FA_TAKEOVER_DIR": str(tmp_path / "takeovers"), "TMPDIR": "/opt/probe-tmp/",
         "ANTHROPIC_BASE_URL": "https://llmgw.example/v1", "PATH": os.environ["PATH"]}
    r = subprocess.run(["bash", str(spool)], input=json.dumps(payload()), capture_output=True,
                       text=True, env=e)
    assert r.returncode == 0, r.stderr
    f = sorted((tmp_path / "takeovers" / ".pending").glob("*.json"))[0]
    parsed = bwc._try_parse_spool(f)
    endpoint, raw = parsed                        # the pinned 2-tuple contract still holds
    assert endpoint == "https://llmgw.example/v1" and json.loads(raw)["session_id"] == "sess-bw"
    assert parsed.headers.get("tmpdir") == "/opt/probe-tmp/"


def test_walled_tmpdir_decides_the_cwd_rule():
    reason = bwc._throwaway_reason({"cwd": "/opt/probe-tmp/run1"}, None, [], walled_tmpdir="/opt/probe-tmp")
    assert reason and "cwd under $TMPDIR" in reason
    assert bwc._throwaway_reason({"cwd": "/opt/real/project"}, None, [], walled_tmpdir="/opt/probe-tmp") is None


def test_degenerate_temp_root_never_matches():
    assert bwc._throwaway_reason({"cwd": "/opt/real/project"}, None, [], walled_tmpdir="/") is None


def test_empty_marker_is_unset(tmp_path, monkeypatch):
    env = base_env(tmp_path)
    env["FA_NO_TAKEOVER"] = ""
    run_hook(payload(), env, monkeypatch)
    assert len(packages(tmp_path)) == 1


def test_marker_found_after_other_headers():
    text = ("#fa-endpoint https://x/v1\n#fa-tmpdir /t\n#fa-no-takeover 1\n"
            + json.dumps(payload()) + "\n")
    assert bwc._spool_marker(text) == "1"
    endpoint, raw = bwc._parse_spool(text)
    assert endpoint == "https://x/v1" and json.loads(raw)["session_id"] == "sess-bw"


# --- 0.77.0 Task 4 (paid-key takeover): route/profile markers ride the spool; keyswitch is
# found in ~/.local/bin even when the launchd watcher's PATH lacks it (F2).

def _run_spool_env_i(tmp_path, extra):
    spool = REPO / "hooks" / "budget-wall-spool.sh"
    e = {"FA_TAKEOVER_DIR": str(tmp_path / "takeovers"),
         "ANTHROPIC_BASE_URL": "https://llmgw.example/v1", **extra}
    r = subprocess.run(["/usr/bin/env", "-i", *[f"{k}={v}" for k, v in e.items()],
                        "/bin/bash", str(spool)], input=json.dumps(payload()),
                       capture_output=True, text=True)
    assert r.returncode == 0, r.stderr
    return sorted((tmp_path / "takeovers" / ".pending").glob("*.json"))[0]


def test_spool_writes_keyswitch_marker(tmp_path):
    f = _run_spool_env_i(tmp_path, {"JOYIA_KEYSWITCH_SESSION": "1",
                                    "CLAUDE_PROJECTS_PROFILE": "deep\nwork",
                                    "CLAUDE_PROJECTS_VIA": "keyswitch"})
    head = [ln for ln in f.read_text().split("\n") if ln.startswith("#fa-")]
    assert "#fa-keyswitch-session 1" in head
    assert "#fa-launch-profile deep work" in head  # newline squashed: no injected line
    assert "#fa-launch-via keyswitch" in head
    parsed = bwc._try_parse_spool(f)
    assert parsed is not None, "a new header must not break the capture's own parse"
    assert json.loads(parsed[1])["session_id"] == "sess-bw"
    assert parsed.headers == {"keyswitch_session": "1", "launch_profile": "deep work",
                              "launch_via": "keyswitch"}


def test_spool_omits_marker_when_unset(tmp_path):
    f = _run_spool_env_i(tmp_path, {})
    text = f.read_text()
    for h in ("#fa-keyswitch-session", "#fa-launch-profile", "#fa-launch-via"):
        assert h not in text


def test_keyswitch_found_in_local_bin_without_path(tmp_path, monkeypatch):
    stub = tmp_path / ".local" / "bin" / "joyia-keyswitch"
    stub.parent.mkdir(parents=True)
    stub.write_text("#!/bin/sh\nexit 4\n")
    stub.chmod(0o755)
    monkeypatch.delenv("FA_KEYSWITCH_BIN", raising=False)
    monkeypatch.setenv("PATH", "/usr/bin:/bin")
    monkeypatch.setenv("HOME", str(tmp_path))
    assert bwc._resolve_keyswitch_bin() == str(stub)
    stub.chmod(0o644)  # not executable: never resolved
    assert bwc._resolve_keyswitch_bin() is None


# --- 0.77.0 Task 5: consume keyswitch 0.3.0's verdict JSON (rc 5 = gateway CLI route switched).

def _ks_json(verdict, rc, wall="real", key="Joyia-Code3", route="joyia", left=27.5):
    line = json.dumps({"verdict": verdict, "wall": wall, "key": key, "route": route,
                       "headroom_usd": left})
    return f"echo '{line}'\nexit {rc}"


def _manifest(tmp_path):
    (pkg,) = packages(tmp_path)
    return json.loads((pkg / "manifest.json").read_text())


def test_rc5_is_switch_and_packages(tmp_path, monkeypatch):
    _stub_keyswitch(tmp_path, monkeypatch, _ks_json("switch", 5))
    _spool(tmp_path, "1.json", "#fa-endpoint https://llmgw.example/v1\n#fa-launch-profile deep")
    _run_pending(tmp_path, monkeypatch, _ks_env(tmp_path))
    m = _manifest(tmp_path)
    assert m["keyswitch"]["verdict"] == "switch" and m["keyswitch"]["key"] == "Joyia-Code3"
    assert m["launch"] == {"profile": "deep", "via": None}
    assert "verdict=switch" in (tmp_path / "takeovers" / "hook.log").read_text()


def test_rc0_lean_emits_notice_no_package(tmp_path, monkeypatch):
    _stub_keyswitch(tmp_path, monkeypatch, _ks_json("swapped", 0, route="lean") +
                    "\n# sk-SHOULD-NEVER-APPEAR")
    _spool(tmp_path, "1.json", "#fa-endpoint https://llmgw.example/v1\n#fa-keyswitch-session 1")
    out = _run_pending(tmp_path, monkeypatch, _ks_env(tmp_path))
    assert packages(tmp_path) == []
    msg = json.loads(out)["systemMessage"]
    assert "Joyia-Code3" in msg and "next message" in msg
    assert "sk-" not in msg


def test_old_keyswitch_without_json_still_works(tmp_path, monkeypatch):
    for rc, n_pkgs in ((0, 0), (3, 0), (4, 1)):
        sub = tmp_path / f"rc{rc}"
        sub.mkdir()
        _stub_keyswitch(sub, monkeypatch, f"exit {rc}")
        _spool(sub, "1.json", "#fa-endpoint https://llmgw.example/v1", payload())
        _run_pending(sub, monkeypatch, _ks_env(sub))
        assert len(packages(sub)) == n_pkgs, rc
        if n_pkgs:
            assert _manifest(sub)["keyswitch"] == {}


def test_wall_verdict_lands_in_manifest(tmp_path, monkeypatch):
    _stub_keyswitch(tmp_path, monkeypatch, _ks_json("handover", 4, wall="premature", key=None,
                                                    left=None))
    _spool(tmp_path, "1.json", "#fa-endpoint https://llmgw.example/v1")
    _run_pending(tmp_path, monkeypatch, _ks_env(tmp_path))
    ks = _manifest(tmp_path)["keyswitch"]
    assert ks == {"verdict": "handover", "wall": "premature", "key": None, "route": "joyia",
                  "headroom_usd": None}


def test_consult_parses_json_line_seam(tmp_path, monkeypatch):
    """The consult's OWN parse of the stub's stdout (spawn seam), incl. garbage tolerance."""
    _stub_keyswitch(tmp_path, monkeypatch, "echo 'noise'\n" + _ks_json("switch", 5))
    sp = tmp_path / "s.json"
    sp.write_text("{}")
    assert bwc.consult_keyswitch(sp, 3.0)[0] == "switch"
    _stub_keyswitch(tmp_path, monkeypatch, "echo '{not json'\nexit 5")
    assert bwc.consult_keyswitch(sp, 3.0) == ("switch", {})


# --- 0.77.0 (user 2026-12-10): a walled session running in a Herdr tab gets its successor in a
# Herdr tab of the same space. The spool records HC_TERMINAL_ID + PPID (builtins); the capture
# verifies them (HC_TERMINAL_ID can be STALE: live + herdr.space label + pid ancestry).

def _stub_hc(tmp_path, monkeypatch, *, state="live", space="spTEST1", pid=None, rc=0):
    labels = {"herdr.space": space, "herdr.tab": "tbX"} if space else {}
    doc = json.dumps({"state": state, "pid": pid if pid is not None else os.getpid(),
                      "labels": labels})
    stub = tmp_path / "hc-stub"
    stub.write_text(f"#!/bin/sh\n[ \"$1\" = get ] || exit 9\necho '{doc}'\nexit {rc}\n")
    stub.chmod(0o755)
    monkeypatch.setenv("FA_HC_BIN", str(stub))
    return stub


def _herdr_spool(tmp_path, ppid=None):
    _spool(tmp_path, "1.json", "#fa-endpoint https://llmgw.example/v1\n#fa-hc-terminal t34\n"
                               f"#fa-hc-ppid {ppid if ppid is not None else os.getpid()}")


def test_spool_records_herdr_terminal(tmp_path):
    f = _run_spool_env_i(tmp_path, {"HC_TERMINAL_ID": "t34"})
    head = [ln for ln in f.read_text().split("\n") if ln.startswith("#fa-")]
    assert "#fa-hc-terminal t34" in head
    assert any(ln.startswith("#fa-hc-ppid ") and ln.split()[1].isdigit() for ln in head), head
    assert bwc._try_parse_spool(f) is not None
    assert "#fa-hc-terminal" not in _run_spool_env_i(tmp_path / "b", {}).read_text()


@pytest.mark.parametrize("kw,expect", [
    ({}, "spTEST1"),                         # live tab, its pid an ancestor -> same space
    ({"state": "finished"}, None),           # not live
    ({"space": None}, None),                 # a core terminal, not a Herdr tab
    ({"rc": 1}, None),                       # stale id: hc get -> not_found
    ({"pid": 999999}, None),                 # inherited var from a live tab elsewhere
])
def test_capture_resolves_herdr_space(tmp_path, monkeypatch, kw, expect):
    _stub_keyswitch(tmp_path, monkeypatch, "exit 4")
    _stub_hc(tmp_path, monkeypatch, **kw)
    _herdr_spool(tmp_path)
    _run_pending(tmp_path, monkeypatch, _ks_env(tmp_path))
    (pkg,) = packages(tmp_path)
    m = json.loads((pkg / "manifest.json").read_text())
    assert m["herdr"] == ({"space": expect} if expect else None)


def test_invalid_hc_override_never_blocks_capture(tmp_path, monkeypatch):
    _stub_keyswitch(tmp_path, monkeypatch, "exit 4")
    monkeypatch.setenv("FA_HC_BIN", str(tmp_path / "no-such-hc"))
    _herdr_spool(tmp_path)
    _run_pending(tmp_path, monkeypatch, _ks_env(tmp_path))
    (pkg,) = packages(tmp_path)
    assert json.loads((pkg / "manifest.json").read_text())["herdr"] is None
    assert "FA_HC_BIN" in (tmp_path / "takeovers" / "hook.log").read_text()


# --- M2/M3 QC (GLM 5.3, 2026-12-10): the consult through the REAL --pending entry point, with
# keyswitch found ONLY in $HOME/.local/bin (the launchd watcher's PATH lacks it: F2), and a
# token-shaped field in its JSON that must never reach the manifest or the notice.

def test_pending_subprocess_finds_local_bin_keyswitch(tmp_path):
    lb = tmp_path / ".local" / "bin"
    lb.mkdir(parents=True)
    line = json.dumps({"verdict": "switch", "wall": "real", "key": "Joyia-Code3", "route": "joyia",
                       "headroom_usd": 27.5, "token": "tok-PLANTED-xyz"})
    (lb / "joyia-keyswitch").write_text(f"#!/bin/sh\necho '{line}'\nexit 5\n")
    (lb / "joyia-keyswitch").chmod(0o755)
    _spool(tmp_path, "1.json", "#fa-endpoint https://llmgw.example/v1")
    env = {**base_env(tmp_path), "PATH": "/usr/bin:/bin"}
    r = subprocess.run([sys.executable, str(REPO / "bin" / "budget-wall-capture.py"), "--pending"],
                       env=env, capture_output=True, text=True, timeout=60)
    assert r.returncode == 0, r.stderr
    (pkg,) = packages(tmp_path)
    manifest = (pkg / "manifest.json").read_text()
    assert json.loads(manifest)["keyswitch"]["verdict"] == "switch"
    assert "tok-PLANTED-xyz" not in manifest + r.stdout
    assert "verdict=switch" in (tmp_path / "takeovers" / "hook.log").read_text()
