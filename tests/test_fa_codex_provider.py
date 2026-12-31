"""Codex reads the provider's own catalog without replacing existing defaults."""
import json
import os
from pathlib import Path
import subprocess

from tests import test_fa_broker_codex as harness
from tests.test_fa_broker_codex import call, FREE, KEY, sms  # noqa: F401
from tests.test_fa_codex_client_contract import bundled_client


broker_fixture = harness.broker


def test_discovery(broker_fixture, tmp_path):
    srv, _, _, rows = broker_fixture
    assert call(srv, endpoint="models", token=KEY).status == 401
    def models():
        return json.loads(call(srv, endpoint="models?client_version=0.180.0").read())["models"]
    assert [m["slug"] for m in models()] == [FREE]
    assert models()[0]["context_window"] == 400000
    sms.save_hidden_providers(tmp_path, ["nvidia"])
    assert models() == []
    sms.save_hidden_providers(tmp_path, [])
    assert len(models()) == 1
    original = list(rows)
    rows.clear()
    assert call(srv, {}, "refresh", token="wrong").status == 401
    assert len(models()) == 1
    assert call(srv, {}, "refresh").status == 200
    assert not models()
    assert call(srv, dict(model=FREE, input="stale")).status == 403
    rows.extend(original)
    assert call(srv, {}, "refresh").status == 200
    assert len(models()) == 1


def test_installed_provider(broker_fixture, tmp_path):
    from fa_broker import proc_start
    from fa_broker_codex import credential
    srv, seen, unblock, _ = broker_fixture
    unblock.set()
    door = Path(__file__).resolve().parents[1] / "bin" / "fa-broker"
    state = tmp_path / "test broker"
    state.mkdir(mode=0o700)
    (state / "broker.key").write_text(KEY)
    (state / "broker.key").chmod(0o600)
    (state / "state.json").write_text(json.dumps(dict(pid=os.getpid(), port=srv.server_port,
        proc_start=proc_start(os.getpid()), ready=True, started_at=0, strict_free=False)))
    env = dict(HOME=str(tmp_path), CODEX_HOME=str(tmp_path), PATH=os.environ["PATH"],
               FA_BROKER_STATE_DIR=str(state))
    def run(*args):
        return subprocess.run([str(door), "codex", *args], capture_output=True, env=env, text=True)
    config = tmp_path / "config.toml"
    src = 'model_provider = "other"\n[model_providers.other]\nname="Other"\nbase_url="http://127.0.0.1:9"\n'
    config.write_text(src)
    output = tmp_path / "provider.toml"
    assert run("--help").returncode == 0
    assert run("render", "--oops").returncode == 2
    res = run("render", "--out", str(output))
    assert res.returncode == 0, res.stderr
    assert config.read_text() == src
    snippet = output.read_text()
    assert "model_provider =" not in snippet
    assert KEY not in snippet and credential(KEY) not in snippet
    assert run("render", "--out", str(output)).returncode != 0
    assert run("status").returncode == 0
    assert run("auth").stdout == credential(KEY)
    (state / "broker.key").chmod(0o644)
    assert run("auth").returncode != 0
    (state / "broker.key").chmod(0o600)
    assert run("refresh").returncode == 0
    config.write_text(src + snippet)
    result = subprocess.run([str(bundled_client()), "exec", "--skip-git-repo-check",
                             "--sandbox", "read-only", "--ephemeral", "-c", 'model_provider="free_agents"',
                             "-c", "model_providers.free_agents.stream_max_retries=0", "-m", FREE, "Say OK"], cwd=tmp_path, env=env, stdin=subprocess.DEVNULL,
                            capture_output=True, text=True, timeout=40)
    # Recording upstream deliberately stops before a complete model response.
    assert seen, result.stderr[-600:]
    assert seen[0][1]["model"] == FREE
    assert "fallback metadata" not in result.stderr, result.stderr[-1100:]
    assert config.read_text() == src + snippet
