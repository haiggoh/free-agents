#!/usr/bin/env python3
"""Task 6 (ladder hygiene): curated exclusions — an excluded id never appears in candidates()
or --list as available, its reason is shown in --list, and pinning it via "lanes" is refused
(it is not a curated entry any more). Same stub pattern as test_dispatch_fallback.py."""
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


fat = _load(BIN, "free_agent_tool_task6")


def base_prefs():
    return {"order": [
        {"id": "A", "kind": "remote", "provider": "p1", "model": "m1", "display": "A",
         "smoke_tested": True, "family": "fa", "roles": ["operator"]},
        {"id": "X", "kind": "remote", "provider": "p9", "model": "mx", "display": "X",
         "smoke_tested": True, "family": "fx", "roles": ["validator"]},
    ], "exclusions": [
        {"id": "X", "reason": "test fixture: ri-picked-up-92-style incident, user decision"},
    ], "paid_fallback": {"wall_clock_cap_s": 3600, "attempt_max_s": 900,
                         "attempt_stall_s": 300, "min_attempt_s": 10,
                         "min_real_attempts": 3, "min_providers": 2}}


def make_env(tmp, prefs_obj, providers=("p1", "p9"), **extra):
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


def list_capture(env):
    out = io.StringIO()
    with contextlib.redirect_stdout(out):
        rc = fat.list_order(env)
    return rc, out.getvalue()


def test_excluded_id_never_a_candidate(monkeypatch, tmp_path):
    env = make_env(tmp_path, base_prefs())
    ids = [e["id"] for e in fat.candidates(base_prefs(), env, local_ok=lambda a: True)]
    assert ids == ["A"], ids


def test_list_shows_exclusion_with_reason(monkeypatch, tmp_path):
    env = make_env(tmp_path, base_prefs())
    rc, out = list_capture(env)
    assert rc == 0
    assert "X" in out and "excluded" in out and "ri-picked-up-92-style" in out, out
    assert "✓ available" in out and "A" in out


def test_session_fallbacks_never_contain_excluded_models():
    # T6-1: the user's 2026-12-07 decision covers SESSIONS too — a throttled free session's
    # proxy must never fall over to an excluded model. Derived from prefs.exclusions, not literal.
    prefs = json.loads((ROOT / "config" / "dispatch-preferences.json").read_text())
    excluded = {x.get("model") or x["id"] for x in prefs.get("exclusions", [])}
    for entry in prefs["session_fallbacks"]["order"]:
        model = entry.get("model", "")
        assert not any(frag in model for frag in excluded), (entry, excluded)
        # 2026-12-21 (user decision + adversarial review finding): the ban narrows to the id the
        # 2026-12-07 exclusion actually named (nvidia/nemotron-3-ultra-550b-a55b) — the previous
        # whole-"nemotron" fragment ban over-reached to every Nemotron generation.
        assert "nemotron-3-ultra" not in model.lower(), entry


def test_pinning_an_excluded_id_is_refused(monkeypatch, tmp_path):
    env = make_env(tmp_path, base_prefs())
    Stub(monkeypatch, {("p1", "m1"): [("ok", "x")], ("p9", "mx"): [("ok", "x")]})
    rc, out, err = run_capture({"prompt": "x", "lanes": ["X"]}, env)
    assert rc == 1
    assert "excluded from the dispatch ladder" in err, err
    assert out.strip() == ""
