"""The broker split (Q4 option 3): a stdlib PAID front on the broker port plus LiteLLM
on an internal port for free routes only.

Exercises `bin/fa_broker_front.PaidFront` directly plus a real front on a scratch port.
No real LiteLLM, no real key, no real gateway: fakes live on scratch ports and state is a
scratch dir (never the real broker state dir).
"""
from __future__ import annotations

import asyncio
import hashlib
import json
import socket
import subprocess
import sys
import threading
import time
import http.client
import urllib.error
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO / "bin"))
import fa_broker_front as fbf  # noqa: E402
import fa_broker_paid as fbp  # noqa: E402

SSE = [b"event: message_start\ndata: {}\n\n", b"event: content_block_delta\ndata: {\"d\":1}\n\n", b"event: message_stop\ndata: {}\n\n"]
REFUSAL = json.dumps({"error": {"message": "Budget has been exceeded! Key=Joyia-CodeX Current cost: 40.01, Max budget: 40.0"}}).encode()


def _free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def _runtime(tmp: Path, *, internal_port: int, paid_port: int, ttl: float = 60.0) -> dict:
    (tmp / "runtime.json").write_text(json.dumps({
        "paid_base_url": f"http://127.0.0.1:{paid_port}",
        "helper": ["sh", "-c", "echo KEY-B"],
        "key_ttl_s": ttl,
        "keyswitch_bin": None,
        "internal_port": internal_port,
        "strict_free": False,
        "key_file": str(tmp / "broker.key"),
        "ledger": str(tmp / "ledger.jsonl"),
        "routes": [
            {"name": "claude-sonnet", "kind": "paid", "upstream": "claude-sonnet"},
            {"name": "claude-haiku", "kind": "paid", "upstream": "claude-haiku"},
            {"name": "claude-free-e2e-free", "kind": "free", "upstream": "nvidia/glm-5.3-flash", "window": 3000},
        ],
        "aux_free_route": "claude-free-e2e-free",
    }), encoding="utf-8")
    (tmp / "broker.key").write_text("BROKER-KEY\n")
    return json.loads((tmp / "runtime.json").read_text())


class FakeJoyIA(BaseHTTPRequestHandler):
    """Answers /v1/messages: SSE for any credential except KEY-A (-> 422 wall). Records calls."""

    calls = []

    def log_message(self, *a):
        pass

    def do_POST(self):
        n = int(self.headers.get("content-length") or 0)
        self.rfile.read(n)
        cred = self.headers.get("x-api-key") or (self.headers.get("authorization") or "").removeprefix("Bearer ")
        FakeJoyIA.calls.append({"cred": cred,
                                "headers": {k.lower(): v for k, v in self.headers.items()}})
        if cred == "KEY-A":
            body = REFUSAL
            self.send_response(422)
            self.send_header("content-type", "application/json")
        else:
            body = b"".join(SSE)
            self.send_response(200)
            self.send_header("content-type", "text/event-stream")
        self.send_header("content-length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)


def _start_http_server(handler_cls, port):
    srv = ThreadingHTTPServer(("127.0.0.1", port), handler_cls)
    t = threading.Thread(target=srv.serve_forever, daemon=True)
    t.start()
    return srv


def _wait_port(port, timeout=5.0):
    end = time.time() + timeout
    while time.time() < end:
        with socket.socket() as s:
            if s.connect_ex(("127.0.0.1", port)) == 0:
                return
        time.sleep(0.05)
    raise AssertionError(f"port {port} never opened")


# ---- paid: straight to JoyIA, byte-identical, no LiteLLM involved ----

def _drain(front, res) -> bytes:
    async def go():
        if res.stream is not None:
            out = b"".join([c async for c in res.stream])
        else:
            out = res.body or b""
        await res.close()
        return out
    return front.loop.run(go())


def test_paid_request_streams_byte_identical_without_litellm(tmp_path):
    paid_port = _free_port()
    _start_http_server(FakeJoyIA, paid_port)
    _wait_port(paid_port)
    FakeJoyIA.calls.clear()
    rt = _runtime(tmp_path, internal_port=_free_port(), paid_port=paid_port)
    front = fbf.PaidFront(rt, "BROKER-KEY")
    try:
        res = front.paid_result("/v1/messages",
                                {"x-api-key": "BROKER-KEY", "anthropic-beta": "b1"}, b"{}")
        assert res.status == 200 and res.retry == "none", (res.status, res.retry)
        body = _drain(front, res)
        assert hashlib.sha256(body).hexdigest() == hashlib.sha256(b"".join(SSE)).hexdigest()
        assert FakeJoyIA.calls[0]["cred"] == "KEY-B", "paid key (from helper) must reach JoyIA"
        assert "BROKER-KEY" not in json.dumps(FakeJoyIA.calls[0]["headers"]), "broker key must not reach JoyIA"
    finally:
        front.close()


def test_free_route_returns_503_when_litellm_is_down(tmp_path):
    """Through a REAL front whose internal port has nothing listening: the client gets a
    fast 503 JSON naming the free lane (paid traffic would keep working)."""
    srv, port, rt = _start_front(tmp_path, _free_port(), _free_port())
    try:
        _wait_port(port)
        started = time.time()
        req = urllib.request.Request(f"http://127.0.0.1:{port}/v1/messages",
                                     data=b'{"model":"claude-free-e2e-free","stream":true}',
                                     headers={"content-type": "application/json", "x-api-key": "BROKER-KEY"})
        try:
            urllib.request.urlopen(req, timeout=10)
            raised = False
        except urllib.error.HTTPError as e:
            raised = True
            assert e.code == 503, e.code
            err = json.loads(e.read())
        assert raised
        assert time.time() - started < 5, "must not hang"
        assert "free lane" in err["error"]["message"].lower(), err
        assert "litellm" in err["error"]["message"].lower(), err
    finally:
        srv.shutdown()


# ---- end to end: a real front on a scratch port ----------------------------

class _FakeLiteLLM(BaseHTTPRequestHandler):
    """Serves /health and /v1/messages on a scratch port; records requests."""

    requests = []

    def log_message(self, *a):
        pass

    def do_GET(self):
        if self.path == "/health":
            self.send_response(200); self.end_headers(); self.wfile.write(b"ok")
        else:
            self.send_response(404); self.end_headers()

    def do_POST(self):
        n = int(self.headers.get("content-length") or 0)
        self.rfile.read(n)
        _FakeLiteLLM.requests.append(self.path)
        self.send_response(200)
        self.send_header("content-type", "application/json")
        self.end_headers()
        self.wfile.write(b'{"input_tokens": 10}')


def _start_front(tmp_path, internal_port, paid_port):
    rt = _runtime(tmp_path, internal_port=internal_port, paid_port=paid_port)
    srv = ThreadingHTTPServer(("127.0.0.1", 0), fbf.FrontHandler)
    srv.app = fbf.FrontApp(rt, "BROKER-KEY", Path(rt["ledger"]), False)
    port = srv.server_address[1]
    t = threading.Thread(target=srv.serve_forever, daemon=True)
    t.start()
    return srv, port, rt


def test_e2e_paid_and_free_through_real_front(tmp_path):
    lite_port = _free_port()
    paid_port = _free_port()
    _start_http_server(_FakeLiteLLM, lite_port)
    _start_http_server(FakeJoyIA, paid_port)
    _wait_port(lite_port)
    _wait_port(paid_port)
    _FakeLiteLLM.requests.clear()
    FakeJoyIA.calls.clear()
    srv, port, rt = _start_front(tmp_path, lite_port, paid_port)
    try:
        _wait_port(port)
        # paid -> 200 SSE byte-identical, JoyIA-side key (the paid key) used, not the broker key
        req = urllib.request.Request(f"http://127.0.0.1:{port}/v1/messages",
                                     data=b'{"model":"claude-sonnet","stream":true}',
                                     headers={"content-type": "application/json",
                                              "x-api-key": "BROKER-KEY",
                                              "anthropic-beta": "b1,b2"})
        with urllib.request.urlopen(req, timeout=10) as r:
            assert r.status == 200, r.read()
            body = r.read()
        assert hashlib.sha256(body).hexdigest() == hashlib.sha256(b"".join(SSE)).hexdigest()
        # free -> reaches LiteLLM on the internal port; client never knows that port
        req = urllib.request.Request(f"http://127.0.0.1:{port}/v1/messages",
                                     data=b'{"model":"claude-free-e2e-free","stream":true}',
                                     headers={"content-type": "application/json",
                                              "x-api-key": "BROKER-KEY"})
        with urllib.request.urlopen(req, timeout=10) as r:
            assert r.status == 200
            assert json.loads(r.read())["input_tokens"] == 10
        assert "/v1/messages" in _FakeLiteLLM.requests, _FakeLiteLLM.requests
    finally:
        srv.shutdown()


def test_wrong_broker_key_is_401(tmp_path):
    lite_port = _free_port()
    paid_port = _free_port()
    _start_http_server(_FakeLiteLLM, lite_port)
    _wait_port(lite_port)
    srv, port, rt = _start_front(tmp_path, lite_port, paid_port)
    try:
        _wait_port(port)
        req = urllib.request.Request(f"http://127.0.0.1:{port}/v1/messages",
                                     data=b'{}',
                                     headers={"content-type": "application/json",
                                              "x-api-key": "WRONG-KEY"})
        try:
            urllib.request.urlopen(req, timeout=10)
            raised = False
        except urllib.error.HTTPError as e:
            raised = True
            assert e.code == 401, e.code
        assert raised
    finally:
        srv.shutdown()


# ---- B2: paid lane must NOT serialize on the shared LoopThread --------------

class _SlowJoyIA(BaseHTTPRequestHandler):
    """Waits DELAY_S before sending the first response byte (slow headers)."""
    calls = []
    delay = 0.0

    def log_message(self, *a):
        pass

    def do_POST(self):
        n = int(self.headers.get("content-length") or 0)
        self.rfile.read(n)
        _SlowJoyIA.calls.append(self.path)
        time.sleep(_SlowJoyIA.delay)
        body = b"".join(SSE)
        self.send_response(200)
        self.send_header("content-type", "text/event-stream")
        self.send_header("content-length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)


def test_two_concurrent_paid_requests_overlap_instead_of_serializing(tmp_path):
    """Regression for B2: blocking urlopen on the single LoopThread serialized every paid
    request. With asyncio.to_thread, two 2 s slow-headers upstreams finish in ~2 s,
    not ~4 s."""
    paid_port = _free_port()
    _start_http_server(_SlowJoyIA, paid_port)
    _wait_port(paid_port)
    _SlowJoyIA.calls.clear()
    _SlowJoyIA.delay = 2.0
    rt = _runtime(tmp_path, internal_port=_free_port(), paid_port=paid_port)
    front = fbf.PaidFront(rt, "BROKER-KEY")
    try:
        req = {"x-api-key": "BROKER-KEY", "anthropic-beta": "b1"}
        results = []

        def one():
            res = front.paid_result("/v1/messages", req, b"{}")
            results.append(_drain(front, res))

        t1 = threading.Thread(target=one)
        t2 = threading.Thread(target=one)
        started = time.time()
        t1.start(); t2.start()
        t1.join(); t2.join()
        elapsed = time.time() - started
        assert elapsed < 3.2, f"two 2 s requests serialized: {elapsed:.1f} s (B2 not fixed)"
        assert len(results) == 2
        assert all(hashlib.sha256(r).hexdigest() == hashlib.sha256(b"".join(SSE)).hexdigest() for r in results)
    finally:
        front.close()


# ---- F3: malformed / oversized bodies are answered, not forwarded or 500'd ------

def test_oversized_body_is_413_and_never_reaches_the_upstream(tmp_path):
    paid_port = _free_port()
    _start_http_server(FakeJoyIA, paid_port)
    _wait_port(paid_port)
    FakeJoyIA.calls.clear()
    srv, port, rt = _start_front(tmp_path, _free_port(), paid_port)
    try:
        _wait_port(port)
        big = b"x" * (fbf.MAX_BODY + 1)
        req = urllib.request.Request(f"http://127.0.0.1:{port}/v1/messages",
                                     data=big, headers={"content-type": "application/json",
                                                        "x-api-key": "BROKER-KEY"})
        raised = False
        try:
            urllib.request.urlopen(req, timeout=10)
        except urllib.error.HTTPError as e:
            raised = True
            assert e.code == 413, e.code
        except (urllib.error.URLError, BrokenPipeError):
            # the server closed while the client was still uploading: it rejected the
            # oversized body before reading it, which is exactly the 413 intent.
            raised = True
        assert raised, "oversized body must be rejected, not forwarded"
        assert FakeJoyIA.calls == [], "oversized body must not reach JoyIA"
    finally:
        srv.shutdown()


def test_non_numeric_content_length_is_400_not_a_traceback(tmp_path):
    srv, port, rt = _start_front(tmp_path, _free_port(), _free_port())
    try:
        _wait_port(port)
        conn = http.client.HTTPConnection("127.0.0.1", port, timeout=10)
        conn.request("POST", "/v1/messages", body=b"{}",
                     headers={"content-type": "application/json", "content-length": "not-a-number"})
        resp = conn.getresponse()
        body = resp.read()
        conn.close()
        assert resp.status == 400, (resp.status, body)
        assert b"body rejected" in body
    finally:
        srv.shutdown()


def test_negative_content_length_is_400_not_a_hang(tmp_path):
    """item 1 from re-review: int("-5") passes but rfile.read(-5) reads until the client
    closes, hanging a handler thread. Answer 400 for any negative length instead."""
    srv, port, rt = _start_front(tmp_path, _free_port(), _free_port())
    try:
        _wait_port(port)
        conn = http.client.HTTPConnection("127.0.0.1", port, timeout=10)
        conn.request("POST", "/v1/messages", body=b"{}",
                     headers={"content-type": "application/json", "content-length": "-5"})
        resp = conn.getresponse()
        body = resp.read()
        conn.close()
        assert resp.status == 400, (resp.status, body)
        assert b"body rejected" in body
    finally:
        srv.shutdown()


# ---- F4: paid count_tokens records res.status (not hardcoded 200) ---------

class _CountJoyIA(BaseHTTPRequestHandler):
    """Answers /v1/messages/count_tokens with a JSON body whose input_tokens we assert."""

    def log_message(self, *a):
        pass

    def do_POST(self):
        n = int(self.headers.get("content-length") or 0)
        self.rfile.read(n)
        if "count_tokens" in self.path:
            body = b'{"input_tokens": 42}'
            self.send_response(200)
            self.send_header("content-type", "application/json")
        else:
            body = b"".join(SSE)
            self.send_response(200)
            self.send_header("content-type", "text/event-stream")
        self.send_header("content-length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)


def test_paid_count_tokens_ledgers_the_real_status(tmp_path):
    """F4: the handler records res.status (not hardcoded 200) for a paid count_tokens."""
    paid_port = _free_port()
    _start_http_server(_CountJoyIA, paid_port)
    _wait_port(paid_port)
    srv, port, rt = _start_front(tmp_path, _free_port(), paid_port)
    try:
        _wait_port(port)
        req = urllib.request.Request(f"http://127.0.0.1:{port}/v1/messages/count_tokens",
                                     data=b'{"model":"claude-sonnet"}',
                                     headers={"content-type": "application/json",
                                              "x-api-key": "BROKER-KEY"})
        with urllib.request.urlopen(req, timeout=10) as r:
            assert r.status == 200, r.read()
            assert json.loads(r.read())["input_tokens"] == 42
        row = json.loads((Path(rt["ledger"]).read_text().splitlines()[-1]))
        assert row["kind"] == "paid", row
        assert row["status"] == 200, row  # F4: record res.status (200 here), not hardcoded
        assert row["served_by"] == "claude-sonnet", row
        assert row["retry"] == "none"
    finally:
        srv.shutdown()


# ---- the front must never import litellm (deterministic self-check) --------

def test_front_never_imports_litellm():
    proc = subprocess.run([sys.executable, str(REPO / "bin" / "fa_broker_front.py"), "--self-check"],
                          capture_output=True, text=True, timeout=30)
    assert proc.returncode == 0, proc.stderr
    out = json.loads(proc.stdout.strip().splitlines()[-1])
    assert out["litellm_imported"] is False, out


# ---- review 12-28 #2: a paid stream that dies mid-body still gets its ledger row ----

class _StallingJoyIA(BaseHTTPRequestHandler):
    """200 + SSE headers and one event, then silence past the upstream read timeout."""

    def log_message(self, *a):
        pass

    def do_POST(self):
        n = int(self.headers.get("content-length") or 0)
        self.rfile.read(n)
        self.send_response(200)
        self.send_header("content-type", "text/event-stream")
        self.send_header("content-length", "100000")
        self.end_headers()
        self.wfile.write(SSE[0])
        self.wfile.flush()
        time.sleep(3)  # outlasts the front's 1 s upstream timeout mid-body
        self.close_connection = True


def test_paid_stream_timing_out_mid_body_is_still_ledgered(tmp_path, monkeypatch):
    monkeypatch.setenv("FA_BROKER_UPSTREAM_TIMEOUT_S", "1")
    paid_port = _free_port()
    _start_http_server(_StallingJoyIA, paid_port)
    _wait_port(paid_port)
    srv, port, rt = _start_front(tmp_path, _free_port(), paid_port)
    try:
        _wait_port(port)
        req = urllib.request.Request(f"http://127.0.0.1:{port}/v1/messages",
                                     data=b'{"model":"claude-sonnet","stream":true}',
                                     headers={"content-type": "application/json", "x-api-key": "BROKER-KEY"})
        try:
            with urllib.request.urlopen(req, timeout=10) as r:
                assert r.status == 200
                r.read()
        except (http.client.IncompleteRead, OSError):
            pass  # the client sees a truncated answer: expected
        ledger = Path(rt["ledger"])
        end = time.time() + 5
        rows = []
        while time.time() < end and not rows:
            rows = [json.loads(l) for l in ledger.read_text().splitlines()] if ledger.exists() else []
            if not rows:
                time.sleep(0.05)
        paid = [r for r in rows if r.get("kind") == "paid"]
        assert len(paid) == 1, rows
        assert paid[0]["status"] == 502, paid[0]  # truncated is not a success row
    finally:
        srv.shutdown()


def test_paid_stream_raising_a_non_oserror_mid_body_is_ledgered_as_502(tmp_path, monkeypatch):
    """http.client.IncompleteRead (and any other non-OSError) mid-body: still one 502 row."""
    srv, port, rt = _start_front(tmp_path, _free_port(), _free_port())

    async def stream():
        yield SSE[0]
        raise http.client.IncompleteRead(b"")

    async def close():
        return None

    monkeypatch.setattr(srv.app.paid_front, "paid_result",
                        lambda *a, **k: fbp.PaidResult(200, {"content-type": "text/event-stream"},
                                                       None, stream(), "none", close))
    try:
        _wait_port(port)
        req = urllib.request.Request(f"http://127.0.0.1:{port}/v1/messages",
                                     data=b'{"model":"claude-sonnet","stream":true}',
                                     headers={"content-type": "application/json", "x-api-key": "BROKER-KEY"})
        try:
            with urllib.request.urlopen(req, timeout=10) as r:
                r.read()
        except (http.client.IncompleteRead, OSError):
            pass
        ledger = Path(rt["ledger"])
        end = time.time() + 5
        rows = []
        while time.time() < end and not rows:
            rows = [json.loads(l) for l in ledger.read_text().splitlines()] if ledger.exists() else []
            if not rows:
                time.sleep(0.05)
        paid = [r for r in rows if r.get("kind") == "paid"]
        assert len(paid) == 1 and paid[0]["status"] == 502, rows
    finally:
        srv.shutdown()


def test_paid_upstream_is_closed_even_when_the_ledger_write_fails(tmp_path, monkeypatch):
    """QC 12-28: record() raising (unwritable ledger) must not skip closing the upstream response."""
    srv, port, rt = _start_front(tmp_path, _free_port(), _free_port())
    closed = threading.Event()

    async def stream():
        yield SSE[0]

    async def close():
        closed.set()

    monkeypatch.setattr(srv.app.paid_front, "paid_result",
                        lambda *a, **k: fbp.PaidResult(200, {"content-type": "text/event-stream"},
                                                       None, stream(), "none", close))

    def boom(*a, **k):
        raise PermissionError("ledger is read-only")

    monkeypatch.setattr(fbf, "record", boom)
    try:
        _wait_port(port)
        req = urllib.request.Request(f"http://127.0.0.1:{port}/v1/messages",
                                     data=b'{"model":"claude-sonnet","stream":true}',
                                     headers={"content-type": "application/json", "x-api-key": "BROKER-KEY"})
        try:
            with urllib.request.urlopen(req, timeout=10) as r:
                r.read()
        except (http.client.IncompleteRead, OSError):
            pass
        assert closed.wait(5), "upstream response was never closed"
    finally:
        srv.shutdown()


@pytest.mark.parametrize("var,fn", [("FA_BROKER_UPSTREAM_TIMEOUT_S", "_upstream_timeout"),
                                    ("FA_BROKER_LITELLM_TIMEOUT_S", "_litellm_timeout")])
@pytest.mark.parametrize("raw", ["nan", "NaN", "inf", "-inf", "Infinity"])
def test_a_non_finite_timeout_override_is_refused(monkeypatch, var, fn, raw):
    """Review 2026-12-28 #6b: float() accepts nan/inf. nan slipped past `<= 0` and broke the socket
    timeout later; inf meant "wait forever", the very hang these bounds exist to prevent."""
    monkeypatch.setenv(var, raw)
    with pytest.raises(fbf.ConfigError, match=var):
        getattr(fbf, fn)()
