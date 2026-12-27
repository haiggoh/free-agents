#!/usr/bin/env python3
"""Local broker routes, loaded on first use (bin/fa_broker_local.py). Fakes only: a fake hotswap script,
a stdlib fake model server and a temp meta dir — no real model is ever loaded (plan D6)."""

from __future__ import annotations

import importlib.util
import json
import os
import subprocess
import sys
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO / "bin"))
_spec = importlib.util.spec_from_file_location("fa_broker_local_t", REPO / "bin" / "fa_broker_local.py")
assert _spec and _spec.loader
loc = importlib.util.module_from_spec(_spec)
sys.modules[_spec.name] = loc
_spec.loader.exec_module(loc)

LAUNCHD_PATH = "/opt/homebrew/bin:/usr/local/bin:/usr/bin:/bin"  # the broker LaunchAgent's PATH, minus the user's bin


class _Fake:
    """A fake local model server: answers /v1/models and /v1/messages, records what it got."""

    def __init__(self):
        self.seen: list[dict] = []
        fake = self

        class H(BaseHTTPRequestHandler):
            def log_message(self, *a):
                pass

            def do_GET(self):
                body = b'{"data":[{"id":"m"}]}'
                self.send_response(200)
                self.send_header("content-length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

            def do_POST(self):
                raw = self.rfile.read(int(self.headers.get("content-length", 0)))
                fake.seen.append({"headers": {k.lower(): v for k, v in self.headers.items()}, "body": json.loads(raw)})
                body = b'{"type":"message","content":[{"type":"text","text":"pong"}]}'
                self.send_response(200)
                self.send_header("content-type", "application/json")
                self.send_header("content-length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

        self.server = ThreadingHTTPServer(("127.0.0.1", 0), H)
        self.port = self.server.server_address[1]
        threading.Thread(target=self.server.serve_forever, daemon=True).start()

    def stop(self):
        self.server.shutdown()
        self.server.server_close()


def _hotswap(tmp: Path, ports_file: Path, meta_dir: Path, sleep: float = 0.0) -> Path:
    """Fake hotswap: takes the next port from ports_file, writes the meta file hotswap writes, prints its lines,
    and counts its calls."""
    script = tmp / "fake-hotswap.sh"
    script.write_text(f"""#!/bin/sh
echo "$1" >> "{tmp}/calls"
sleep {sleep}
port=$(head -n 1 "{ports_file}"); sed -i '' 1d "{ports_file}"
printf 'alias=%s\\npid=%s\\n' "$1" "{os.getpid()}" > "{meta_dir}/server_$port.meta"
echo "DISPATCH_MODEL=m"
echo "SUCCESS_PORT=$port"
""")
    script.chmod(0o755)
    return script


def _calls(tmp: Path) -> list[str]:
    f = tmp / "calls"
    return f.read_text().split() if f.exists() else []


@pytest.fixture
def env(tmp_path):
    meta = tmp_path / "meta"
    meta.mkdir()
    ports = tmp_path / "ports"
    fakes: list[_Fake] = []

    def add_fake():
        f = _Fake()
        fakes.append(f)
        with ports.open("a") as fh:
            fh.write(f"{f.port}\n")
        return f

    yield tmp_path, meta, ports, add_fake
    for f in fakes:
        try:
            f.stop()
        except Exception:
            pass


def test_first_request_loads_then_reuses(env):
    tmp, meta, ports, add_fake = env
    fake = add_fake()
    pool = loc.LocalPool(str(_hotswap(tmp, ports, meta)), load_s=30, meta_dir=meta)
    assert pool.port_for("qwen-x") == (fake.port, "m")
    assert pool.port_for("qwen-x") == (fake.port, "m")
    assert _calls(tmp) == ["qwen-x"]  # loaded once, then reused


def test_hotswap_argv_is_exactly_the_alias(env):
    tmp, meta, ports, add_fake = env
    add_fake()
    pool = loc.LocalPool(str(_hotswap(tmp, ports, meta)), load_s=30, meta_dir=meta)
    pool.port_for("qwen-x")
    assert _calls(tmp) == ["qwen-x"]


def test_concurrent_first_requests_run_one_hotswap(env):
    tmp, meta, ports, add_fake = env
    add_fake()
    pool = loc.LocalPool(str(_hotswap(tmp, ports, meta, sleep=1)), load_s=30, meta_dir=meta)
    out = []
    ts = [threading.Thread(target=lambda: out.append(pool.port_for("qwen-x"))) for _ in range(2)]
    [t.start() for t in ts]
    [t.join() for t in ts]
    assert len(out) == 2 and out[0] == out[1]
    assert _calls(tmp) == ["qwen-x"]


def test_stale_local_port_is_reloaded_once(env):
    tmp, meta, ports, add_fake = env
    first = add_fake()
    pool = loc.LocalPool(str(_hotswap(tmp, ports, meta)), load_s=30, meta_dir=meta)
    pool.port_for("qwen-x")
    first.stop()  # evicted
    second = add_fake()
    assert pool.port_for("qwen-x") == (second.port, "m")
    assert _calls(tmp) == ["qwen-x", "qwen-x"]


def test_a_port_now_serving_another_alias_is_not_reused(env):
    tmp, meta, ports, add_fake = env
    fake = add_fake()
    pool = loc.LocalPool(str(_hotswap(tmp, ports, meta)), load_s=30, meta_dir=meta)
    pool.port_for("qwen-x")
    (meta / f"server_{fake.port}.meta").write_text(f"alias=other-model\npid={os.getpid()}\n")  # another session swapped it
    second = add_fake()
    assert pool.port_for("qwen-x") == (second.port, "m")


def test_hotswap_timeout_raises_a_named_error(env):
    tmp, meta, ports, add_fake = env
    add_fake()
    pool = loc.LocalPool(str(_hotswap(tmp, ports, meta, sleep=5)), load_s=1, meta_dir=meta)
    with pytest.raises(loc.LocalLoadError, match="qwen-x"):
        pool.port_for("qwen-x")


def test_a_port_in_the_proxy_band_is_refused(tmp_path):
    hs = tmp_path / "hs.sh"
    hs.write_text("#!/bin/sh\necho SUCCESS_PORT=4150\n")
    hs.chmod(0o755)
    with pytest.raises(loc.LocalLoadError, match="4150"):
        loc.LocalPool(str(hs), load_s=5, meta_dir=tmp_path).port_for("qwen-x")


def test_forward_rewrites_model_and_never_sends_the_client_credential(env):
    tmp, meta, ports, add_fake = env
    fake = add_fake()
    pool = loc.LocalPool(str(_hotswap(tmp, ports, meta)), load_s=30, meta_dir=meta)
    port, model = pool.port_for("qwen-x")
    body = json.dumps({"model": "claude-free-abcd1234", "max_tokens": 8, "messages": []}).encode()
    resp = loc.forward(port, model, "/v1/messages", {"x-api-key": "BROKER-KEY", "authorization": "Bearer BROKER-KEY",
                                                     "anthropic-version": "2023-06-01"}, body, timeout=10)
    assert resp.status == 200 and b"pong" in resp.read()
    got = fake.seen[-1]
    assert got["body"]["model"] == "m"
    assert "BROKER-KEY" not in json.dumps(got["headers"])
    assert got["headers"].get("anthropic-version") == "2023-06-01"


def test_local_routes_resolve_on_disk_aliases_with_their_window(tmp_path, monkeypatch):
    md = tmp_path / "Qwen-x"
    md.mkdir()
    (md / "config.json").write_text(json.dumps({"text_config": {"max_position_embeddings": 262144}}))
    monkeypatch.setattr(loc, "_on_disk_dirs", lambda aliases: {"qwen-x": md} if "qwen-x" in aliases else {})
    routes = loc.local_routes(["qwen-x", "not-downloaded"])
    assert [(r.upstream, r.window, r.kind) for r in routes] == [("local:qwen-x", 262144, "free")]
    assert routes[0].name.startswith("claude-free-")


def test_on_disk_resolution_runs_under_the_launchd_path():
    # the seam: the real config-lib under the LaunchAgent's PATH (bash 4+ from Homebrew); an unknown alias -> {}
    out = subprocess.run([sys.executable, "-c",
                          "import sys; sys.path.insert(0, 'bin'); import fa_broker_local as l; "
                          "print(l._on_disk_dirs(['no-such-alias-xyz']))"],
                         cwd=REPO, capture_output=True, text=True, timeout=60,
                         env={"PATH": LAUNCHD_PATH, "HOME": os.environ["HOME"]})
    assert out.returncode == 0, out.stderr[-400:]
    assert out.stdout.strip() == "{}"


def test_hotswap_seam_under_the_launchd_path():
    out = subprocess.run([str(REPO / "bin" / "local-llm-hotswap.sh"), "--help"], capture_output=True, text=True,
                         timeout=30, env={"PATH": LAUNCHD_PATH, "HOME": os.environ["HOME"]})
    assert out.returncode == 0, out.stderr[-300:]


def _front(tmp: Path, hotswap: Path | None, meta: Path, alias="qwen-x"):
    import fa_broker_front as ff
    from fa_broker_routes import route_name
    key = "test-broker-key-" + "x" * 24
    kf = tmp / "broker.key"
    kf.write_text(key)
    name = route_name(alias)
    runtime = {"routes": [{"name": name, "label": name, "kind": "free", "upstream": f"local:{alias}", "window": 262144}],
               "paid_base_url": "http://127.0.0.1:9", "helper": ["/usr/bin/true"], "key_ttl_s": 60, "internal_port": 9,
               "key_file": str(kf), "ledger": str(tmp / "ledger.jsonl"), "strict_free": False,
               "local": {"hotswap": str(hotswap), "load_s": 30} if hotswap else None}
    app = ff.FrontApp(runtime, key, tmp / "ledger.jsonl", False)
    if app.local_pool is not None:
        app.local_pool.meta_dir = meta
    srv = ThreadingHTTPServer(("127.0.0.1", 0), ff.FrontHandler)
    srv.app = app
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    return srv, key, name


def _post(port, key, model):
    import urllib.request, urllib.error
    body = json.dumps({"model": model, "max_tokens": 8, "messages": [{"role": "user", "content": "hi"}]}).encode()
    req = urllib.request.Request(f"http://127.0.0.1:{port}/v1/messages", body,
                                 {"content-type": "application/json", "anthropic-version": "2023-06-01",
                                  "authorization": f"Bearer {key}"})
    try:
        with urllib.request.urlopen(req, timeout=30) as r:
            return r.status, r.read().decode()
    except urllib.error.HTTPError as exc:
        return exc.code, exc.read().decode()


def test_front_serves_a_local_route_and_ledgers_it(env):
    tmp, meta, ports, add_fake = env
    fake = add_fake()
    srv, key, name = _front(tmp, _hotswap(tmp, ports, meta), meta)
    try:
        status, text = _post(srv.server_address[1], key, name)
        assert status == 200 and "pong" in text, text[:200]
        assert fake.seen[-1]["body"]["model"] == "m"
        assert key not in json.dumps(fake.seen[-1]["headers"])
        rows = [json.loads(l) for l in (tmp / "ledger.jsonl").read_text().splitlines()]
        assert rows[-1]["served_by"] == "local:qwen-x" and rows[-1]["status"] == 200
    finally:
        srv.shutdown()
        srv.app.close()


def test_front_answers_a_named_503_when_the_load_fails(env, tmp_path):
    tmp, meta, ports, add_fake = env
    bad = tmp_path / "bad-hotswap.sh"
    bad.write_text("#!/bin/sh\necho 'out of memory' >&2\nexit 1\n")
    bad.chmod(0o755)
    srv, key, name = _front(tmp, bad, meta)
    try:
        status, text = _post(srv.server_address[1], key, name)
        assert status == 503 and "local model qwen-x failed to load" in text and "out of memory" in text, text[:300]
        rows = [json.loads(l) for l in (tmp / "ledger.jsonl").read_text().splitlines()]
        assert rows[-1]["status"] == 503
    finally:
        srv.shutdown()
        srv.app.close()


def test_local_routes_never_reach_the_litellm_config(tmp_path):
    import fa_broker
    from fa_broker_routes import Route
    cfg = fa_broker._write_config(tmp_path, [Route("claude-free-00000001", "x", "free", "local:qwen-x", 262144)])
    text = cfg.read_text()
    assert "local:" not in text and "claude-free-00000001" not in text and "anthropic/local" not in text


def test_the_aux_route_is_never_a_local_one():
    src = (REPO / "bin" / "fa_broker.py").read_text()
    assert 'next((r.name for r in free_routes if not r.upstream.startswith("local:")), None)' in src


def test_invalid_local_overrides_abort_naming_them(monkeypatch):
    monkeypatch.setenv("FA_BROKER_HOTSWAP", "/nonexistent/hotswap.sh")
    with pytest.raises(ValueError, match="FA_BROKER_HOTSWAP"):
        loc.hotswap_path()
    monkeypatch.setenv("FA_BROKER_LOCAL_LOAD_S", "soon")
    with pytest.raises(ValueError, match="FA_BROKER_LOCAL_LOAD_S"):
        loc.load_bound_s()
