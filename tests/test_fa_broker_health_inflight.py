#!/usr/bin/env python3
"""GET /health reports the requests in flight and the version the broker was started from, so
bin/fa-broker-restart.sh can restart only when idle (plan 2026-12-28-broker-auto-setup-and-restart, Task 1)."""

from __future__ import annotations

import json
import sys
import threading
import urllib.request
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO / "tests"))
sys.path.insert(0, str(REPO / "bin"))

import fa_broker_front as ff  # noqa: E402
from test_fa_broker_models_endpoint import KEY, _front  # noqa: E402


def _health(port: int) -> dict:
    with urllib.request.urlopen(f"http://127.0.0.1:{port}/health", timeout=5) as r:
        return json.loads(r.read())


def _post(port: int, out: list) -> None:
    body = json.dumps({"model": "claude-sonnet", "max_tokens": 8, "messages": [{"role": "user", "content": "hi"}]}).encode()
    req = urllib.request.Request(f"http://127.0.0.1:{port}/v1/messages", data=body, method="POST",
                                 headers={"x-api-key": KEY, "content-type": "application/json", "anthropic-version": "2023-06-01"})
    try:
        with urllib.request.urlopen(req, timeout=10) as r:
            out.append(r.status)
    except Exception as exc:  # noqa: BLE001
        out.append(getattr(exc, "code", repr(exc)))


def _wait(pred, s=5.0):
    import time
    end = time.time() + s
    while time.time() < end:
        if pred():
            return True
        time.sleep(0.02)
    return False


def test_health_counts_a_request_while_it_runs_and_reports_the_version(tmp_path, monkeypatch):
    entered, release = threading.Event(), threading.Event()

    def slow_paid(self, path, headers, raw, ctx):
        entered.set()
        release.wait(5)
        self._send_json(200, {"ok": True})

    monkeypatch.setattr(ff.FrontHandler, "_forward_paid", slow_paid)
    srv = _front(tmp_path, version="9.9.9")
    try:
        port = srv.server_address[1]
        assert _health(port) == {"status": "ok", "inflight": 0, "version": "9.9.9"}
        out: list = []
        t = threading.Thread(target=_post, args=(port, out))
        t.start()
        assert entered.wait(5), "the paid handler never ran"
        assert _health(port)["inflight"] == 1
        release.set()
        t.join(5)
        assert out == [200]
        assert _wait(lambda: _health(port)["inflight"] == 0)
    finally:
        release.set()
        srv.shutdown()


def test_a_request_that_raises_still_leaves_the_count(tmp_path, monkeypatch):
    def boom(self, path, headers, raw, ctx):
        raise RuntimeError("handler crashed")

    monkeypatch.setattr(ff.FrontHandler, "_forward_paid", boom)
    srv = _front(tmp_path)
    try:
        port = srv.server_address[1]
        out: list = []
        _post(port, out)
        assert _wait(lambda: _health(port)["inflight"] == 0), "a crashed request kept the broker 'busy' forever"
        assert _health(port)["version"] is None  # an older runtime.json without "version"
    finally:
        srv.shutdown()


def test_liveliness_probe_still_answers_ok(tmp_path):
    srv = _front(tmp_path)
    try:
        with urllib.request.urlopen(f"http://127.0.0.1:{srv.server_address[1]}/health/liveliness", timeout=5) as r:
            assert r.status == 200 and json.loads(r.read())["status"] == "ok"
    finally:
        srv.shutdown()
