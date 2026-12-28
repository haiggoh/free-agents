"""Reuse a LIVE shared local server instead of starting a second copy (user 2026-12-28, session
748a88f9: "Reuse the live server (Recommended)"). The shared server is the one config/local-fallback.json
names (today oMLX on 127.0.0.1:8060 serving Qwen4-35B-A3B-oQ4e-mtp, ram_alias qwen4-35b-a3b-oq4e).
Requests only: nothing here starts, stops or reconfigures it. Fakes live on scratch ports; no real server."""
import importlib.util
import json
import os
import socket
import sys
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]


def _load(name, rel):
    spec = importlib.util.spec_from_file_location(name, ROOT / rel)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


lfc = _load("lfc_shared", "bin/local-fallback-config.py")


class _FakeOpenAI(BaseHTTPRequestHandler):
    models = ["Qwen4-35B-A3B-oQ4e-mtp"]
    chats = []

    def log_message(self, *a):
        pass

    def _json(self, obj):
        body = json.dumps(obj).encode()
        self.send_response(200)
        self.send_header("content-type", "application/json")
        self.send_header("content-length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):
        if self.path == "/v1/models":
            self._json({"data": [{"id": m} for m in _FakeOpenAI.models]})
        else:
            self.send_response(404); self.end_headers()

    def do_POST(self):
        n = int(self.headers.get("content-length") or 0)
        _FakeOpenAI.chats.append(json.loads(self.rfile.read(n)))
        self._json({"choices": [{"message": {"content": "QWEN4-LOCAL-OK"}}]})


@pytest.fixture
def server():
    srv = ThreadingHTTPServer(("127.0.0.1", 0), _FakeOpenAI)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    _FakeOpenAI.models = ["Qwen4-35B-A3B-oQ4e-mtp"]
    _FakeOpenAI.chats = []
    yield srv.server_address[1]
    srv.shutdown()


def _cfg(tmp_path, port, host="127.0.0.1", alias="qwen4-35b-a3b-oq4e"):
    p = tmp_path / "local-fallback.json"
    p.write_text(json.dumps({"model_id": "Qwen4-35B-A3B-oQ4e-mtp", "ram_alias": alias,
                             "server": {"host": host, "port": port, "base_url": f"http://{host}:{port}/v1"}}))
    return p


def test_the_live_shared_server_is_found(tmp_path, server, monkeypatch):
    monkeypatch.setenv("LA_LOCAL_FALLBACK_CONFIG", str(_cfg(tmp_path, server)))
    assert lfc.shared_server_for("qwen4-35b-a3b-oq4e") == (server, "Qwen4-35B-A3B-oQ4e-mtp")


def test_another_alias_is_not_the_shared_server(tmp_path, server, monkeypatch):
    monkeypatch.setenv("LA_LOCAL_FALLBACK_CONFIG", str(_cfg(tmp_path, server)))
    assert lfc.shared_server_for("laguna-fast") is None


def test_a_server_without_the_model_loaded_is_not_used(tmp_path, server, monkeypatch):
    _FakeOpenAI.models = ["some-other-model"]
    monkeypatch.setenv("LA_LOCAL_FALLBACK_CONFIG", str(_cfg(tmp_path, server)))
    assert lfc.shared_server_for("qwen4-35b-a3b-oq4e") is None


def test_a_down_server_is_not_used(tmp_path, monkeypatch):
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        dead = s.getsockname()[1]
    monkeypatch.setenv("LA_LOCAL_FALLBACK_CONFIG", str(_cfg(tmp_path, dead)))
    assert lfc.shared_server_for("qwen4-35b-a3b-oq4e") is None


def test_a_non_loopback_host_is_never_used(tmp_path, server, monkeypatch):
    # 0.0.0.0 REACHES the fake server on macOS, so only the allow-list can refuse it (a merely
    # unreachable address would pass for the wrong reason: mutation drill 2026-12-28)
    import urllib.request
    urllib.request.urlopen(f"http://0.0.0.0:{server}/v1/models", timeout=2).close()  # precondition
    monkeypatch.setenv("LA_LOCAL_FALLBACK_CONFIG", str(_cfg(tmp_path, server, host="0.0.0.0")))
    assert lfc.shared_server_for("qwen4-35b-a3b-oq4e") is None


def test_dispatch_reuses_the_shared_server_without_hotswap(tmp_path, server, monkeypatch):
    monkeypatch.setenv("LA_LOCAL_FALLBACK_CONFIG", str(_cfg(tmp_path, server)))
    marker = tmp_path / "hotswap-ran"
    stub = tmp_path / "hotswap.sh"
    stub.write_text(f"#!/bin/sh\ntouch {marker}\nexit 1\n")
    stub.chmod(0o755)
    monkeypatch.setenv("FA_HOTSWAP_SCRIPT", str(stub))
    fat = _load("fat_shared", "bin/free-agent-tool.py")
    out = fat.execute_local_dispatch("qwen4-35b-a3b-oq4e", "say ok", "qwen4-35b-a3b-oq4e")
    assert out == "QWEN4-LOCAL-OK"
    assert not marker.exists(), "hotswap must not start a second copy"
    assert _FakeOpenAI.chats[-1]["model"] == "Qwen4-35B-A3B-oQ4e-mtp"  # the server's own model id


def test_dispatch_falls_back_to_hotswap_when_the_model_is_not_loaded(tmp_path, server, monkeypatch):
    _FakeOpenAI.models = ["some-other-model"]
    monkeypatch.setenv("LA_LOCAL_FALLBACK_CONFIG", str(_cfg(tmp_path, server)))
    marker = tmp_path / "hotswap-ran"
    stub = tmp_path / "hotswap.sh"
    stub.write_text(f"#!/bin/sh\ntouch {marker}\necho nope\nexit 1\n")
    stub.chmod(0o755)
    monkeypatch.setenv("FA_HOTSWAP_SCRIPT", str(stub))
    fat = _load("fat_shared2", "bin/free-agent-tool.py")
    with pytest.raises(RuntimeError):
        fat.execute_local_dispatch("qwen4-35b-a3b-oq4e", "say ok", "qwen4-35b-a3b-oq4e")
    assert marker.exists(), "without a live copy the normal hotswap path runs"


def test_the_reader_runs_under_the_system_python(tmp_path):
    """Spawners run it with PATH=/usr/bin:/bin (python 3.9): a 3.10+ annotation broke every reader."""
    import subprocess
    # callers run it as `python3 <script>` (remote-session.sh, la-local-fallback-up.sh): PATH picks 3.9
    r = subprocess.run(["python3", str(ROOT / "bin" / "local-fallback-config.py"), "--field", "port"],
                       env={"PATH": "/usr/bin:/bin", "HOME": str(tmp_path)}, capture_output=True, text=True, timeout=30)
    assert r.returncode == 0, r.stderr
