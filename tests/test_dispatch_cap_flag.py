#!/usr/bin/env python3
"""Task 2 (shape A): a caller cap below the machine tier is flagged loudly, never silent.

resolve_policy records _cap_flags for every FA_DISPATCH_* override tighter than the active
tier; run() prints one stderr flag per cap at start and adds envelope field "cap_note";
a timeout failure names the cap: "cut at caller cap Ns; tier T allows Ms".
Same stub pattern as test_dispatch_fallback.py / test_dispatch_status_lines.py.
"""
import contextlib
import importlib.machinery
import importlib.util
import io
import json
import os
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


fat = _load(BIN, "free_agent_tool_task2")


def base_prefs():
    return {"order": [
        {"id": "A", "kind": "remote", "provider": "p1", "model": "m1", "display": "A",
         "smoke_tested": True, "family": "fa", "roles": ["operator"]},
        {"id": "B", "kind": "remote", "provider": "p4", "model": "m4", "display": "B",
         "smoke_tested": True, "family": "fb", "roles": ["operator"]},
    ], "paid_fallback": {"wall_clock_cap_s": 3600, "attempt_max_s": 900,
                         "attempt_stall_s": 300, "min_attempt_s": 10,
                         "min_real_attempts": 3, "min_providers": 2}}


def make_env(tmp, prefs_obj, providers=("p1", "p4"), **extra):
    keys = Path(tmp) / "keys"
    keys.mkdir(exist_ok=True)
    for p in providers:
        (keys / p).write_text("k")
    prefs = Path(tmp) / "prefs.json"
    prefs.write_text(json.dumps(prefs_obj))
    env = {"FA_DISPATCH_PREFS": str(prefs), "LA_API_KEYS_DIR": str(keys),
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


def err_envelope(err):
    for ln in err.splitlines():
        if ln.startswith("{"):
            return json.loads(ln)
    raise AssertionError(f"no JSON envelope on stderr: {err!r}")


def test_caller_cap_below_tier_flagged_on_start_and_verdict(monkeypatch, tmp_path):
    env = make_env(tmp_path, base_prefs(), FA_DISPATCH_TIMEOUT_TIER="patient",
                   FA_DISPATCH_ATTEMPT_TIMEOUT_S="420")
    Stub(monkeypatch, {("p1", "m1"): [("fail", "timed out after 420s (this attempt's budget)")],
                       ("p4", "m4"): [("fail", "timed out after 420s (this attempt's budget)")]})
    rc, out, err = run_capture({"prompt": "x"}, env)
    assert rc == 1
    assert "caller cap FA_DISPATCH_ATTEMPT_TIMEOUT_S=420s is tighter than tier patient (1800s)" in err, err
    assert "cut at caller cap 420s; tier patient allows 1800s" in err, err
    assert "cap_note" in err_envelope(err), err
    assert out.strip() == "", "failure keeps stdout empty (error envelope is stderr)"


def test_ok_envelope_carries_cap_note(monkeypatch, tmp_path):
    env = make_env(tmp_path, base_prefs(), FA_DISPATCH_TIMEOUT_TIER="patient",
                   FA_DISPATCH_ATTEMPT_TIMEOUT_S="420")
    Stub(monkeypatch, {("p1", "m1"): [("fail", "timed out after 420s (this attempt's budget)")],
                       ("p4", "m4"): [("ok", "answer")]})
    rc, out, err = run_capture({"prompt": "x"}, env)
    assert rc == 0, out
    assert "caller cap FA_DISPATCH_ATTEMPT_TIMEOUT_S=420s is tighter than tier patient (1800s)" in err, err
    assert "cap_note" in json.loads(out), out


def test_no_flag_without_override(monkeypatch, tmp_path):
    env = make_env(tmp_path, base_prefs(), FA_DISPATCH_TIMEOUT_TIER="patient")
    Stub(monkeypatch, {("p1", "m1"): [("fail", "timed out after 1800s")],
                       ("p4", "m4"): [("fail", "timed out after 1800s")]})
    rc, out, err = run_capture({"prompt": "x"}, env)
    assert rc == 1
    assert "caller cap" not in err, err
    assert "cut at caller cap" not in err, err
    assert "cap_note" not in err_envelope(err)
    assert out.strip() == ""


def test_no_flag_when_override_not_tighter(monkeypatch, tmp_path):
    env = make_env(tmp_path, base_prefs(), FA_DISPATCH_TIMEOUT_TIER="patient",
                   FA_DISPATCH_ATTEMPT_TIMEOUT_S="2000")   # 2000 >= patient 1800
    Stub(monkeypatch, {("p1", "m1"): [("fail", "boom")],
                       ("p4", "m4"): [("fail", "boom")]})
    rc, out, err = run_capture({"prompt": "x"}, env)
    assert rc == 1
    assert "caller cap" not in err, err
    assert "cap_note" not in err_envelope(err)
    assert out.strip() == ""


def test_wall_cap_flagged(monkeypatch, tmp_path):
    env = make_env(tmp_path, base_prefs(), FA_DISPATCH_TIMEOUT_TIER="patient",
                   FA_DISPATCH_WALL_S="100")
    Stub(monkeypatch, {("p1", "m1"): [("fail", "boom")], ("p4", "m4"): [("fail", "boom")]})
    rc, out, err = run_capture({"prompt": "x"}, env)
    assert rc == 1
    assert "caller cap FA_DISPATCH_WALL_S=100s is tighter than tier patient (7200s)" in err, err
    assert "cap_note" in err_envelope(err)
    assert out.strip() == ""


def test_equal_to_tier_is_not_flagged(monkeypatch, tmp_path):
    env = make_env(tmp_path, base_prefs(), FA_DISPATCH_TIMEOUT_TIER="patient",
                   FA_DISPATCH_ATTEMPT_TIMEOUT_S="1800")   # == patient attempt_max_s
    Stub(monkeypatch, {("p1", "m1"): [("fail", "boom")], ("p4", "m4"): [("fail", "boom")]})
    rc, out, err = run_capture({"prompt": "x"}, env)
    assert rc == 1
    assert "caller cap" not in err, err
    assert out.strip() == ""


def test_stall_cap_named_in_verdict(monkeypatch, tmp_path):
    env = make_env(tmp_path, base_prefs(), FA_DISPATCH_TIMEOUT_TIER="patient",
                   FA_DISPATCH_STALL_S="50")
    Stub(monkeypatch, {("p1", "m1"): [("fail", "no data for 50s (stall)")],
                       ("p4", "m4"): [("fail", "no data for 50s (stall)")]})
    rc, out, err = run_capture({"prompt": "x"}, env)
    assert rc == 1
    assert "FA_STATUS: LANE_FAILED A stall" in err, err
    assert "cut at caller cap 50s; tier patient allows 600s" in err, err
    assert out.strip() == ""


def test_ok_envelope_without_override_has_no_cap_note(monkeypatch, tmp_path):
    env = make_env(tmp_path, base_prefs())
    Stub(monkeypatch, {("p1", "m1"): [("ok", "answer")], ("p4", "m4"): [("ok", "x")]})
    rc, out, err = run_capture({"prompt": "x"}, env)
    assert rc == 0, out
    assert "cap_note" not in json.loads(out), out
    _ = err


def test_wall_cap_named_when_wall_cap_ends_run(monkeypatch, tmp_path):
    env = make_env(tmp_path, base_prefs(), FA_DISPATCH_TIMEOUT_TIER="patient",
                   FA_DISPATCH_WALL_S="100")
    def _fake_plan(*a, **k):
        _ = (a, k)
        return ("decision_needed", None, [], 1)
    monkeypatch.setattr(fat, "execute_plan", _fake_plan)
    rc, out, err = run_capture({"prompt": "x"}, env)
    assert rc == 1
    assert "FA_STATUS: FAILED wall-clock-cap" in err, err
    assert "cut at caller cap 100s; tier patient allows 7200s" in err, err
    assert out.strip() == ""
