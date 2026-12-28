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
