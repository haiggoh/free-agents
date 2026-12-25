#!/usr/bin/env python3
"""Plan A Task 6: paid lanes run only when NAMED or after the paid-fallback opt-in.

Driven through run(), run_background() / --resume and the policy CLI — not only the helper — so
the default wiring is covered (playbook rule 3; Do-not D6: the gate sits where the plan is
built, and --resume, which reloads plan.json instead of rebuilding it, is gated too).
No request to Meta Model API, ever: every dispatch goes through the Stub below.
Settings live in a tmp FREE_AGENTS_CONFIG_DIR (Do-not D5).
"""
import contextlib
import importlib.machinery
import importlib.util
import io
import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
BIN = ROOT / "bin"
sys.path.insert(0, str(BIN))
import session_menu_state as sms  # noqa: E402


def _load(path, name):
    loader = importlib.machinery.SourceFileLoader(name, str(path))
    spec = importlib.util.spec_from_loader(name, loader)
    assert spec is not None and spec.loader is not None
    mod = importlib.util.module_from_spec(spec)
    loader.exec_module(mod)
    return mod


fat = _load(BIN / "free-agent-tool.py", "free_agent_tool_task6")
EMBER = "meta-muse-ember"


def prefs(*extra_paid):
    order = [
        {"id": "A", "kind": "remote", "provider": "p1", "model": "m1", "display": "A",
         "smoke_tested": True, "family": "fa", "roles": ["operator"]},
        {"id": "B", "kind": "remote", "provider": "p4", "model": "m4", "display": "B",
         "smoke_tested": True, "family": "fb", "roles": ["operator"]},
        {"id": EMBER, "kind": "remote", "provider": "meta", "model": "muse-ember-1.1",
         "display": "Meta Muse Ember 1.1 (paid)", "family": "meta", "paid": True,
         "price_per_mtok": {"in": 0.07, "out": 0.35}, "smoke_tested": True,
         "roles": ["operator"]},
        *extra_paid,
    ]
    return {"order": order, "paid_fallback": {
        "wall_clock_cap_s": 3600, "attempt_max_s": 900, "attempt_stall_s": 300,
        "min_attempt_s": 10, "min_real_attempts": 3, "min_providers": 2}}


@pytest.fixture
def cfg(tmp_path, monkeypatch):
    """A tmp settings dir; the live one is never read or written."""
    d = tmp_path / "cfg"
    d.mkdir()
    monkeypatch.setenv(sms.CONFIG_DIR_ENV, str(d))
    monkeypatch.delenv(getattr(sms, "CONFIG_DIR_ENV_ALIAS", "_unset_"), raising=False)
    return d


def opt_in(cfg, on=True):
    assert sms.save_local_registry(cfg, {"paid_fallback_models": on}) is None


def make_env(tmp, prefs_obj, cfg, providers=("p1", "p4", "meta")):
    keys = Path(tmp) / "keys"
    keys.mkdir(exist_ok=True)
    for p in providers:
        (keys / p).write_text("k")
    pf = Path(tmp) / "prefs.json"
    pf.write_text(json.dumps(prefs_obj))
    return {"FA_DISPATCH_PREFS": str(pf), "LA_API_KEYS_DIR": str(keys),
            sms.CONFIG_DIR_ENV: str(cfg),
            "PATH": os.environ.get("PATH", ""), "HOME": os.environ.get("HOME", "")}


class Stub:
    """Records every dispatch; scripted outcome per (provider, model)."""
    def __init__(self, monkeypatch, script):
        self.script = {k: list(v) for k, v in script.items()}
        self.calls = []
        monkeypatch.setattr(fat, "dispatch_entry", self)

    def __call__(self, entry, _prompt, _env, thinking_effort=None, timeout_s=None,
                 stall_s=None, effort=None):
        _ = (_prompt, _env, thinking_effort, timeout_s, stall_s, effort)
        self.calls.append(entry.get("id"))
        out = self.script[(entry.get("provider"), entry.get("model"))].pop(0)
        if out[0] == "ok":
            return out[1]
        raise fat.DispatchFailed(out[1])


FREE_FAIL = {("p1", "m1"): [("fail", "boom A")] * 3, ("p4", "m4"): [("fail", "boom B")] * 3}


def run_capture(input_data, env):
    out, err = io.StringIO(), io.StringIO()
    with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
        rc = fat.run(input_data, env)
    return rc, out.getvalue(), err.getvalue()


def test_off_never_reaches_paid(monkeypatch, tmp_path, cfg):
    env = make_env(tmp_path, prefs(), cfg)
    stub = Stub(monkeypatch, {**FREE_FAIL, ("meta", "muse-ember-1.1"): [("ok", "PAID")]})
    rc, out, _err = run_capture({"prompt": "x"}, env)
    assert rc != 0, out
    assert EMBER not in stub.calls, stub.calls
    assert stub.calls and set(stub.calls) <= {"A", "B"}


def test_on_reaches_paid_last(monkeypatch, tmp_path, cfg):
    opt_in(cfg)
    env = make_env(tmp_path, prefs(), cfg)
    stub = Stub(monkeypatch, {**FREE_FAIL, ("meta", "muse-ember-1.1"): [("ok", "PAID")]})
    rc, out, _err = run_capture({"prompt": "x"}, env)
    assert rc == 0, out
    assert stub.calls[-1] == EMBER and stub.calls.index(EMBER) == len(stub.calls) - 1
    env_out = json.loads(out)
    assert env_out["model_used"] == EMBER and env_out["paid"] is True


def test_free_success_envelope_says_not_paid(monkeypatch, tmp_path, cfg):
    opt_in(cfg)
    env = make_env(tmp_path, prefs(), cfg)
    Stub(monkeypatch, {("p1", "m1"): [("ok", "FREE")]})
    rc, out, _err = run_capture({"prompt": "x"}, env)
    assert rc == 0 and json.loads(out)["paid"] is False


def test_pinned_runs_without_opt_in(monkeypatch, tmp_path, cfg):
    env = make_env(tmp_path, prefs(), cfg)
    stub = Stub(monkeypatch, {("meta", "muse-ember-1.1"): [("ok", "PAID")]})
    rc, out, _err = run_capture({"prompt": "x", "lanes": [EMBER]}, env)
    assert rc == 0, out
    assert stub.calls == [EMBER] and json.loads(out)["paid"] is True


def test_paid_alternate_still_reports_paid(monkeypatch, tmp_path, cfg):
    """An alternate of a paid model (same model, another keyed provider) bills too: the envelope
    must say paid even when the alternate, not the primary, answered."""
    p = prefs()
    ember = next(e for e in p["order"] if e["id"] == EMBER)
    ember["alternates"] = [{"provider": "meta2", "model": "muse-ember-1.1", "smoke_tested": True}]
    env = make_env(tmp_path, p, cfg, providers=("p1", "p4", "meta", "meta2"))
    Stub(monkeypatch, {("meta", "muse-ember-1.1"): [("fail", "primary down")],
                       ("meta2", "muse-ember-1.1"): [("ok", "PAID-ALT")]})
    rc, out, _err = run_capture({"prompt": "x", "lanes": [EMBER]}, env)
    assert rc == 0, out
    got = json.loads(out)
    assert got["model_used"] == f"{EMBER}@meta2" and got["paid"] is True, got


def test_mixed_pin_tries_free_first(monkeypatch, tmp_path, cfg):
    env = make_env(tmp_path, prefs(), cfg)
    stub = Stub(monkeypatch, {("p1", "m1"): [("fail", "boom A")],
                              ("meta", "muse-ember-1.1"): [("ok", "PAID")]})
    rc, out, _err = run_capture({"prompt": "x", "lanes": [EMBER, "A"]}, env)
    assert rc == 0, out
    assert stub.calls == ["A", EMBER], stub.calls


def test_display_switch_does_not_enable_paid_fallback(monkeypatch, tmp_path, cfg):
    """Review Focus 4: a 'show paid providers' style flag is NOT the opt-in."""
    assert sms.save_local_registry(cfg, {"show_paid_providers": True,
                                         "paid_providers": True}) is None
    env = make_env(tmp_path, prefs(), cfg)
    stub = Stub(monkeypatch, {**FREE_FAIL, ("meta", "muse-ember-1.1"): [("ok", "PAID")]})
    rc, _out, _err = run_capture({"prompt": "x"}, env)
    assert rc != 0 and EMBER not in stub.calls, stub.calls


def test_opt_in_without_key_skips_cleanly(monkeypatch, tmp_path, cfg):
    """Review Focus 5: opt-in ON, no Meta key -> Ember skipped, the free failures reported."""
    opt_in(cfg)
    env = make_env(tmp_path, prefs(), cfg, providers=("p1", "p4"))
    stub = Stub(monkeypatch, FREE_FAIL)
    rc, _out, err = run_capture({"prompt": "x"}, env)
    assert rc != 0 and EMBER not in stub.calls
    assert "boom A" in err or "boom B" in err, err
    assert "Traceback" not in err


def test_kept_paid_entries_follow_free_sorted_by_price(cfg):
    plp = _load(BIN / "paid_lane_policy.py", "paid_lane_policy_t6")
    cheap = {"id": "cheap", "paid": True, "price_per_mtok": {"in": 0.01, "out": 0.02}}
    dear = {"id": "dear", "paid": True, "price_per_mtok": {"in": 0.5, "out": 1.0}}
    order = [dear, {"id": "A"}, cheap, {"id": "B"}]
    assert [e["id"] for e in plp.apply_paid_gate(order, None, True)] == ["A", "B", "cheap", "dear"]
    assert [e["id"] for e in plp.apply_paid_gate(order, None, False)] == ["A", "B"]
    # pins only govern PAID entries here; narrowing free entries to the pins is candidates()'s
    # lanes filter (covered end-to-end by test_mixed_pin_tries_free_first)
    assert [e["id"] for e in plp.apply_paid_gate(order, ["dear", "A"], False)] == ["A", "B", "dear"]


def _cli(*args, cfg):
    env = {**os.environ, sms.CONFIG_DIR_ENV: str(cfg)}
    return subprocess.run([sys.executable, str(BIN / "paid_lane_policy.py"), *args],
                          capture_output=True, text=True, env=env)


def test_cli_set_requires_yes(cfg):
    plp = _load(BIN / "paid_lane_policy.py", "paid_lane_policy_cli")
    assert _cli("--help", cfg=cfg).returncode == 0
    assert _cli("--bogus", cfg=cfg).returncode == 2
    r = _cli("set", "1", cfg=cfg)
    assert r.returncode == 2, r
    assert "Allow paid models as fallback?" in r.stdout and "Meta Muse Ember 1.1" in r.stdout
    assert plp.paid_fallback_enabled({sms.CONFIG_DIR_ENV: str(cfg)}) is False  # nothing saved
    assert _cli("set", "1", "--yes", cfg=cfg).returncode == 0
    assert plp.paid_fallback_enabled({sms.CONFIG_DIR_ENV: str(cfg)}) is True
    assert "ON" in _cli("show", cfg=cfg).stdout
    off = _cli("set", "0", cfg=cfg)
    assert off.returncode == 0 and "Allow paid" not in off.stdout  # turning off needs no consent
    assert plp.paid_fallback_enabled({sms.CONFIG_DIR_ENV: str(cfg)}) is False


def test_unreadable_settings_read_as_off(tmp_path):
    plp = _load(BIN / "paid_lane_policy.py", "paid_lane_policy_bad")
    bad = tmp_path / "bad"
    bad.mkdir()
    (bad / sms.PREFS_NAME).write_text("{not json")
    assert plp.paid_fallback_enabled({sms.CONFIG_DIR_ENV: str(bad)}) is False


def test_background_and_resume_are_gated(monkeypatch, tmp_path, cfg):
    """D6: --background writes a plan without Ember; a hand-edited plan.json that adds Ember
    is skipped by --resume, never dispatched."""
    env = make_env(tmp_path, prefs(), cfg)
    stub = Stub(monkeypatch, {**FREE_FAIL, ("meta", "muse-ember-1.1"): [("ok", "PAID")] * 2})
    rd = tmp_path / "run"
    with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
        fat.run_background({"prompt": "x"}, env, str(rd))
    doc = json.loads((rd / "plan.json").read_text())
    assert EMBER not in [a.get("id") for a in doc["plan"]]
    assert EMBER not in stub.calls
    # tamper: append Ember to the saved plan and clear the events so --resume starts over
    ember = next(e for e in prefs()["order"] if e["id"] == EMBER)
    doc["plan"].append({**ember, "pool": "curated"})
    (rd / "plan.json").write_text(json.dumps(doc))
    (rd / "events.jsonl").write_text("")
    stub.calls.clear()
    with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
        fat.run_background({}, env, str(rd), resume=True)
    assert EMBER not in stub.calls, stub.calls


# --- M3 QC review follow-ups (F2-F6) -------------------------------------------------------

def test_non_numeric_price_never_breaks_the_free_lanes(monkeypatch, tmp_path, cfg):
    """F3: a paid entry with price None / a string must not crash candidates() (that would kill
    the FREE lanes too); an unpriced or badly priced entry sorts after every priced one."""
    opt_in(cfg)
    odd = [{"id": "nullp", "kind": "remote", "provider": "meta", "model": "x1", "paid": True,
            "price_per_mtok": {"in": None}, "smoke_tested": True, "family": "meta",
            "roles": ["operator"]},
           {"id": "strp", "kind": "remote", "provider": "meta", "model": "x2", "paid": True,
            "price_per_mtok": {"in": "cheap"}, "smoke_tested": True, "family": "meta",
            "roles": ["operator"]}]
    env = make_env(tmp_path, prefs(*odd), cfg)
    Stub(monkeypatch, {("p1", "m1"): [("ok", "FREE")]})
    rc, out, err = run_capture({"prompt": "x"}, env)
    assert rc == 0 and "Traceback" not in err, err
    plp = _load(BIN / "paid_lane_policy.py", "paid_lane_policy_f3")
    got = [e["id"] for e in plp.apply_paid_gate(prefs(*odd)["order"], None, True)]
    assert got[:3] == ["A", "B", EMBER] and set(got[3:]) == {"nullp", "strp"}, got
    assert "Meta Muse Ember 1.1" in plp.consent_text(env)


def test_consent_lists_the_roster_the_dispatcher_runs(monkeypatch, tmp_path, cfg):
    """F2: the consent screen resolves the roster exactly like load_preferences():
    FA_DISPATCH_PREFS, else the local overlay, else the shipped file."""
    plp = _load(BIN / "paid_lane_policy.py", "paid_lane_policy_f2")
    assert plp._ROSTER_LOCAL == fat.PREFS_LOCAL and plp._ROSTER == fat.PREFS_SHIPPED
    overlay = tmp_path / "overlay.json"
    overlay.write_text(json.dumps({"order": [{"id": "ov", "display": "Overlay Only (paid)",
                                              "paid": True, "price_per_mtok": {"in": 1, "out": 2}}]}))
    monkeypatch.setattr(plp, "_ROSTER_LOCAL", overlay)
    text = plp.consent_text({sms.CONFIG_DIR_ENV: str(cfg)})
    assert "Overlay Only" in text and "Muse Ember" not in text, text


def test_unreadable_roster_refuses_to_turn_on(tmp_path, cfg):
    """F2: consent to a roster nobody could read is no consent — Yes saves nothing."""
    plp = _load(BIN / "paid_lane_policy.py", "paid_lane_policy_f2b")
    for bad in ("{not json", None):
        pf = tmp_path / "bad-prefs.json"
        if bad is None:
            pf.unlink(missing_ok=True)
        else:
            pf.write_text(bad)
        env = {sms.CONFIG_DIR_ENV: str(cfg), "FA_DISPATCH_PREFS": str(pf)}
        assert "could not be read" in plp.consent_text(env)
        assert plp.set_enabled(True, env)  # an error message
        assert plp.paid_fallback_enabled(env) is False
        assert plp.set_enabled(False, env) is None  # turning OFF always works
    r = subprocess.run([sys.executable, str(BIN / "paid_lane_policy.py"), "set", "1", "--yes"],
                       capture_output=True, text=True,
                       env={**os.environ, sms.CONFIG_DIR_ENV: str(cfg),
                            "FA_DISPATCH_PREFS": str(tmp_path / "bad-prefs.json")})
    assert r.returncode == 1 and plp.paid_fallback_enabled({sms.CONFIG_DIR_ENV: str(cfg)}) is False


def test_resume_keeps_a_pinned_paid_lane_through_the_cli(monkeypatch, tmp_path, cfg):
    """F4 + F5: the pins persist in plan.json, so --resume (through main()'s real parser and
    seam) still runs a pinned paid lane with the opt-in OFF — and still skips an unpinned one."""
    env = make_env(tmp_path, prefs(), cfg)
    for k, v in env.items():
        monkeypatch.setenv(k, v)
    stub = Stub(monkeypatch, {("meta", "muse-ember-1.1"): [("ok", "PAID")] * 2})
    rd = tmp_path / "run"
    with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
        fat.run_background({"prompt": "x", "lanes": [EMBER]}, env, str(rd))
    assert stub.calls == [EMBER]
    (rd / "events.jsonl").write_text("")  # resume starts over
    (rd / "result.json").unlink(missing_ok=True)
    stub.calls.clear()
    with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
        monkeypatch.setattr(sys, "argv", ["free-agent-tool.py", "--resume", str(rd)])
        fat.main()
    assert stub.calls == [EMBER], stub.calls
    # the other direction: drop the pin from the saved input -> the same entry is skipped
    doc = json.loads((rd / "plan.json").read_text())
    doc["input"] = {k: v for k, v in (doc.get("input") or {}).items() if k != "lanes"}
    (rd / "plan.json").write_text(json.dumps(doc))
    (rd / "events.jsonl").write_text("")
    (rd / "result.json").unlink(missing_ok=True)
    stub.calls.clear()
    with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
        monkeypatch.setattr(sys, "argv", ["free-agent-tool.py", "--resume", str(rd)])
        fat.main()
    assert EMBER not in stub.calls, stub.calls


def test_policy_cli_runs_by_its_own_path(cfg):
    """F6: the documented CLI is executable and runs through its shebang."""
    r = subprocess.run([str(BIN / "paid_lane_policy.py"), "show"], capture_output=True, text=True,
                       env={**os.environ, sms.CONFIG_DIR_ENV: str(cfg)})
    assert r.returncode == 0 and "paid fallback: OFF" in r.stdout, r


def test_shipped_ember_stays_out_until_smoke_tested(tmp_path, cfg):
    """M4 F1: the SHIPPED roster carries Ember with smoke_tested false (Plan A Task 5, D4: no live
    answer, no request to Meta ever). So even with the opt-in ON and a meta key it is not
    dispatched; with FA_DISPATCH_INCLUDE_UNTESTED=1 it is reached, after every free entry."""
    opt_in(cfg)
    shipped = json.loads((ROOT / "config" / "dispatch-preferences.json").read_text())
    ember = next(e for e in shipped["order"] if e["id"] == EMBER)
    assert ember["paid"] is True and ember["smoke_tested"] is False
    keys = tmp_path / "keys"
    keys.mkdir()
    (keys / "meta").write_text("k")
    free = next(e for e in shipped["order"] if e.get("kind") == "remote" and not e.get("paid")
                and e.get("smoke_tested", True))
    (keys / free["provider"]).write_text("k")
    env = {"LA_API_KEYS_DIR": str(keys), sms.CONFIG_DIR_ENV: str(cfg),
           "PATH": os.environ.get("PATH", ""), "HOME": str(tmp_path),
           "FA_STATE_DIR": str(tmp_path / "state"),   # never the real agy (D1): the suite stub
           "AGY_BIN": str(ROOT / "tests" / "fixtures" / "agy-stub.sh")}
    ids = [e["id"] for e in fat.candidates(shipped, env, local_ok=False)]
    assert free["id"] in ids and EMBER not in ids, ids
    ids = [e["id"] for e in fat.candidates(shipped, {**env, "FA_DISPATCH_INCLUDE_UNTESTED": "1"},
                                           local_ok=False)]
    assert free["id"] in ids and ids[-1] == EMBER, ids
