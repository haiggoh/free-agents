#!/usr/bin/env python3
"""Task 3 (shape C): no silent substitution.

The curated ladder order is the authority — role tags no longer reorder it; only a curated
task_exceptions[role].order does (e.g. validator -> GLM above Mistral). Every entry is tagged
pool=curated|unvetted. A dispatch that pins "lanes" never crosses into the unvetted pool
unless FA_DISPATCH_ALLOW_UNVETTED=1; otherwise it ends with FA_STATUS: FAILED pool-boundary.
The envelope always records requested / served_by / pool / substituted (additive; old fields
content/model_used/route/attempts stay). Same stub pattern as test_dispatch_fallback.py.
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


fat = _load(BIN, "free_agent_tool_task3")

LOCAL_L1 = {"id": "local-l1", "kind": "local", "alias": "l1", "display": "L1 (local)",
            "family": "local", "roles": [], "smoke_tested": True}


def base_prefs():
    return {"order": [
        {"id": "A", "kind": "remote", "provider": "p1", "model": "m1", "display": "A",
         "smoke_tested": True, "family": "fa", "roles": ["operator"]},
        {"id": "B", "kind": "remote", "provider": "p2", "model": "m2", "display": "B",
         "smoke_tested": True, "family": "fb", "roles": ["validator"]},
        {"id": "C", "kind": "remote", "provider": "p3", "model": "m3", "display": "C",
         "smoke_tested": True, "family": "fc", "roles": []},
    ], "task_exceptions": {"validator": {"order": ["B", "A"], "evidence": "test fixture"}},
        "paid_fallback": {"wall_clock_cap_s": 3600, "attempt_max_s": 900,
                          "attempt_stall_s": 300, "min_attempt_s": 10,
                          "min_real_attempts": 3, "min_providers": 2}}


def make_env(tmp, prefs_obj, providers=("p1", "p2", "p3"), **extra):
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


def with_local(monkeypatch):
    monkeypatch.setattr(fat, "local_fallback_entries", lambda env, role=None: [dict(LOCAL_L1)])
    monkeypatch.setattr(fat, "local_on_disk", lambda alias: True)


class Stub:
    def __init__(self, monkeypatch, script):
        self.script = {k: list(v) for k, v in script.items()}
        self.calls = []
        monkeypatch.setattr(fat, "dispatch_entry", self)

    def __call__(self, entry, _prompt, _env, thinking_effort=None, timeout_s=None,
                 stall_s=None, effort=None):
        _ = (_prompt, _env, thinking_effort, timeout_s, stall_s, effort)
        key = (entry.get("provider"), entry.get("model"))
        self.calls.append(entry.get("id"))
        out = self.script[key].pop(0)
        if out[0] == "ok":
            return out[1]
        raise fat.DispatchFailed(out[1])

    def ids(self):
        return list(self.calls)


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


def test_role_filters_without_reordering_without_task_exception(monkeypatch, tmp_path):
    # obs 0162: role filters the default lane list (B is validator-only, drops out for
    # operator); the kept entries keep their curated relative order. C's empty roles list
    # stays eligible.
    env = make_env(tmp_path, base_prefs())
    ids = [e["id"] for e in fat.candidates(base_prefs(), env, local_ok=lambda a: True,
                                           role="operator")]
    assert ids == ["A", "C"], ids


def test_task_exception_reorders_only_listed_ids(monkeypatch, tmp_path):
    # obs 0162 filter first (A is operator-only, drops out for validator), then the curated
    # exception refills B ahead of the remaining listed ids; C (empty roles) stays put.
    env = make_env(tmp_path, base_prefs())
    ids = [e["id"] for e in fat.candidates(base_prefs(), env, local_ok=lambda a: True,
                                           role="validator")]
    assert ids == ["B", "C"], ids


def test_task_exception_refills_in_place_never_hoists(monkeypatch, tmp_path):
    # R2 from the independent review: Gemini stays FIRST for stateless dispatches while its
    # quota lasts; the QC exception (GLM above Mistral) must refill the slots those ids already
    # occupy, not hoist them ahead of everything else
    prefs = base_prefs()
    prefs["order"] = [
        {"id": "G", "kind": "remote", "provider": "p1", "model": "m1", "smoke_tested": True,
         "family": "google", "roles": ["validator"]},
        {"id": "M", "kind": "remote", "provider": "p2", "model": "m2", "smoke_tested": True,
         "family": "mistral", "roles": ["validator"]},
        {"id": "B", "kind": "remote", "provider": "p3", "model": "m3", "smoke_tested": True,
         "family": "zhipu", "roles": ["validator"]},
        {"id": "S", "kind": "remote", "provider": "p4", "model": "m4", "smoke_tested": True,
         "family": "stepfun", "roles": ["validator"]},
    ]
    prefs["task_exceptions"] = {"validator": {"order": ["B", "M"], "evidence": "fixture"}}
    env = make_env(tmp_path, prefs, providers=("p1", "p2", "p3", "p4"))
    ids = [e["id"] for e in fat.candidates(prefs, env, local_ok=lambda a: True, role="validator")]
    assert ids == ["G", "B", "M", "S"], ids   # G keeps slot 0; B and M swap within their slots


def test_entries_tagged_with_pool(monkeypatch, tmp_path):
    env = make_env(tmp_path, base_prefs())
    with_local(monkeypatch)
    order = fat.candidates(base_prefs(), env, local_ok=lambda a: True, local_fallback=True)
    pools = {e["id"]: e.get("pool") for e in order}
    assert pools == {"A": "curated", "B": "curated", "C": "curated", "local-l1": "unvetted"}, pools


def test_pinned_lanes_end_at_pool_boundary(monkeypatch, tmp_path):
    env = make_env(tmp_path, base_prefs())
    with_local(monkeypatch)
    stub = Stub(monkeypatch, {("p1", "m1"): [("fail", "boom")], (None, None): [("ok", "local")]})
    rc, out, err = run_capture({"prompt": "x", "lanes": ["A"]}, env)
    assert rc == 1
    assert stub.ids() == ["A"], stub.ids()          # the unvetted local was never attempted
    assert "FA_STATUS: FAILED pool-boundary" in err, err
    env_err = err_envelope(err)
    assert env_err["requested"] == ["A"], env_err
    assert out.strip() == ""


def test_pinned_opt_in_crosses_and_reports_substituted(monkeypatch, tmp_path):
    env = make_env(tmp_path, base_prefs(), FA_DISPATCH_ALLOW_UNVETTED="1")
    with_local(monkeypatch)
    Stub(monkeypatch, {("p1", "m1"): [("fail", "boom")], (None, None): [("ok", "local answer")]})
    rc, out, err = run_capture({"prompt": "x", "lanes": ["A"]}, env)
    assert rc == 0, out
    result = json.loads(out)
    assert result["served_by"] == "local-l1"
    assert result["pool"] == "unvetted"
    assert result["substituted"] is True
    assert result["requested"] == ["A"]


def test_unpinned_dispatch_keeps_unvetted_last_resort(monkeypatch, tmp_path):
    env = make_env(tmp_path, base_prefs())
    with_local(monkeypatch)
    Stub(monkeypatch, {("p1", "m1"): [("fail", "boom")], ("p2", "m2"): [("fail", "boom")],
                       ("p3", "m3"): [("fail", "boom")], (None, None): [("ok", "local answer")]})
    rc, out, err = run_capture({"prompt": "x"}, env)
    assert rc == 0, out
    result = json.loads(out)
    assert result["pool"] == "unvetted" and result["substituted"] is True
    assert result["requested"] is None


def test_envelope_keeps_old_fields_and_adds_new(monkeypatch, tmp_path):
    env = make_env(tmp_path, base_prefs())
    Stub(monkeypatch, {("p1", "m1"): [("ok", "answer")], ("p2", "m2"): [("ok", "x")],
                       ("p3", "m3"): [("ok", "x")]})
    rc, out, err = run_capture({"prompt": "x"}, env)
    assert rc == 0, out
    result = json.loads(out)
    for field in ("content", "model_used", "route", "attempts"):
        assert field in result, field
    for field in ("requested", "served_by", "pool", "substituted"):
        assert field in result, field
    assert result["pool"] == "curated" and result["substituted"] is False


def test_unknown_lane_is_refused_loudly(monkeypatch, tmp_path):
    env = make_env(tmp_path, base_prefs())
    Stub(monkeypatch, {("p1", "m1"): [("ok", "x")], ("p2", "m2"): [("ok", "x")],
                       ("p3", "m3"): [("ok", "x")]})
    rc, out, err = run_capture({"prompt": "x", "lanes": ["nope"]}, env)
    assert rc == 1
    assert "match no curated dispatch entry" in err, err
    assert out.strip() == ""


def test_pinned_background_dispatch_never_crosses_the_pool_boundary(monkeypatch, tmp_path):
    """free-agent-dispatch-ladder (2026-12-14): --background used to ignore `lanes` and
    always append the unvetted local pool, so a pinned-but-exhausted validator dispatch was
    silently served by an unvetted local (local-kat-coder-optiq incident). Now the pinned
    background plan contains ONLY the pinned curated entry and ends FAILED pool-boundary."""
    env = make_env(tmp_path, base_prefs())
    with_local(monkeypatch)
    stub = Stub(monkeypatch, {("p1", "m1"): [("fail", "boom")], (None, None): [("ok", "local")]})
    run_dir = tmp_path / "run"
    run_dir.mkdir()
    out, err = io.StringIO(), io.StringIO()
    with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
        rc = fat.run_background({"prompt": "x", "lanes": ["A"]}, env, str(run_dir))
    assert rc == 5, (rc, out.getvalue(), err.getvalue())
    assert stub.ids() == ["A"], stub.ids()      # the unvetted local was never attempted
    plan = json.loads((run_dir / "plan.json").read_text())["plan"]
    assert [e["id"] for e in plan] == ["A"], plan   # no unvetted entry in the plan at all
    assert "FA_STATUS: FAILED pool-boundary" in err.getvalue(), err.getvalue()
    result = json.loads((run_dir / "result.json").read_text())
    assert result["reason"] == "pool-boundary", result


def test_pinned_background_with_opt_in_crosses_and_reports(monkeypatch, tmp_path):
    """FA_DISPATCH_ALLOW_UNVETTED=1 still explicitly opts a pinned background dispatch into
    the unvetted pool, and the envelope says so."""
    env = make_env(tmp_path, base_prefs(), FA_DISPATCH_ALLOW_UNVETTED="1")
    with_local(monkeypatch)
    Stub(monkeypatch, {("p1", "m1"): [("fail", "boom")], (None, None): [("ok", "local answer")]})
    run_dir = tmp_path / "run"
    run_dir.mkdir()
    out, err = io.StringIO(), io.StringIO()
    with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
        rc = fat.run_background({"prompt": "x", "lanes": ["A"]}, env, str(run_dir))
    assert rc == 0, (rc, out.getvalue(), err.getvalue())
    result = json.loads(out.getvalue())
    assert result["served_by"] == "local-l1" or result.get("model_used") == "local-l1", result
    assert result["pool"] == "unvetted", result
