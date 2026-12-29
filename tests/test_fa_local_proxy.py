"""0.105.36: a loopback ANTHROPIC_BASE_URL is not always a free lane. The broker forwards paid models
to the gateway and publishes llm-proxies/<port>.json (0.105.34); while that descriptor is live, every
free-agents check that means "this session costs nothing" must read the session as PAID. Checks that
mean "the endpoint is on this machine" (guard-own-endpoint, remote_http, lane_mark) are untouched."""
import importlib.util
import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "bin"))
URL = "http://127.0.0.1:4135"


def _load(name, path):
    spec = importlib.util.spec_from_file_location(name, path)
    assert spec and spec.loader
    mod = importlib.util.module_from_spec(spec)
    sys.modules[name] = mod  # dataclasses in a hook need it registered
    spec.loader.exec_module(mod)
    return mod


def _start(pid):
    out = subprocess.run(["ps", "-o", "lstart=", "-p", str(pid)], capture_output=True, text=True,
                         env={**os.environ, "LC_ALL": "C"}).stdout
    return "_".join(out.split())


@pytest.fixture
def ddir(tmp_path, monkeypatch):
    d = tmp_path / "llm-proxies"
    d.mkdir()
    monkeypatch.setenv("FA_PROXY_DESCRIPTOR_DIR", str(d))
    monkeypatch.setenv("ANTHROPIC_BASE_URL", URL)
    return d


def live(d, port=4135, **over):
    desc = {"schema": 1, "name": "free-agents broker", "port": port, "pid": os.getpid(),
            "proc_start": _start(os.getpid()), "upstream": {"base_url": "https://gw.example.invalid"},
            "credential": {"kind": "keyswitch", "profile": "desktop"}, "free_models": ["claude-free-x"]}
    desc.update(over)
    (d / f"{port}.json").write_text(json.dumps(desc))


# --- the reader -----------------------------------------------------------------------------------

def test_a_live_descriptor_is_a_paid_proxy(ddir):
    lp = _load("fa_local_proxy", ROOT / "bin" / "fa_local_proxy.py")
    live(ddir)
    assert lp.paid_proxy(URL) is not None
    assert lp.paid_proxy("http://localhost:4135/v1?x=1") is not None


@pytest.mark.parametrize("over", [{"schema": 2}, {"port": 1}, {"pid": 2 ** 22 + 7},
                                  {"proc_start": "Mon_Jan_1_00:00:00_2001"},
                                  {"upstream": {"base_url": "http://127.0.0.1:9"}},
                                  {"upstream": {"base_url": "file:///x"}}])
def test_stale_or_malformed_descriptors_are_not_paid(ddir, over):
    lp = _load("fa_local_proxy", ROOT / "bin" / "fa_local_proxy.py")
    live(ddir, **over)
    assert lp.paid_proxy(URL) is None


@pytest.mark.parametrize("payload", ["null", "[]", "{bad"])
def test_garbage_is_not_paid_never_a_crash(ddir, payload):
    lp = _load("fa_local_proxy", ROOT / "bin" / "fa_local_proxy.py")
    (ddir / "4135.json").write_text(payload)
    assert lp.paid_proxy(URL) is None


def test_non_loopback_or_portless_urls_never_touch_disk(monkeypatch, tmp_path):
    lp = _load("fa_local_proxy", ROOT / "bin" / "fa_local_proxy.py")
    monkeypatch.setenv("FA_PROXY_DESCRIPTOR_DIR", str(tmp_path / "missing"))  # would fail if read
    for u in ("https://gw.example.invalid", "", None, "http://127.0.0.1"):
        assert lp.paid_proxy(u) is None


def test_an_invalid_dir_override_is_not_paid_and_is_named(monkeypatch, tmp_path, capsys):
    lp = _load("fa_local_proxy", ROOT / "bin" / "fa_local_proxy.py")
    for bad in (str(tmp_path / "missing"), ""):
        monkeypatch.setenv("FA_PROXY_DESCRIPTOR_DIR", bad)
        assert lp.paid_proxy(URL) is None
    assert "FA_PROXY_DESCRIPTOR_DIR" in capsys.readouterr().err


# --- the five sites -------------------------------------------------------------------------------

def test_offload_nudge_reads_a_broker_session_as_paid(ddir):
    hook = _load("offload_nudge_lp", ROOT / "hooks" / "offload-nudge.py")
    assert hook.is_free_session(URL) is True, "precondition: no descriptor -> free"
    live(ddir)
    assert hook.is_free_session(URL) is False


def test_cloud_agent_intercept_and_plan_route_guard_agree_it_is_paid(ddir):
    intercept = _load("cai_lp", ROOT / "hooks" / "cloud-agent-intercept.py")
    guard = _load("prg_lp", ROOT / "hooks" / "plan-route-guard.py")
    assert intercept.is_free_session(URL) is True and guard._is_free(URL) is True
    live(ddir)
    assert intercept.is_free_session(URL) is False
    assert guard._is_free(URL) is False


def test_local_only_policy_reads_a_broker_session_as_cloud(ddir):
    lop = _load("lop_lp", ROOT / "bin" / "local_only_policy.py")
    env = {"ANTHROPIC_BASE_URL": URL, "FA_PROXY_DESCRIPTOR_DIR": str(ddir)}
    assert lop.session_kind(env) == "local", "precondition: port 4135 is outside the free band"
    live(ddir)
    assert lop.session_kind(env) == "cloud"
    assert lop.session_kind({**env, "ANTHROPIC_BASE_URL": "http://127.0.0.1:4142"}) == "remote"


def test_eligibility_probe_does_not_refuse_a_broker_session_as_a_free_lane(ddir):
    fp = _load("fep_lp", ROOT / "bin" / "fa-eligibility-probe.py")
    assert fp._localhost(URL) is True
    live(ddir)
    assert fp._localhost(URL) is False


# --- QC (out-of-family review, 2026-12-28) --------------------------------------------------------

@pytest.mark.parametrize("up", ["http://127.0.0.2:8080", "http://[::ffff:127.0.0.1]:8080", "http://localhost.:8080",
                                "http://[::1]:9"])
def test_every_loopback_spelling_of_the_upstream_is_rejected(ddir, up):
    lp = _load("fa_local_proxy", ROOT / "bin" / "fa_local_proxy.py")
    live(ddir, upstream={"base_url": up})
    assert lp.paid_proxy(URL) is None


@pytest.mark.parametrize("url,env", [(123, None), (URL, {"FA_PROXY_DESCRIPTOR_DIR": None}),
                                     (URL, {"XDG_STATE_HOME": 123})])
def test_paid_proxy_never_raises(url, env):
    lp = _load("fa_local_proxy", ROOT / "bin" / "fa_local_proxy.py")
    assert lp.paid_proxy(url, env) is None


def test_the_default_xdg_dir_is_read(tmp_path, monkeypatch):
    lp = _load("fa_local_proxy", ROOT / "bin" / "fa_local_proxy.py")
    d = tmp_path / "llm-proxies"
    d.mkdir()
    live(d)
    assert lp.paid_proxy(URL, {"XDG_STATE_HOME": str(tmp_path)}) is not None


def test_a_zombie_writer_is_not_paid(ddir, monkeypatch):
    lp = _load("fa_local_proxy", ROOT / "bin" / "fa_local_proxy.py")
    live(ddir)
    real = lp.subprocess.run

    def zombie(argv, **kw):
        r = real(argv, **kw)
        r.stdout = "Z " + " ".join(r.stdout.split()[1:])
        return r
    monkeypatch.setattr(lp.subprocess, "run", zombie)
    assert lp.paid_proxy(URL) is None


def test_hooks_pass_the_callers_env_to_the_reader(tmp_path, monkeypatch):
    """decide(payload, env) / probe(env=…) must read env's descriptor dir, not os.environ's."""
    empty = tmp_path / "empty"
    empty.mkdir()
    monkeypatch.setenv("FA_PROXY_DESCRIPTOR_DIR", str(empty))  # the process env: no descriptor
    d = tmp_path / "llm-proxies"
    d.mkdir()
    live(d)
    env = {"ANTHROPIC_BASE_URL": URL, "FA_PROXY_DESCRIPTOR_DIR": str(d)}
    intercept = _load("cai_env", ROOT / "hooks" / "cloud-agent-intercept.py")
    guard = _load("prg_env", ROOT / "hooks" / "plan-route-guard.py")
    nudge = _load("on_env", ROOT / "hooks" / "offload-nudge.py")
    fp = _load("fep_env", ROOT / "bin" / "fa-eligibility-probe.py")
    assert intercept.is_free_session(URL, env) is False
    assert guard._is_free(URL, env) is False
    assert nudge.is_free_session(URL, env) is False
    assert fp._localhost(URL, env) is False


@pytest.mark.parametrize("hook,fn", [("cloud-agent-intercept.py", "is_free_session"),
                                     ("plan-route-guard.py", "_is_free"), ("offload-nudge.py", "is_free_session")])
def test_a_broken_reader_falls_back_to_the_old_rule_never_a_crash(ddir, monkeypatch, hook, fn):
    mod = _load("broken_" + fn + hook[:4], ROOT / "hooks" / hook)
    live(ddir)
    broken = type(sys)("fa_local_proxy")
    broken.paid_proxy = lambda *a, **k: 1 / 0
    monkeypatch.setitem(sys.modules, "fa_local_proxy", broken)
    assert getattr(mod, fn)(URL) is True, "reader error: the old loopback rule (free), no exception"
