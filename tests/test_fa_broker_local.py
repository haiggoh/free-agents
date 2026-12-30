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


@pytest.mark.parametrize("port", [8000, 8005, 8010])
def test_a_port_in_the_live_session_band_is_refused(tmp_path, port):
    # waypoint fa-broker-hotswap-session-band: live local sessions are served on 8000-8010 too, so a hotswap that
    # answers one of those ports must never get broker traffic (the shared-server path refuses it since 54c7e5ea)
    hs = tmp_path / "hs.sh"
    hs.write_text(f"#!/bin/sh\necho SUCCESS_PORT={port}\n")
    hs.chmod(0o755)
    with pytest.raises(loc.LocalLoadError, match=str(port)):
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
    routes = loc.local_routes([("qwen-x", "Qwen X"), ("not-downloaded", "Not Downloaded")])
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


# M2 review (out-of-family, 2026-12-27)
def test_a_different_alias_fails_fast_while_another_loads(env):
    tmp, meta, ports, add_fake = env
    add_fake()
    pool = loc.LocalPool(str(_hotswap(tmp, ports, meta, sleep=3)), load_s=30, meta_dir=meta)
    t = threading.Thread(target=lambda: pool.port_for("qwen-a"))
    t.start()
    import time as _t
    _t.sleep(0.5)
    t0 = _t.time()
    with pytest.raises(loc.LocalLoadError, match="qwen-a.*loading"):
        pool.port_for("qwen-b")
    assert _t.time() - t0 < 1.0
    t.join()


def test_a_cached_alias_is_served_while_another_loads(env):
    tmp, meta, ports, add_fake = env
    first = add_fake()
    add_fake()
    pool = loc.LocalPool(str(_hotswap(tmp, ports, meta)), load_s=30, meta_dir=meta)
    pool.port_for("qwen-a")
    pool.hotswap = str(_hotswap(tmp, ports, meta, sleep=3))
    t = threading.Thread(target=lambda: pool.port_for("qwen-b"))
    t.start()
    import time as _t
    _t.sleep(0.5)
    t0 = _t.time()
    assert pool.port_for("qwen-a") == (first.port, "m")
    assert _t.time() - t0 < 1.5
    t.join()


def test_registry_resolution_timeout_is_a_value_error(monkeypatch):
    def hang(*a, **k):
        raise subprocess.TimeoutExpired(cmd="bash", timeout=60)
    monkeypatch.setattr(loc.subprocess, "run", hang)
    with pytest.raises(ValueError, match="registry"):
        loc._on_disk_dirs(["qwen-x"])


def test_a_stalled_local_body_is_ledgered_and_the_front_keeps_serving(env, monkeypatch):
    tmp, meta, ports, add_fake = env
    import socket as _s
    stall = _s.socket()
    stall.bind(("127.0.0.1", 0))
    stall.listen(4)
    sport = stall.getsockname()[1]

    def serve():
        while True:
            try:
                c, _ = stall.accept()
            except OSError:
                return
            c.recv(65536)
            c.sendall(b"HTTP/1.1 200 OK\r\ncontent-type: application/json\r\ncontent-length: 999\r\n\r\n{\"partial\":")
    threading.Thread(target=serve, daemon=True).start()
    (meta / f"server_{sport}.meta").write_text(f"alias=qwen-x\npid={os.getpid()}\n")
    hs = tmp / "stall-hs.sh"
    hs.write_text(f"#!/bin/sh\necho DISPATCH_MODEL=m\necho SUCCESS_PORT={sport}\n")
    hs.chmod(0o755)
    monkeypatch.setenv("FA_BROKER_LITELLM_TIMEOUT_S", "1")
    srv, key, name = _front(tmp, hs, meta)
    try:
        try:
            _post(srv.server_address[1], key, name)
        except Exception:
            pass  # the client may see a truncated body; the point is what the front does next
        rows = [json.loads(l) for l in (tmp / "ledger.jsonl").read_text().splitlines()]
        assert rows[-1]["status"] == 502, rows[-1]
        import urllib.request
        with urllib.request.urlopen(f"http://127.0.0.1:{srv.server_address[1]}/health", timeout=5) as r:
            assert r.status == 200
    finally:
        stall.close()
        srv.shutdown()
        srv.app.close()


def test_a_local_alias_colliding_with_a_roster_route_aborts(monkeypatch):
    import fa_broker_routes as fr
    monkeypatch.setattr(fr, "roster_rows", lambda: [{"alias": "qwen-x", "provider": "nvidia", "display": "X", "tier": "unknown",
                                                    "local_capable": "1", "has_key": "1", "broken": "0", "model_id": "a/b"}])
    monkeypatch.setattr(fr, "load_policy", lambda: {"local_aliases": ["qwen-x"]})
    monkeypatch.setattr(loc, "_on_disk_dirs", lambda a: {})
    import fa_broker_local as real_loc
    monkeypatch.setattr(real_loc, "local_routes", lambda aliases: [fr.Route(fr.route_name("qwen-x"), "x", "free", "local:qwen-x", 1)])
    with pytest.raises(ValueError, match="collision"):
        fr.build_routes(None, {})


# final review (GLM 5.3 Flash, 2026-12-27)
def test_entry_renders_exactly_the_running_brokers_routes(tmp_path, monkeypatch):
    import fa_broker_entry as fe
    import fa_broker_routes as fr
    monkeypatch.setattr(fr, "roster_rows", lambda: (_ for _ in ()).throw(AssertionError("roster must not re-run")))
    served = fr.Route(fr.route_name("qwen-x"), "qwen-x (local)", "free", "local:qwen-x", 262144)
    rt = tmp_path / "runtime.json"
    from dataclasses import asdict
    rt.write_text(json.dumps({"routes": [asdict(served)]}))
    default = tmp_path / "default.json"
    default.write_text(json.dumps({"inferenceModels": [{"name": "claude-sonnet"}]}))
    key = tmp_path / "k"
    key.write_text("x" * 40)
    key.chmod(0o600)
    out = tmp_path / "entry.json"
    rc = fe.main(["--runtime", str(rt), "--default", str(default), "--base-url", "http://127.0.0.1:4135",
                  "--key-file", str(key), "--cred-kind", "static", "--out", str(out), "--with-model-list"])
    assert rc == 0
    names = [m["name"] for m in json.loads(out.read_text())["inferenceModels"]]
    assert served.name in names


def test_a_broken_footprint_helper_is_a_value_error(monkeypatch, tmp_path):
    monkeypatch.setattr(loc, "BIN", tmp_path)  # no estimate-model-footprint.py there
    with pytest.raises(ValueError, match="estimate-model-footprint"):
        loc._context_from_config()


def test_a_refused_load_names_the_reason_not_the_override_hint(tmp_path):
    # live 2026-12-27: the 503 showed hotswap's LAST line ("Override with LA_SKIP_RAM_PREFLIGHT=1 ...")
    hs = tmp_path / "refusing-hotswap.sh"
    hs.write_text("""#!/bin/sh
echo "Scanning ports 8000-8010 for a free slot..."
echo "    needs ~41.0 GB (weights 15.0 + 26.0 overhead) · available 36.0 GB · floor 16 GB · wired 41.8 of 128.0 GB"
echo "    swap already in use: 9.4 GB — the machine is ALREADY under pressure."
echo
echo "🛑 Not launching qwen-x on port 8000 — see the RAM preflight above."
echo "   Nothing was killed. Free memory yourself, or retry once a server exits."
echo "   Override with LA_SKIP_RAM_PREFLIGHT=1 if you are certain the numbers are wrong."
exit 1
""")
    hs.chmod(0o755)
    with pytest.raises(loc.LocalLoadError) as err:
        loc.LocalPool(str(hs), load_s=5, meta_dir=tmp_path).port_for("qwen-x")
    msg = str(err.value)
    assert "Not launching qwen-x" in msg and "needs ~41.0 GB" in msg and "available 36.0 GB" in msg
    assert "LA_SKIP_RAM_PREFLIGHT" not in msg  # an override hint is not a reason


def test_a_failure_without_a_marked_reason_still_shows_its_last_line(tmp_path):
    hs = tmp_path / "plain-fail.sh"
    hs.write_text("#!/bin/sh\necho 'starting'\necho 'out of memory' >&2\nexit 1\n")
    hs.chmod(0o755)
    with pytest.raises(loc.LocalLoadError, match="out of memory"):
        loc.LocalPool(str(hs), load_s=5, meta_dir=tmp_path).port_for("qwen-x")


def test_a_failed_load_fails_its_waiters_once_and_a_later_request_retries(tmp_path):
    """Review 2026-12-28 P1-8: after a failed load every waiter re-ran the same failing hotswap, one after
    another (N queued requests = N slow failures). Waiters of that load now share its error; a request
    that arrives after the failure still gets a fresh attempt."""
    calls = tmp_path / "calls.log"
    hs = tmp_path / "hs.sh"
    hs.write_text(f"#!/bin/sh\necho x >> '{calls}'\nsleep 1\necho 'no model' >&2\nexit 3\n")
    hs.chmod(0o755)
    pool = loc.LocalPool(str(hs), load_s=10, meta_dir=tmp_path)
    errors: list = []

    def call():
        try:
            pool.port_for("qwen-x")
        except loc.LocalLoadError as exc:
            errors.append(exc)
    ts = [threading.Thread(target=call) for _ in range(3)]
    [t.start() for t in ts]
    [t.join(timeout=20) for t in ts]
    assert len(errors) == 3, errors
    assert calls.read_text().count("x") == 1, "every waiter re-ran the failing hotswap"
    with pytest.raises(loc.LocalLoadError):
        pool.port_for("qwen-x")  # arrives after the failure: a fresh attempt
    assert calls.read_text().count("x") == 2


def test_a_waiter_never_gets_a_stale_error_from_an_earlier_failed_load(tmp_path):
    """QC 2026-12-29 on P1-8: with `except Exception`, a later load ending in a BaseException left the
    earlier load's error in place, and that load's waiters raised the stale error."""
    import time as _t
    pool = loc.LocalPool(str(tmp_path / "unused"), load_s=5, meta_dir=tmp_path)

    class Halt(BaseException):
        pass
    loads = iter([loc.LocalLoadError("FIRST load failed"), Halt("second load halted")])

    def fake_load(alias):
        exc = next(loads)
        if isinstance(exc, Halt):
            _t.sleep(0.5)  # the waiter queues up behind this load
        raise exc
    pool._load = fake_load
    with pytest.raises(loc.LocalLoadError, match="FIRST"):
        pool.port_for("qwen-x")
    got: list = []

    def waiter():
        _t.sleep(0.1)
        try:
            pool.port_for("qwen-x")
        except BaseException as exc:  # noqa: BLE001 — the test inspects what the waiter saw
            got.append(exc)
    w = threading.Thread(target=waiter)
    w.start()
    with pytest.raises(Halt):
        pool.port_for("qwen-x")
    w.join(timeout=10)
    assert got and "FIRST" not in str(got[0]), got
