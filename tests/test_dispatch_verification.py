#!/usr/bin/env python3
"""Task 4 (shape B): liveness is not capability — every ladder entry carries a machine-local
"last verified real dispatch" record; --list renders verified / unverified-since / failed-since.

Records live in $LA_USER_STATE_DIR/dispatch-verification.json — NEVER in the repo (pinned).
Staleness: verified counts only up to VERIFICATION_STALE_DAYS (7) days and up to the largest
payload that actually succeeded (last_payload_bytes is a max, not the last). Same stub pattern
as test_dispatch_fallback.py.
"""
import contextlib
import importlib.machinery
import importlib.util
import io
import json
import os
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
BIN = ROOT / "bin" / "free-agent-tool.py"


def _load(path, name):
    loader = importlib.machinery.SourceFileLoader(name, str(path))
    spec = importlib.util.spec_from_loader(name, loader)
    assert spec is not None and spec.loader is not None
    mod = importlib.util.module_from_spec(spec)
    loader.exec_module(mod)
    return mod


fat = _load(BIN, "free_agent_tool_task4")


def base_prefs():
    return {"order": [
        {"id": "A", "kind": "remote", "provider": "p1", "model": "m1", "display": "A",
         "smoke_tested": True, "family": "fa", "roles": ["operator"]},
    ], "paid_fallback": {"wall_clock_cap_s": 3600, "attempt_max_s": 900,
                         "attempt_stall_s": 300, "min_attempt_s": 10,
                         "min_real_attempts": 3, "min_providers": 2}}


def make_env(tmp, prefs_obj, **extra):
    keys = Path(tmp) / "keys"
    keys.mkdir(exist_ok=True)
    (keys / "p1").write_text("k")
    prefs = Path(tmp) / "prefs.json"
    prefs.write_text(json.dumps(prefs_obj))
    env = {"FA_DISPATCH_PREFS": str(prefs), "LA_API_KEYS_DIR": str(keys),
           "LA_USER_STATE_DIR": str(Path(tmp) / "state"),
           "PATH": os.environ.get("PATH", ""), "HOME": os.environ.get("HOME", "")}
    env.update(extra)
    return env


class Stub:
    def __init__(self, monkeypatch, script):
        self.script = {k: list(v) for k, v in script.items()}
        monkeypatch.setattr(fat, "dispatch_entry", self)

    def __call__(self, entry, _prompt, _env, thinking_effort=None, timeout_s=None,
                 stall_s=None, effort=None):
        _ = (_prompt, _env, thinking_effort, timeout_s, stall_s, effort)
        out = self.script[(entry.get("provider"), entry.get("model"))].pop(0)
        if out[0] == "ok":
            return out[1]
        raise fat.DispatchFailed(out[1])


def run_capture(input_data, env):
    out, err = io.StringIO(), io.StringIO()
    with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
        rc = fat.run(input_data, env)
    return rc, out.getvalue(), err.getvalue()


def list_capture(env):
    out = io.StringIO()
    with contextlib.redirect_stdout(out):
        rc = fat.list_order(env)
    return rc, out.getvalue()


def plant_record(env, entry_id, rec):
    p = Path(env["LA_USER_STATE_DIR"]) / "dispatch-verification.json"
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(json.dumps({entry_id: rec}))


def test_success_writes_record_under_state_dir_not_repo(monkeypatch, tmp_path):
    env = make_env(tmp_path, base_prefs())
    Stub(monkeypatch, {("p1", "m1"): [("ok", "answer")]})
    rc, out, err = run_capture({"prompt": "x"}, env)
    assert rc == 0, out
    p = Path(env["LA_USER_STATE_DIR"]) / "dispatch-verification.json"
    assert p.exists(), "record written under LA_USER_STATE_DIR"
    rec = json.loads(p.read_text())["A"]
    assert rec["last_ok"] == time.strftime("%Y-%m-%d")
    assert rec["last_payload_bytes"] >= 1
    assert not (ROOT / "dispatch-verification.json").exists(), "records never land in the repo"


def test_state_path_is_machine_local_never_repo(monkeypatch, tmp_path):
    env = make_env(tmp_path, base_prefs())
    _ = monkeypatch
    path = fat._verification_state_path(env)
    assert not str(path).startswith(str(ROOT)), path
    assert env["LA_USER_STATE_DIR"] in str(path)


def test_list_shows_unverified_without_record(monkeypatch, tmp_path):
    env = make_env(tmp_path, base_prefs())
    _ = monkeypatch
    rc, out = list_capture(env)
    assert rc == 0
    assert "unverified" in out, out


def test_list_verified_then_stale_beyond_7_days(monkeypatch, tmp_path):
    env = make_env(tmp_path, base_prefs())
    now = time.time()
    plant_record(env, "A", {"last_ok": time.strftime("%Y-%m-%d"), "last_ok_ts": now,
                            "last_payload_bytes": 2048})
    rc, out = list_capture(env)
    assert "verified" in out and "2.0KB" in out, out
    plant_record(env, "A", {"last_ok": time.strftime("%Y-%m-%d", time.localtime(now - 6 * 86400)),
                            "last_ok_ts": now - 6 * 86400, "last_payload_bytes": 2048})
    rc, out = list_capture(env)
    assert "verified" in out and "unverified" not in out, out   # 6d < 7d still verified
    plant_record(env, "A", {"last_ok": time.strftime("%Y-%m-%d", time.localtime(now - 8 * 86400)),
                            "last_ok_ts": now - 8 * 86400, "last_payload_bytes": 2048})
    rc, out = list_capture(env)
    assert "unverified since" in out, out                        # 8d > 7d goes stale


def test_failure_recorded_and_shown(monkeypatch, tmp_path):
    env = make_env(tmp_path, base_prefs())
    Stub(monkeypatch, {("p1", "m1"): [("fail", "boom")]})
    rc, out, err = run_capture({"prompt": "x"}, env)
    assert rc == 1
    rc, out = list_capture(env)
    assert "failed since" in out, out


def test_fail_after_ok_shows_failed_since(monkeypatch, tmp_path):
    # QC nit from 85b9198: the last_fail > last_ok precedence branch had no coverage
    env = make_env(tmp_path, base_prefs())
    now = time.time()
    plant_record(env, "A", {
        "last_ok": time.strftime("%Y-%m-%d", time.localtime(now - 86400)),
        "last_ok_ts": now - 86400, "last_payload_bytes": 100,
        "last_fail": time.strftime("%Y-%m-%d"), "last_fail_ts": now})
    rc, out = list_capture(env)
    assert "failed since" in out, out
    _ = monkeypatch


def test_transient_429_after_ok_still_verified(monkeypatch, tmp_path):
    # R4 from the independent review: a transient 429 must NOT write the lane off in --list
    # (that recreates shapes A/B). Only lane-caused failures may set last_fail.
    env = make_env(tmp_path, base_prefs())
    now = time.time()
    plant_record(env, "A", {"last_ok": time.strftime("%Y-%m-%d"), "last_ok_ts": now,
                            "last_payload_bytes": 100})
    Stub(monkeypatch, {("p1", "m1"): [("fail", "✖ REMOTE p1 failed: [429] Too Many Requests")]})
    rc, out, err = run_capture({"prompt": "x"}, env)
    assert rc == 1
    rec = json.loads((Path(env["LA_USER_STATE_DIR"]) / "dispatch-verification.json").read_text())["A"]
    assert "last_fail" not in rec, rec
    rc, out = list_capture(env)
    assert "verified" in out and "failed" not in out, out


def test_cap_cut_timeout_not_recorded_as_failure(monkeypatch, tmp_path):
    env = make_env(tmp_path, base_prefs(), FA_DISPATCH_TIMEOUT_TIER="patient",
                   FA_DISPATCH_ATTEMPT_TIMEOUT_S="420")
    now = time.time()
    plant_record(env, "A", {"last_ok": time.strftime("%Y-%m-%d"), "last_ok_ts": now,
                            "last_payload_bytes": 100})
    Stub(monkeypatch, {("p1", "m1"): [("fail", "timed out after 420s (this attempt's budget)")]})
    rc, out, err = run_capture({"prompt": "x"}, env)
    assert rc == 1
    rec = json.loads((Path(env["LA_USER_STATE_DIR"]) / "dispatch-verification.json").read_text())["A"]
    assert "last_fail" not in rec, rec   # the cap cut it, not the lane
    rc, out = list_capture(env)
    assert "verified" in out and "failed" not in out, out


def _plant_ok_then_fail(monkeypatch, tmp_path, fail_msg, **extra):
    env = make_env(tmp_path, base_prefs(), **extra)
    now = time.time()
    plant_record(env, "A", {"last_ok": time.strftime("%Y-%m-%d"), "last_ok_ts": now,
                            "last_payload_bytes": 100})
    Stub(monkeypatch, {("p1", "m1"): [("fail", fail_msg)]})
    rc, out, err = run_capture({"prompt": "x"}, env)
    assert rc == 1
    rec = json.loads((Path(env["LA_USER_STATE_DIR"]) / "dispatch-verification.json").read_text())["A"]
    rc2, listing = list_capture(env)
    _ = (out, err, rc2)
    return rec, listing


def test_transient_503_after_ok_still_verified(monkeypatch, tmp_path):
    # R4b fixture, yesterday's exact string
    rec, listing = _plant_ok_then_fail(
        monkeypatch, tmp_path, "✖ REMOTE gemini failed: [transient] HTTP 503 — [{")
    assert "last_fail" not in rec, rec
    assert "verified" in listing and "failed" not in listing, listing


def test_payment_402_after_ok_still_verified(monkeypatch, tmp_path):
    rec, listing = _plant_ok_then_fail(
        monkeypatch, tmp_path, "✖ REMOTE openrouter failed: [payment] HTTP 402 Payment Required")
    assert "last_fail" not in rec, rec
    assert "verified" in listing and "failed" not in listing, listing


def test_lane_caused_failures_still_recorded(monkeypatch, tmp_path):
    # empty answer = lane-caused, must keep recording
    rec, listing = _plant_ok_then_fail(
        monkeypatch, tmp_path, "✖ REMOTE nvidia finished with NO answer text in 407.7s")
    assert "last_fail" in rec, rec
    assert "failed since" in listing, listing
    # machine-tier timeout (no caller cap) = a real lane limit, must keep recording
    rec, listing = _plant_ok_then_fail(
        monkeypatch, tmp_path, "timed out after 1800s", FA_DISPATCH_TIMEOUT_TIER="patient")
    assert "last_fail" in rec, rec
    assert "failed since" in listing, listing


# 2026-12-11 Laguna S re-check, verbatim: the RAM preflight refused the load (host capacity,
# transient); its own prose contains "stall", which classified it as a lane failure.
RAM_REFUSAL = ("Hotswap failed (exit 1): …     C) close a live local session (that frees its server "
               "AND its client)\n      D) proceed anyway — only if you know the numbers are wrong. "
               "Risk: an unrecoverable stall.\n\n🛑 Not launching laguna-fast on port 8000 — see the "
               "RAM preflight above.\n   Nothing was killed. Free memory yourself, or retry once a "
               "server exits.\n   Override with LA_SKIP_RAM_PREFLIGHT=1 if you are certain the "
               "numbers are wrong.")


def test_ram_preflight_refusal_not_recorded_as_failure(monkeypatch, tmp_path):
    rec, listing = _plant_ok_then_fail(monkeypatch, tmp_path, RAM_REFUSAL)
    assert "last_fail" not in rec, rec   # the host was full, the lane never ran
    assert "verified" in listing and "failed" not in listing, listing


def test_ram_preflight_pass_banner_does_not_excuse_a_real_failure(monkeypatch, tmp_path):
    # QC (GLM 5.3, 2026-12-11): the preflight's SUCCESS line also says "RAM preflight" —
    # a lane that passed it and then failed must still be recorded.
    msg = ("✅ RAM preflight: laguna-fast needs ~69.0 GB (weights 59.0 + 10.0 overhead); "
           "90.1 GB available, 16 GB floor kept. Clear.\ntimed out after 1800s")
    assert fat._error_class(msg) == "timeout"
    rec, listing = _plant_ok_then_fail(monkeypatch, tmp_path, msg, FA_DISPATCH_TIMEOUT_TIER="patient")
    assert "last_fail" in rec, rec
    assert "failed since" in listing, listing


def test_ram_preflight_refusal_status_class(monkeypatch, tmp_path):
    env = make_env(tmp_path, base_prefs())
    Stub(monkeypatch, {("p1", "m1"): [("fail", RAM_REFUSAL)]})
    _rc, _out, err = run_capture({"prompt": "x"}, env)
    assert "FA_STATUS: LANE_FAILED A host-capacity" in err, err
    assert fat._error_class(RAM_REFUSAL) == "host-capacity"


def test_error_class_units():
    assert fat._error_class("✖ REMOTE gemini failed: [transient] HTTP 503 — [{") == "transient"
    assert fat._error_class("✖ REMOTE openrouter failed: [payment] HTTP 402 x") == "payment"
    assert fat._error_class("[quota] exceeded") == "quota"
    assert fat._error_class("[429] Too Many Requests") == "http-429"
    assert fat._error_class("used 4290 of 8192 tokens") != "http-429"   # word-bounded 429



def test_run_announces_resolved_order_before_dispatch(monkeypatch, tmp_path):
    # obs 0162 seam: run() itself must print the resolved lane order before dispatching —
    # deleting the announce_order() call in run() turns this RED.
    env = make_env(tmp_path, base_prefs())
    Stub(monkeypatch, {("p1", "m1"): [("ok", "answer")]})
    rc, out, err = run_capture({"prompt": "x", "role": "operator"}, env)
    assert rc == 0, out
    assert "dispatch order (role=operator): A" in err, err
