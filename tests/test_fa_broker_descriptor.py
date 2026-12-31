"""0.105.34: the broker publishes a local-proxy descriptor (llm-proxies/<port>.json) so a cost
tracker can tell which gateway and key a loopback session really pays with. Never a key value."""
import json
import sys
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO / "bin"))
sys.path.insert(0, str(REPO / "tests"))
import fa_broker as fb  # noqa: E402
from test_fa_broker_cli import base_env, run_cli  # noqa: E402


def test_descriptor_names_upstream_profile_and_free_models():
    d = fb.proxy_descriptor(4135, 123, "Sun Dec 28 01:00:00 2026", "https://gw.example.invalid",
                            ["/x/helper", "desktop"], ["claude-free-0a1b2c3d"])
    assert d == {"schema": 1, "name": "free-agents broker", "port": 4135, "pid": 123,
                 "proc_start": "Sun Dec 28 01:00:00 2026",
                 "upstream": {"base_url": "https://gw.example.invalid"},
                 "credential": {"kind": "keyswitch", "profile": "desktop"},
                 "free_models": ["claude-free-0a1b2c3d"]}


def test_a_helper_without_a_profile_argument_is_unknown_never_its_path():
    d = fb.proxy_descriptor(4135, 1, "t", "https://gw.example.invalid", ["/secret/path/helper.sh"], [])
    assert d["credential"] == {"kind": "unknown"}
    assert "/secret/path" not in json.dumps(d)


def test_descriptor_dir_override_set_but_invalid_aborts(monkeypatch, tmp_path):
    monkeypatch.setenv("FA_PROXY_DESCRIPTOR_DIR", str(tmp_path / "missing"))
    with pytest.raises(fb.ConfigError, match="FA_PROXY_DESCRIPTOR_DIR"):
        fb.proxy_descriptor_dir()


def test_descriptor_dir_default_is_xdg_state(monkeypatch, tmp_path):
    monkeypatch.delenv("FA_PROXY_DESCRIPTOR_DIR", raising=False)
    monkeypatch.setenv("XDG_STATE_HOME", str(tmp_path))
    assert fb.proxy_descriptor_dir() == tmp_path / "llm-proxies"


def test_start_writes_the_descriptor_and_stop_removes_it(tmp_path):
    env = base_env(tmp_path)
    ddir = tmp_path / "desc"
    ddir.mkdir()
    env["FA_PROXY_DESCRIPTOR_DIR"] = str(ddir)
    proc = run_cli(["start", "--port", "0"], env)
    assert proc.returncode == 0, proc.stderr
    try:
        port = json.loads((tmp_path / "state" / "state.json").read_text())["port"]
        f = ddir / f"{port}.json"
        d = json.loads(f.read_text())
        fixture = json.loads(Path(env["FA_BROKER_DEFAULT_ENTRY"]).read_text())["inferenceGatewayBaseUrl"]
        assert d["port"] == port and d["upstream"]["base_url"].rstrip("/") == fixture.rstrip("/")
        assert d["pid"] == json.loads((tmp_path / "state" / "state.json").read_text())["pid"]
        raw = f.read_text()
        broker_key = (tmp_path / "state" / "broker.key").read_text().strip()
        for secret in (broker_key, "STUB-KEY", env["FA_BROKER_HELPER"]):
            assert secret not in raw, "a credential or helper path leaked into the descriptor"
        assert oct(f.stat().st_mode & 0o777) == "0o644"
    finally:
        run_cli(["stop"], env)
    assert not (ddir / f"{port}.json").exists(), "stop must remove the descriptor"


# --- M1 QC (out-of-family review, 2026-12-28): each test below was RED before its fix ---

def test_an_empty_descriptor_dir_override_aborts_not_falls_back(monkeypatch):
    monkeypatch.setenv("FA_PROXY_DESCRIPTOR_DIR", "")
    with pytest.raises(fb.ConfigError, match="FA_PROXY_DESCRIPTOR_DIR"):
        fb.proxy_descriptor_dir()


def test_start_with_an_invalid_descriptor_dir_exits_2_before_starting(tmp_path):
    env = base_env(tmp_path)
    env["FA_PROXY_DESCRIPTOR_DIR"] = str(tmp_path / "missing")
    proc = run_cli(["start", "--port", "0"], env)
    assert proc.returncode == 2, proc.stderr[-400:]
    assert "FA_PROXY_DESCRIPTOR_DIR" in proc.stderr
    assert not (tmp_path / "state" / "state.json").exists(), "nothing may start on a bad override"


def _wait_dead(pid: int, seconds: float = 5) -> bool:
    import os, time
    deadline = time.time() + seconds
    while time.time() < deadline:
        try:
            os.kill(pid, 0)
        except ProcessLookupError:
            return True
        time.sleep(0.1)
    return False


def test_a_respawned_front_refreshes_the_descriptor_and_validates_the_override(tmp_path):
    import os, signal
    env = base_env(tmp_path)
    ddir = tmp_path / "desc"
    ddir.mkdir()
    env["FA_PROXY_DESCRIPTOR_DIR"] = str(ddir)
    assert run_cli(["start", "--port", "0"], env).returncode == 0
    try:
        st = json.loads((tmp_path / "state" / "state.json").read_text())
        os.kill(st["pid"], signal.SIGKILL)
        assert _wait_dead(st["pid"])
        bad = dict(env, FA_PROXY_DESCRIPTOR_DIR=str(tmp_path / "missing"))
        r = run_cli(["start", "--port", "0"], bad)
        assert r.returncode == 2, "the reuse-LiteLLM path must validate the override too"
        assert run_cli(["start", "--port", "0"], env).returncode == 0
        st2 = json.loads((tmp_path / "state" / "state.json").read_text())
        assert st2["litellm"]["pid"] == st["litellm"]["pid"], "precondition: this is the front-only path"
        d = json.loads((ddir / f"{st2['port']}.json").read_text())
        assert (d["pid"], d["proc_start"]) == (st2["pid"], st2["proc_start"]), "descriptor still names the dead front"
    finally:
        run_cli(["stop"], env)


def test_stop_leaves_a_descriptor_owned_by_another_broker(tmp_path):
    env = base_env(tmp_path)
    ddir = tmp_path / "desc"
    ddir.mkdir()
    env["FA_PROXY_DESCRIPTOR_DIR"] = str(ddir)
    assert run_cli(["start", "--port", "0"], env).returncode == 0
    port = json.loads((tmp_path / "state" / "state.json").read_text())["port"]
    f = ddir / f"{port}.json"
    d = json.loads(f.read_text())
    d["pid"] = 1  # a newer broker on the same port replaced our file
    f.write_text(json.dumps(d))
    run_cli(["stop"], env)
    assert f.exists(), "stop removed a descriptor it did not write"


@pytest.mark.parametrize("payload", ["null", "[]", "123"])
def test_non_object_json_never_crashes_stop_or_start(monkeypatch, tmp_path, payload, capsys):
    monkeypatch.setenv("FA_PROXY_DESCRIPTOR_DIR", str(tmp_path))
    (tmp_path / "4135.json").write_text(payload)
    fb.remove_proxy_descriptor(4135, 42)  # must not raise
    state = tmp_path / "st"
    state.mkdir()
    (state / "runtime.json").write_text(payload)
    fb._publish_descriptor(state, {"port": 4136, "pid": 1, "proc_start": "t"})  # must not raise
    assert "descriptor not written" in capsys.readouterr().err
