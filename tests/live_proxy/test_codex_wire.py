"""Verify the actual Responses -> NVIDIA adapter output and production callback."""
import json
import os
from pathlib import Path
import subprocess
import time
from dataclasses import asdict, replace

import pytest

from tests import test_fa_broker_codex as harness
from tests.test_fa_broker_codex import call, FREE, KEY, sms


broker_fixture = harness.broker


@pytest.mark.parametrize("model", ["test/large", "test/nemotron"])
def test_codex_wire(broker_fixture, tmp_path, fake_upstream, live_proxy, monkeypatch, model):
    srv, _, _, rows = broker_fixture
    rows[0]["model_id"] = model
    monkeypatch.setattr(harness.routes, "provider_limits", lambda: {"nvidia:" + model: {"context": 400000}})
    srv.app.routes[FREE] = replace(srv.app.routes[FREE], upstream="nvidia/" + model)
    upstream = fake_upstream("ok")
    state = tmp_path / "state"
    state.mkdir()
    key = state / "broker.key"
    key.write_text(KEY)
    ledger = state / "ledger.jsonl"
    (state / "runtime.json").write_text(json.dumps(dict(
        routes=[asdict(r) for r in srv.app.routes.values()], key_file=str(key),
        strict_free=True, ledger=str(ledger))))
    config = f"""model_list:
  - model_name: {FREE}
    litellm_params:
      model: nvidia_nim/{model}
      api_base: http://127.0.0.1:{upstream.port}/v1
      api_key: fixture
      num_retries: 0
litellm_settings:
  drop_params: true
  callbacks: [fa_broker.broker_hooks]
general_settings:
  master_key: os.environ/FA_BROKER_KEY
"""
    # Use the real proxy wire adapter, with only test-owned endpoint and credentials.
    for k in list(os.environ):
        if k.endswith(("_KEY", "_TOKEN", "_PASSWORD")):
            monkeypatch.delenv(k)
    proxy = live_proxy(config, {"FA_BROKER_STATE_DIR": str(state), "FA_BROKER_KEY": KEY})
    srv.app.paid_front.internal_port = proxy.port
    sms.save_temperature(tmp_path, "remote_api_session", "0.0")
    sms.save_effort(tmp_path, "remote_api_session", "low")
    res = call(srv, dict(model=FREE, input="hi", stream=False, reasoning={"effort": "high"}), timeout=180)
    assert res.status == 200, res.read()[:250]
    assert res.read()
    hits = upstream.hits()
    assert len(hits) == 1
    if model.endswith("nemotron"):
        assert hits[0]["thinking"] == {"enable_thinking": True}, hits
    else:
        assert hits[0]["effort"] == "low", hits
    assert hits[0]["temperature"] == 0.0
    end = time.monotonic() + 10
    while time.monotonic() < end and not ledger.exists():
        time.sleep(0.05)
    records = [json.loads(line) for line in ledger.read_text().splitlines()]
    assert [(r["kind"], r["route"], r["status"]) for r in records] == [("free", FREE, 200)]


def test_claude_launcher_effort_reaches_provider(fake_upstream, live_proxy, anthropic_stream):
    fake = fake_upstream("ok")
    launcher = Path(__file__).resolve().parents[2] / "bin" / "remote-session.sh"
    params = subprocess.check_output([str(launcher), "--session-params", "nvidia", "test/glm", "low"],
                                     text=True)
    proxy = live_proxy(f"""model_list:
  - model_name: claude-opus-5-5
    litellm_params:
      model: nvidia_nim/test/glm
      api_key: fixture
      api_base: http://127.0.0.1:{fake.port}/v1
{params}
litellm_settings:
  drop_params: true
general_settings: {{master_key: sk-test}}
""")
    assert anthropic_stream(proxy.port)[0] == 200
    assert [hit["effort"] for hit in fake.hits()] == ["low"]
