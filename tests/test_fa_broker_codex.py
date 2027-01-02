"""Use a real broker front, a recording upstream and disposable CSL settings."""
import http.client
import json
import sys
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "bin"))
import fa_broker_front as front
import fa_broker_routes as routes
import session_menu_state as sms
from fa_broker_admission import input_tokens

FREE = routes.route_name("test")
KEY = "test-broker-" + "y" * 32


@pytest.fixture
def broker(tmp_path, monkeypatch):
    monkeypatch.setenv("FREE_AGENTS_CONFIG_DIR", str(tmp_path))
    monkeypatch.delenv("LA_SESSION_MENU_CONFIG_DIR", raising=False)
    rows = [dict(alias="test", provider="nvidia", model_id="test/large", display="Test",
                 tier="renewing_free", broken="0", has_key="1", local_capable="0")]
    # Other tests may load a second routes module during collection. Patch the
    # instance the request handler uses, including on an inventory refresh.
    from fa_broker_codex import routes as live_routes
    monkeypatch.setattr(live_routes, "roster_rows", lambda: list(rows))
    monkeypatch.setattr(live_routes, "provider_limits", lambda: {
        "nvidia:test/large": {"context": 400000}, "nvidia:test/nemotron": {"context": 400000}})
    monkeypatch.setattr(live_routes, "load_policy", lambda: {})
    seen, unblock = [], threading.Event()

    class Upstream(BaseHTTPRequestHandler):
        def do_POST(self):
            data = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
            seen.append((self.path, data, self.headers))
            self.send_response(200)
            self.send_header("Content-Type", "text/event-stream")
            self.end_headers()
            if hasattr(srv, "reply"):
                rid = "reply" + str(len(seen))
                for event in [
                    {"type": "response.created", "response": {"id": rid}},
                    {"type": "response.output_item.done", "item": srv.reply(data)},
                    {"type": "response.completed", "response": {"id": rid, "status": "completed"}},
                ]:
                    self.wfile.write(("data: " + json.dumps(event) + "\n\n").encode())
                return
            self.wfile.write(b'data: first\n\n')
            if unblock.wait(5):
                self.wfile.write(b'data: response.completed\n\n')

    with ThreadingHTTPServer(("127.0.0.1", 0), Upstream) as stub, \
            ThreadingHTTPServer(("127.0.0.1", 0), front.FrontHandler) as srv:
        srv.app = front.FrontApp(dict(routes=[
            dict(name=FREE, kind="free", upstream="nvidia/test/large", label="Test", window=400000),
            dict(name="claude-opus", kind="paid", upstream="claude-opus", window=None)],
            helper=["/usr/bin/false"], paid_base_url="http://127.0.0.1:9", key_ttl_s=60,
            internal_port=stub.server_port), KEY, tmp_path / "ledger.jsonl", False)
        paid = []
        monkeypatch.setattr(front.FrontHandler, "_forward_paid", lambda *args: paid.append(True))
        for server in (stub, srv):
            threading.Thread(target=server.serve_forever, daemon=True).start()
        try:
            yield srv, seen, unblock, rows
        finally:
            unblock.set()
            srv.shutdown()
            stub.shutdown()
            srv.app.close()
            assert not paid


def call(srv, data=None, endpoint="responses", token=None, timeout=8):
    from fa_broker_codex import credential
    conn = http.client.HTTPConnection("127.0.0.1", srv.server_port, timeout=timeout)
    conn.request("GET" if data is None else "POST", "/codex/v1/" + endpoint,
                 json.dumps(data) if data is not None else None,
                 {"Authorization": "Bearer " + (token or credential(KEY)), "Content-Type": "application/json",
                  "x-claude-code-session-id": "other"})
    return conn.getresponse()


def test_codex_cannot_reach_paid(broker, tmp_path):
    srv, seen, unblock, rows = broker
    unblock.set()
    request = dict(model=FREE, input="hello")
    from fa_broker_codex import credential
    assert call(srv, request, token="wrong").status == 401
    assert call(srv, request, token=KEY).status == 401
    conn = http.client.HTTPConnection("127.0.0.1", srv.server_port, timeout=5)
    conn.request("POST", "/v1/messages", json.dumps(dict(model="claude-opus")),
                 {"Authorization": "Bearer " + credential(KEY)})
    assert conn.getresponse().status == 401
    for model in ("unknown", "claude-opus"):
        assert call(srv, dict(request, model=model)).status == 403
    assert call(srv, request, "messages").status == 404
    assert call(srv, []).status == 400
    assert call(srv, dict(request, previous_response_id="missing")).status == 400
    sms.save_hidden_providers(tmp_path, ["nvidia"])
    assert call(srv, request).status == 403
    assert not seen
    rows = [json.loads(line) for line in (tmp_path / "ledger.jsonl").read_text().splitlines()]
    assert [r["status"] for r in rows] == [401, 401, 401, 403, 403, 404, 400, 400, 403]
    assert all(r["kind"] == "refused" for r in rows)


def test_responses_context_and_stream(broker, tmp_path):
    srv, seen, unblock, rows = broker
    assert input_tokens({"input": "z" * 500}) > input_tokens({})
    for field in ("instructions", "input"):
        assert call(srv, {"model": FREE, "input": "x", field: "x" * 2000000}).status == 400
    replay = {"type": "function_call_output", "call_id": "test-id", "output": "x" * 2000000}
    assert call(srv, dict(model=FREE, input=[replay])).status == 400
    assert not seen
    sms.save_temperature(tmp_path, "remote_api_session", "0.0")
    sms.save_effort(tmp_path, "remote_api_session", "low")
    replay["output"] = "short"
    res = call(srv, dict(model=FREE, input=[replay], stream=True, temperature=1,
                         reasoning={"effort": "high"}, extra_body={"temperature": 1}, max_output_tokens=999999))
    assert res.status == 200
    assert res.readline() == b"data: first\n"
    unblock.set()
    assert b"response.completed" in res.read()
    path, data, headers = seen[0]
    assert path == "/v1/responses"
    assert data["model"] == FREE and data["input"] == [replay]
    assert data["temperature"] == 0 and data["extra_body"] == {"reasoning_effort": "low"}
    assert not headers.get("Authorization") and not headers.get("x-claude-code-session-id")
