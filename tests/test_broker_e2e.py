#!/usr/bin/env python3
"""Task 2.1: the broker end to end — REAL LiteLLM in front of a fake paid and a fake free upstream.

Replays the sanitized U7 Desktop request shapes (tests/fixtures/desktop_shapes.json) and asserts, from
the upstreams' own request logs and the broker ledger, where each request actually went. No real key or
provider is touched: LA_API_KEYS_DIR points at an empty directory, the JoyIA helper is a stub.
"""

from __future__ import annotations

import json
import os
import shutil
import socket
import subprocess
import sys
import time
import urllib.error
import urllib.request
import uuid
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parent.parent
FIX = REPO / "tests" / "fixtures"
LITELLM = shutil.which("litellm") or str(Path.home() / ".local/pipx/venvs/litellm/bin/litellm")
pytestmark = pytest.mark.skipif(not Path(LITELLM).exists(), reason="litellm proxy not installed")
STUB_JOYIA = "STUB-JOYIA-KEY"
SENT: list[str] = []  # one entry per request the broker should have ledgered


def free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def wait_port(port: int, timeout: float = 20.0) -> None:
    end = time.time() + timeout
    while time.time() < end:
        with socket.socket() as s:
            if s.connect_ex(("127.0.0.1", port)) == 0:
                return
        time.sleep(0.1)
    raise AssertionError(f"port {port} never opened")


def rows(path: Path) -> list[dict]:
    return [json.loads(x) for x in path.read_text().splitlines()] if path.exists() else []


@pytest.fixture(scope="module")
def broker(tmp_path_factory):
    tmp = tmp_path_factory.mktemp("e2e")
    planted = f"PLANTED-{uuid.uuid4()}"
    paid_port, free_p = free_port(), free_port()
    logs = {"paid": tmp / "paid.jsonl", "free": tmp / "free.jsonl"}
    fakes = []
    for kind, port in (("paid", paid_port), ("free", free_p)):
        env = dict(os.environ, FAKE_FORBID=planted, FAKE_EXPECT_KEY=STUB_JOYIA if kind == "paid" else "")
        fakes.append(subprocess.Popen([sys.executable, str(FIX / "fake_anthropic_upstream.py"), str(port), str(logs[kind])], env=env))
        wait_port(port)
    helper = tmp / "helper.sh"
    helper.write_text(f"#!/usr/bin/env bash\necho {STUB_JOYIA}\n")
    hotswap = tmp / "hotswap.sh"
    hotswap.write_text(f"#!/usr/bin/env bash\necho SUCCESS_PORT={free_p}\necho DISPATCH_MODEL=stub\n")
    for f in (helper, hotswap):
        f.chmod(0o755)
    default = json.loads((FIX / "default_entry.sample.json").read_text())
    default["inferenceGatewayBaseUrl"] = f"http://127.0.0.1:{paid_port}"
    (tmp / "default.json").write_text(json.dumps(default))
    (tmp / "catalog.json").write_text(json.dumps({"order": [
        {"id": "e2e-free", "kind": "local", "model": "local/e2e", "display": "E2E Free", "context_window": 3000}]}))
    (tmp / "keys").mkdir()
    env = dict(os.environ, FA_BROKER_STATE_DIR=str(tmp / "state"), FA_BROKER_LITELLM_CMD=LITELLM,
               FA_BROKER_HOTSWAP=str(hotswap), FA_BROKER_HELPER=str(helper), LA_API_KEYS_DIR=str(tmp / "keys"),
               FA_BROKER_CATALOG=str(tmp / "catalog.json"), FA_BROKER_DEFAULT_ENTRY=str(tmp / "default.json"))
    cli = str(REPO / "bin" / "fa-broker")
    start = subprocess.run([cli, "start", "--port", "0"], env=env, capture_output=True, text=True, timeout=60)
    assert start.returncode == 0, start.stderr
    state = json.loads((tmp / "state" / "state.json").read_text())
    key = Path(state["key_file"]).read_text().strip()
    end = time.time() + 150
    while time.time() < end:
        try:
            urllib.request.urlopen(f"http://127.0.0.1:{state['port']}/health/liveliness", timeout=2).read()
            break
        except (urllib.error.URLError, OSError):
            time.sleep(1)
    else:
        raise AssertionError("broker never became ready:\n" + (tmp / "state" / "litellm.log").read_text()[-3000:])
    yield {"port": state["port"], "key": key, "logs": logs, "planted": planted, "free_port": free_p,
           "ledger": tmp / "state" / "ledger.jsonl", "free_name": "claude-free-e2e-free"}
    subprocess.run([cli, "stop"], env=env, capture_output=True, text=True, timeout=60)
    for p in fakes:
        p.kill()


def post(b: dict, shape: str, *, sid: str = "", extra_headers: dict | None = None, body_patch: dict | None = None):
    spec = json.loads((FIX / "desktop_shapes.json").read_text())[shape]
    sub = lambda s: s.replace("<FREE>", b["free_name"]).replace("<SID>", sid)  # noqa: E731
    body = json.loads(sub(json.dumps(spec["body"])))
    body.update(body_patch or {})
    headers = {k: sub(v) for k, v in spec["headers"].items()}
    headers.update({"content-type": "application/json", "anthropic-version": "2023-06-01",
                    "authorization": f"Bearer {b['key']}", **(extra_headers or {})})
    req = urllib.request.Request(f"http://127.0.0.1:{b['port']}{spec['path']}", json.dumps(body).encode(), headers)
    SENT.append(shape)
    try:
        with urllib.request.urlopen(req, timeout=60) as r:
            return r.status, r.read().decode()
    except urllib.error.HTTPError as e:
        return e.code, e.read().decode()


def counts(b: dict) -> tuple[int, int]:
    return len(rows(b["logs"]["free"])), len(rows(b["logs"]["paid"]))


def test_fake_upstream_flags_a_planted_value(tmp_path):
    # positive control: the "forbidden_seen" instrument must be able to fire at all
    port, log = free_port(), tmp_path / "f.jsonl"
    p = subprocess.Popen([sys.executable, str(FIX / "fake_anthropic_upstream.py"), str(port), str(log)],
                         env=dict(os.environ, FAKE_FORBID="PLANTED-X"))
    try:
        wait_port(port)
        req = urllib.request.Request(f"http://127.0.0.1:{port}/v1/messages", b"{}", {"x-leak": "PLANTED-X"})
        urllib.request.urlopen(req, timeout=10).read()
        assert rows(log)[0]["forbidden_seen"] is True
    finally:
        p.kill()


def test_validation_on_free_route_returns_json_with_usage(broker):
    before = counts(broker)
    status, text = post(broker, "validation")
    assert status == 200, text
    assert json.loads(text)["usage"]["input_tokens"] >= 1  # what Desktop's model switch reads
    assert counts(broker) == (before[0] + 1, before[1])  # served by the FREE upstream only


def test_validation_on_paid_route_goes_paid_with_helper_credential(broker):
    before = counts(broker)
    status, text = post(broker, "validation_paid")
    assert status == 200, text
    assert json.loads(text)["usage"]["input_tokens"] >= 1
    assert counts(broker) == (before[0], before[1] + 1)
    row = rows(broker["logs"]["paid"])[-1]
    assert row["auth_is_expected"] is True  # the helper-sourced JoyIA stub, not the broker key


def test_request_without_the_broker_credential_never_reaches_an_upstream(broker):
    # the credential check is LiteLLM's master_key layer (the hook cannot see the key); prove it holds
    before = counts(broker)
    for bad in ({"authorization": "Bearer wrong"}, {"authorization": ""}):
        spec = json.loads((FIX / "desktop_shapes.json").read_text())["validation_paid"]
        req = urllib.request.Request(f"http://127.0.0.1:{broker['port']}{spec['path']}", json.dumps(spec["body"]).encode(),
                                     {"content-type": "application/json", **bad})
        with pytest.raises(urllib.error.HTTPError) as err:
            urllib.request.urlopen(req, timeout=30)
        assert err.value.code in (401, 403)
    assert counts(broker) == before


def test_free_session_binds_and_its_paid_named_startup_goes_free(broker):
    sid = str(uuid.uuid4())
    assert post(broker, "stream_with_session", sid=sid)[0] == 200
    before = counts(broker)
    status, text = post(broker, "startup_default_model", sid=sid)  # max_tokens 128000, model claude-opus-5-5
    assert status == 200, text
    assert counts(broker) == (before[0] + 1, before[1])  # followed the binding to the FREE upstream


def test_unbound_default_name_goes_paid(broker):
    before = counts(broker)
    status, text = post(broker, "startup_default_model", sid=str(uuid.uuid4()))
    assert status == 200, text
    assert counts(broker) == (before[0], before[1] + 1)


def test_oversized_body_refused_with_exact_text_and_never_reaches_upstream(broker):
    sid, before = str(uuid.uuid4()), counts(broker)
    status, text = post(broker, "stream_with_session", sid=sid,
                        body_patch={"messages": [{"role": "user", "content": "x" * 20000}]})
    assert status == 400
    assert f"does not fit {broker['free_name']} (" in text and "> 3000 tokens)" in text
    assert f"continue with: fa-takeover capture {sid}" in text
    assert counts(broker) == before


def test_count_tokens_on_free_route_is_answered_locally(broker):
    before = counts(broker)
    status, text = post(broker, "count_tokens", sid=str(uuid.uuid4()))
    assert status == 200, text
    assert json.loads(text)["input_tokens"] >= 1
    assert counts(broker) == before  # no upstream was touched


def test_planted_client_key_never_reaches_any_upstream(broker):
    planted = {"x-api-key": broker["planted"], "x-extra": broker["planted"]}
    assert post(broker, "stream_with_session", sid=str(uuid.uuid4()), extra_headers=planted)[0] == 200
    assert post(broker, "validation_paid", extra_headers=planted)[0] == 200
    seen = rows(broker["logs"]["free"]) + rows(broker["logs"]["paid"])
    assert seen and not any(r["forbidden_seen"] for r in seen)


def test_ledger_has_one_row_per_request_with_the_right_served_by(broker):
    ledger = rows(broker["ledger"])
    assert len(ledger) == len(SENT)
    free_up = f"http://127.0.0.1:{broker['free_port']}"
    assert {r["served_by"] for r in ledger if r["kind"] == "free"} == {free_up, ""}  # "" = refused by admission
    assert any(r["kind"] == "paid" and r["status"] == 200 for r in ledger)
    assert all(set(r) == {"ts", "session_id", "model", "route", "kind", "served_by", "in_tokens", "out_tokens", "status"}
               for r in ledger)