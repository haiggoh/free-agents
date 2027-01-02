"""Drive the bundled Codex CLI through the real HTTP front and broker callbacks."""
import asyncio
import json
import os
import re
import subprocess
import uuid
from pathlib import Path

from tests import test_fa_broker_codex as harness
from tests.test_fa_broker_codex import FREE, KEY, sms  # noqa: F401
from tests.test_fa_codex_client_contract import bundled_client
from fa_broker import BrokerHooks
from fa_codex_provider import render


broker_fixture = harness.broker


def test_tool_resume_and_switch(broker_fixture, tmp_path, monkeypatch):
    srv, seen, unblock, _ = broker_fixture
    unblock.set()
    cli = bundled_client()
    nonce = str(uuid.uuid4())
    (tmp_path / "marker.txt").write_text(nonce)
    state = tmp_path / "state"
    state.mkdir()
    from fa_broker import proc_start
    (state / "broker.key").write_text(KEY)
    (state / "broker.key").chmod(0o600)
    (state / "state.json").write_text(json.dumps(dict(pid=os.getpid(), port=srv.server_port,
                                                      proc_start=proc_start(os.getpid()))))
    door = Path(__file__).resolve().parents[1] / "bin" / "fa-broker"
    config = 'model_provider = "free_agents"\n' + render(srv.server_port, door)
    (tmp_path / "config.toml").write_text(config)
    env = dict(HOME=str(tmp_path), CODEX_HOME=str(tmp_path), PATH=os.environ["PATH"],
               FA_BROKER_STATE_DIR=str(state))
    app = srv.app
    hooks = BrokerHooks()
    monkeypatch.setattr(hooks, "_runtime", lambda: (app.routes, False, KEY, app.ledger_path))

    def reply(data):
        # Exercise the actual callbacks which the production LiteLLM process invokes.
        path, _, headers = seen[-1]
        data["proxy_server_request"] = {"headers": {"host": headers["Host"]}, "url": path}
        asyncio.run(hooks.async_pre_call_hook(None, None, data, "responses"))
        asyncio.run(hooks.async_log_success_event(data, {}, None, None))
        if len(seen) == 1:
            return dict(type="function_call", name="exec_command", id="fc1", call_id="call1",
                        arguments=json.dumps({"cmd": "/bin/cat marker.txt"}))
        results = [i["output"] for i in data["input"] if i.get("type") == "function_call_output"
                   and i.get("call_id") == "call1"]
        match = re.search(r"[a-f0-9-]{36}", json.dumps(results))
        value = match[0] if match else "missing"
        text = value if len(seen) == 2 else "resumed-" + value
        return dict(type="message", role="assistant", id="m1",
                    content=[dict(type="output_text", text=text)])

    srv.reply = reply

    def run(*args):
        result = subprocess.run([str(cli), "exec", *args], env=env, cwd=tmp_path, capture_output=True,
                                text=True, stdin=subprocess.DEVNULL, timeout=45)
        assert result.returncode == 0, result.stderr[-500:]
        assert "fallback metadata" not in result.stderr
        return [json.loads(line) for line in result.stdout.splitlines()]

    opts = ["--skip-git-repo-check", "--json", "-m", FREE]
    sms.save_temperature(tmp_path, "remote_api_session", "0.0")
    first = run(*opts, "--sandbox", "read-only", "Read marker.txt and return its content")
    assert any(e.get("item", {}).get("exit_code") == 0 and nonce in e["item"]["aggregated_output"]
               for e in first)
    assert first[-1]["type"] == "turn.completed"
    assert any(e.get("item", {}).get("text") == nonce for e in first)
    tid = next(e["thread_id"] for e in first if e["type"] == "thread.started")
    sms.save_temperature(tmp_path, "remote_api_session", "0.7")
    second = run("resume", *opts, tid, "Repeat with resumed- prefix without another tool call")
    assert second[-1]["type"] == "turn.completed"
    assert any(e.get("item", {}).get("text") == "resumed-" + nonce for e in second)
    assert not any(e.get("item", {}).get("type") == "command_execution" for e in second)
    assert [d["temperature"] for _, d, _ in seen] == [0.0, 0.0, 0.7]
    assert app.ledger_path.exists(), "missing broker outcome ledger"
    ledger = [json.loads(line) for line in app.ledger_path.read_text().splitlines()]
    assert [(r["route"], r["kind"], r["status"]) for r in ledger] == [(FREE, "free", 200)] * 3
