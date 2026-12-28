#!/usr/bin/env python3
"""Local broker routes come from the dispatch ladder, one per model, labelled with their lane; a local model the
user's own server already serves is reached there (plan 2026-12-28-broker-auto-setup-and-restart, Task 7).
Scratch ladder files and fake servers only: no real local model is loaded or started."""

from __future__ import annotations

import json
import sys
import threading
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO / "bin"))
import fa_broker_local as loc  # noqa: E402
import fa_broker_routes as routes_mod  # noqa: E402

LADDER = {
    "order": [
        {"id": "nvidia-qwen4-35b", "kind": "remote", "alias": "nvidia-qwen4-35b", "display": "Qwen4 35B-A3B (NVIDIA)"},
        {"id": "local-qwen-op", "kind": "local", "alias": "qwen-9-operator", "display": "Qwen 9 (local, operator)", "smoke_tested": True},
        {"id": "local-qwen-th", "kind": "local", "alias": "qwen-9-thinking", "display": "Qwen 9 (local, thinking)", "smoke_tested": True},
        {"id": "local-kat", "kind": "local", "alias": "kat-x", "display": "KAT Coder V2.5 (local, fast, smaller)", "smoke_tested": True},
        {"id": "local-untested", "kind": "local", "alias": "raw-y", "display": "Raw Y (local)", "smoke_tested": False},
        {"id": "local-banned", "kind": "local", "alias": "banned-z", "display": "Banned Z (local)", "smoke_tested": True},
        {"id": "local-qwen4", "kind": "local", "alias": "qwen4-35b-a3b-oq4e", "display": "Qwen4 35B-A3B (local)", "smoke_tested": True},
    ],
    "exclusions": [{"id": "local-banned", "reason": "test"}],
}


def _ladder(tmp_path: Path) -> Path:
    p = tmp_path / "dispatch-preferences.json"
    p.write_text(json.dumps(LADDER))
    return p


def test_ladder_locals_one_per_model_minus_exclusions_and_untested(tmp_path):
    got = loc.ladder_locals(_ladder(tmp_path))
    assert got == [("qwen-9-operator", "Qwen 9"), ("kat-x", "KAT Coder V2.5"), ("qwen4-35b-a3b-oq4e", "Qwen4 35B-A3B")]


def test_an_unreadable_ladder_offers_no_local_route(tmp_path):
    bad = tmp_path / "broken.json"
    bad.write_text("{not json")
    assert loc.ladder_locals(bad) == []
    assert loc.ladder_locals(tmp_path / "missing.json") == []


def test_local_labels_name_the_lane(tmp_path, monkeypatch):
    md = tmp_path / "m"
    md.mkdir()
    (md / "config.json").write_text(json.dumps({"max_position_embeddings": 262144}))
    monkeypatch.setattr(loc, "_on_disk_dirs", lambda aliases: {a: md for a in aliases})
    routes = loc.local_routes([("qwen4-35b-a3b-oq4e", "Qwen4 35B-A3B")])
    assert [(r.label, r.upstream) for r in routes] == [("Qwen4 35B-A3B · local", "local:qwen4-35b-a3b-oq4e")]


def test_remote_labels_name_their_provider():
    order = [{"id": "nvidia-qwen4-35b", "kind": "remote", "provider": "nvidia", "model": "qwen/qwen4-35b-a3b",
              "display": "Alibaba Qwen4 35B-A3B"}]
    rows = [{"alias": "nvidia-qwen4-35b", "provider": "nvidia", "model_id": "qwen/qwen4-35b-a3b", "display": "Alibaba Qwen4 35B-A3B",
             "tier": "free", "has_key": "1", "broken": "0"}]
    got = routes_mod.load_roster_routes(rows, {}, {"nvidia:qwen/qwen4-35b-a3b": {"context": 490000}})
    assert [r.label for r in got if r.kind == "free"] == ["Alibaba Qwen4 35B-A3B · NVIDIA"]
    assert order  # the same row shape load_roster_routes builds


# --- the user's live server: requests only, never a second copy -------------------------------------------

class _Fake(BaseHTTPRequestHandler):
    seen: list = []

    def log_message(self, *a):
        pass

    def do_POST(self):
        n = int(self.headers.get("content-length") or 0)
        _Fake.seen.append(json.loads(self.rfile.read(n)))
        body = b'{"ok": true}'
        self.send_response(200)
        self.send_header("content-length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)


def _serve():
    srv = ThreadingHTTPServer(("127.0.0.1", 0), _Fake)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    return srv


def test_a_model_the_live_server_serves_is_sent_there_without_a_load(tmp_path, monkeypatch):
    hotswap = tmp_path / "hotswap"
    hotswap.write_text("#!/bin/sh\necho SHOULD-NOT-RUN >> \"$0.ran\"\nexit 1\n")
    hotswap.chmod(0o755)
    monkeypatch.setattr(loc, "_shared_server", lambda alias: (8060, "Qwen4-35B-A3B-oQ4e-mtp") if alias == "qwen4-35b-a3b-oq4e" else None)
    pool = loc.LocalPool(str(hotswap), load_s=5, meta_dir=tmp_path)
    assert pool.port_for("qwen4-35b-a3b-oq4e") == (8060, "Qwen4-35B-A3B-oQ4e-mtp")
    assert not (tmp_path / "hotswap.ran").exists(), "a model the live server serves must never be loaded again"


def test_a_shared_server_inside_the_proxy_band_is_refused(tmp_path, monkeypatch):
    monkeypatch.setattr(loc, "_shared_server", lambda alias: (loc.PROXY_BAND[0], "m"))
    hotswap = tmp_path / "hotswap"
    hotswap.write_text("#!/bin/sh\nexit 1\n")
    hotswap.chmod(0o755)
    pool = loc.LocalPool(str(hotswap), load_s=5, meta_dir=tmp_path)
    try:
        pool.port_for("qwen4-35b-a3b-oq4e")
    except loc.LocalLoadError as exc:
        assert "live session bands" in str(exc)
    else:
        raise AssertionError("a port in the live proxy band was accepted")


def test_the_shared_server_lookup_uses_the_repo_helper(monkeypatch, tmp_path):
    cfg = tmp_path / "local-fallback.json"
    cfg.write_text(json.dumps({"ram_alias": "other-alias", "model_id": "M", "server": {"host": "127.0.0.1", "port": 9}}))
    monkeypatch.setenv("LA_LOCAL_FALLBACK_CONFIG", str(cfg))
    assert loc._shared_server("qwen4-35b-a3b-oq4e") is None  # alias mismatch: the helper says no, nothing raised


def test_local_requests_never_ride_an_env_proxy(monkeypatch):
    srv = _serve()
    try:
        for var in ("http_proxy", "HTTP_PROXY", "all_proxy", "ALL_PROXY"):
            monkeypatch.setenv(var, "http://127.0.0.1:9")  # a dead proxy: a request sent there fails
        monkeypatch.delenv("no_proxy", raising=False)
        monkeypatch.delenv("NO_PROXY", raising=False)
        # urlopen caches ONE opener per process, built with the proxy env of its first use: reset it, or a
        # regression back to plain urlopen passes inertly after any earlier no-proxy request in this worker
        monkeypatch.setattr(urllib.request, "_opener", None)
        resp = loc.forward(srv.server_address[1], "served-model", "/v1/messages", {"content-type": "application/json"},
                           json.dumps({"model": "x", "messages": []}).encode(), timeout=10)
        assert resp.status == 200
        assert _Fake.seen[-1]["model"] == "served-model"
    finally:
        srv.shutdown()


class _Models(BaseHTTPRequestHandler):
    def log_message(self, *a):
        pass

    def do_GET(self):
        body = b'{"data": []}'
        self.send_response(200)
        self.send_header("content-length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)


def test_the_liveness_probe_never_rides_an_env_proxy(monkeypatch):
    srv = ThreadingHTTPServer(("127.0.0.1", 0), _Models)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    try:
        for var in ("http_proxy", "HTTP_PROXY", "all_proxy", "ALL_PROXY"):
            monkeypatch.setenv(var, "http://127.0.0.1:9")
        monkeypatch.delenv("no_proxy", raising=False)
        monkeypatch.delenv("NO_PROXY", raising=False)
        # urlopen caches ONE opener per process, built with the proxy env of its first use: reset it, or a
        # regression back to plain urlopen passes inertly after any earlier no-proxy request in this worker
        monkeypatch.setattr(urllib.request, "_opener", None)
        assert loc._answers(srv.server_address[1]) is True, "a cached local port read as dead under an env proxy"
    finally:
        srv.shutdown()


def test_a_shared_server_in_the_session_band_or_with_a_bad_port_is_refused(tmp_path, monkeypatch):
    hotswap = tmp_path / "hotswap"
    hotswap.write_text("#!/bin/sh\nexit 1\n")
    hotswap.chmod(0o755)
    for bad in ((8005, "m"), ("8060", "m"), (None, "m")):
        monkeypatch.setattr(loc, "_shared_server", lambda alias, bad=bad: bad)
        pool = loc.LocalPool(str(hotswap), load_s=5, meta_dir=tmp_path)
        try:
            pool.port_for("qwen4-35b-a3b-oq4e")
        except loc.LocalLoadError:
            continue
        raise AssertionError(f"shared server {bad!r} was accepted")


class _Redirect(BaseHTTPRequestHandler):
    target = ""

    def log_message(self, *a):
        pass

    def do_POST(self):
        self.send_response(302)  # urllib follows a 302 on its own (as a GET): 307 alone would prove nothing
        self.send_header("location", _Redirect.target)
        self.send_header("content-length", "0")
        self.end_headers()


class _Elsewhere(BaseHTTPRequestHandler):
    hits: list = []

    def log_message(self, *a):
        pass

    def _hit(self):
        _Elsewhere.hits.append(self.command)
        self.send_response(200)
        self.send_header("content-length", "0")
        self.end_headers()

    do_GET = do_POST = _hit


def test_a_local_server_redirect_is_never_followed():
    elsewhere = ThreadingHTTPServer(("127.0.0.1", 0), _Elsewhere)  # stands in for an off-machine host
    threading.Thread(target=elsewhere.serve_forever, daemon=True).start()
    _Redirect.target = f"http://127.0.0.1:{elsewhere.server_address[1]}/v1/messages"
    redir = ThreadingHTTPServer(("127.0.0.1", 0), _Redirect)
    threading.Thread(target=redir.serve_forever, daemon=True).start()
    try:
        _Elsewhere.hits.clear()
        resp = loc.forward(redir.server_address[1], "m", "/v1/messages", {"content-type": "application/json"},
                           b'{"model": "x", "messages": [{"role": "user", "content": "private"}]}', timeout=10)
        assert resp.status == 302, "the redirect comes back as the answer"
        assert _Elsewhere.hits == [], "the request followed the redirect to another host"
    finally:
        redir.shutdown()
        elsewhere.shutdown()
