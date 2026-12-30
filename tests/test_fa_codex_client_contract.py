"""Contract with the desktop-bundled client, using disposable config and loopback only."""
import json
import os
import subprocess
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import pytest

APP = Path("/Applications/ChatGPT.app/Contents/Resources/codex-cli")


def bundled_client():
    package = APP / "codex-package.json"
    if not package.exists():
        pytest.skip("ChatGPT desktop bundle required for the client contract")
    return APP / json.loads(package.read_text())["entrypoint"]


def test_provider_scoped_catalog(tmp_path):
    cli = bundled_client()
    calls = []
    env = dict(HOME=str(tmp_path), CODEX_HOME=str(tmp_path), PATH="/usr/bin:/bin", FA_TEST="fixture")
    def run(*args):
        return subprocess.run([str(cli), *args], env=env, cwd=tmp_path, stdin=subprocess.DEVNULL,
                              text=True, capture_output=True, timeout=35)

    template = json.loads(run("debug", "models", "--bundled").stdout)["models"][0]

    class Handler(BaseHTTPRequestHandler):
        def do_GET(self):
            calls.append((self.path.split("?")[0], self.headers.get("Authorization")))
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.end_headers()
            models = [dict(template, slug=name, display_name=name, upgrade=None, visibility="list",
                           supported_in_api=True, priority=i) for i, name in enumerate(["fixture-a", "fixture-b"])]
            self.wfile.write(json.dumps({"models": models}).encode())

        def do_POST(self):
            body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
            calls.append((self.path, body["model"]))
            self.send_response(200)
            self.send_header("Content-Type", "text/event-stream")
            self.end_headers()
            for event in [
                {"type": "response.created", "response": {"id": "r1"}},
                {"type": "response.output_item.done", "item": {"type": "message", "role": "assistant",
                 "id": "msg1", "content": [{"type": "output_text", "text": "ok"}]}},
                {"type": "response.completed", "response": {"id": "r1", "status": "completed"}},
            ]:
                self.wfile.write(("data: " + json.dumps(event) + "\n\n").encode())

    with ThreadingHTTPServer(("127.0.0.1", 0), Handler) as server:
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        url = f"http://127.0.0.1:{server.server_port}/codex/v1"
        config = tmp_path / "config.toml"
        src = f'''model_provider = "original"
[model_providers.original]
name = "Other provider"
base_url = "{url}/original"
env_key = "FA_TEST"
[model_providers.free_agents]
name = "Free agents"
base_url = "{url}"
model_catalog_url = "{url}/models"
env_key = "FA_TEST"
wire_api = "responses"
supports_websockets = false
request_max_retries = 0
stream_max_retries = 0
'''
        config.write_text(src)
        try:
            result = run("exec", "--skip-git-repo-check", "--sandbox", "read-only", "--ephemeral",
                         "-c", 'model_provider="free_agents"', "-m", "fixture-b", "Return ok")
        finally:
            server.shutdown()
            thread.join()
    assert config.read_text() == src
    assert result.returncode == 0, result.stderr[-1300:]
    assert ("/codex/v1/models", "Bearer fixture") in calls, (calls, result.stderr[-900:])
    assert ("/codex/v1/responses", "fixture-b") in calls
    assert "fallback metadata" not in result.stderr
    assert "ok" in result.stdout
