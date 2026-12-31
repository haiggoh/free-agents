"""R3.6 route conversions: every server-starting route declares a holder lifetime.

Routes and kinds (plan receipt):
  lowkey-cli.py (via hotswap)   one-shot -> once, --convo -> session, released at exit (--stop)
  librarian-dispatch.py --port  once, released at exit WITHOUT --stop (reuses, never starts)
  git-local-review              once on the discovered port, released at exit WITHOUT --stop
  tournament-dispatch.py        run on the scratch port for the whole run + server_<port>.meta
                                per launch; released at exit (kill_port already stops)
  csl / local-session.sh / new-local-window.sh   inherited from launch-claude-agent.sh (R3.4)
  free-agent-tool.py dispatches                  inherited from R3.3
"""
import importlib.util
import json
import os
import subprocess
import sys
import time
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "bin"))


def _load(name, path):
    spec = importlib.util.spec_from_file_location(name, path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


lad = _load("lad_r36", ROOT / "bin/lowkey-cli.py")
td = _load("tournament_r36", ROOT / "bin/tournament-dispatch.py")


def _stub_hotswap(tmp_path, meta):
    """A hotswap stub that registers a REAL holder via server_holders.py, like R3.2 hotswap."""
    sh = ROOT / "bin/server_holders.py"
    stub = tmp_path / "hotswap.sh"
    stub.write_text(
        "#!/bin/bash\n"
        f'hid=$(FA_HOTSWAP_META_DIR="{meta}" python3 "{sh}" add 8123 "$FA_HOLDER_KIND" '
        f'"$FA_HOLDER_OWNER_PID")\n'
        "echo SERVER_STARTED=1\necho SUCCESS_PORT=8123\necho DISPATCH_MODEL=m\necho HOLDER_ID=$hid\n",
        encoding="utf-8")
    stub.chmod(0o755)
    return stub


def test_lowkey_hotswap_registers_once_holder_and_release_removes_it(tmp_path, monkeypatch):
    meta = tmp_path / "meta"
    meta.mkdir()
    stub = _stub_hotswap(tmp_path, meta)
    monkeypatch.setenv("LA_LOWKEY_HOTSWAP_SCRIPT", str(stub))
    monkeypatch.setenv("FA_HOTSWAP_META_DIR", str(meta))
    lad.HOTSWAP_SCRIPT = str(stub)

    pr = lad.hotswap_get_port("m", holder_kind="once")
    assert pr[0] == 8123 and pr[1] == "m"          # tuple arity unchanged
    assert pr.holder_id, "HOLDER_ID line must be parsed"
    recs = list((meta / "holders/8123").glob("*.json"))
    assert len(recs) == 1
    assert json.loads(recs[0].read_text())["kind"] == "once"

    lad._release_holder(8123, pr.holder_id)
    for _ in range(50):
        if not list((meta / "holders/8123").glob("*.json")):
            break
        time.sleep(0.1)
    assert not list((meta / "holders/8123").glob("*.json")), "release must remove the holder"


def test_lowkey_convo_uses_session_kind(tmp_path, monkeypatch):
    meta = tmp_path / "meta"
    meta.mkdir()
    stub = _stub_hotswap(tmp_path, meta)
    monkeypatch.setenv("LA_LOWKEY_HOTSWAP_SCRIPT", str(stub))
    monkeypatch.setenv("FA_HOTSWAP_META_DIR", str(meta))
    lad.HOTSWAP_SCRIPT = str(stub)

    lad.hotswap_get_port("m", holder_kind="session")
    rec = json.loads(next((meta / "holders/8123").glob("*.json")).read_text())
    assert rec["kind"] == "session"


def test_tournament_write_server_meta(tmp_path, monkeypatch):
    """The tournament's direct launches must land in server_<port>.meta for reclaim."""
    monkeypatch.setenv("FA_HOTSWAP_META_DIR", str(tmp_path))
    td.write_server_meta(8123, 4242)
    txt = (tmp_path / "server_8123.meta").read_text(encoding="utf-8")
    assert "pid=4242" in txt


# --- end-to-end: reviewer routes hold the discovered port `once` while they run ------------

def _start_stub_llm(meta_dir, flag_file, stream):
    """Minimal OpenAI-shaped stub. On POST it records whether a holder for ITS OWN port
    existed mid-request (the delivery-shaped proof the route registered one), then answers."""
    import http.server
    import threading

    class H(http.server.BaseHTTPRequestHandler):
        def log_message(self, *a):
            pass

        def _json(self, obj, ctype="application/json"):
            body = json.dumps(obj).encode()
            self.send_response(200)
            self.send_header("Content-Type", ctype)
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def do_GET(self):
            if self.path.startswith("/v1/models"):
                self._json({"data": [{"id": "stub-model"}]})
            else:
                self.send_response(404)
                self.end_headers()

        def do_POST(self):
            port = self.server.server_address[1]
            hd = Path(meta_dir) / "holders" / str(port)
            seen = hd.is_dir() and any(hd.glob("*.json"))
            Path(flag_file).write_text("seen" if seen else "unseen", encoding="utf-8")
            length = int(self.headers.get("Content-Length") or 0)
            self.rfile.read(length)
            if stream:
                body = (b'data: {"choices":[{"delta":{"content":"fine. VERDICT: PASS"}}]}\n\n'
                        b'data: {"choices":[{"delta":{},"finish_reason":"stop"}],'
                        b'"usage":{"completion_tokens":5}}\n\n'
                        b'data: [DONE]\n\n')
                self._json_raw(body, "text/event-stream")
            else:
                self._json({"choices": [{"message": {"content": "ok\nVERDICT: PASS"},
                                         "finish_reason": "stop"}],
                            "usage": {"completion_tokens": 5}})

        def _json_raw(self, body, ctype):
            self.send_response(200)
            self.send_header("Content-Type", ctype)
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

    srv = http.server.HTTPServer(("127.0.0.1", 0), H)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    return srv


def _run(cmd, cwd, env_extra):
    env = {**os.environ, **env_extra}
    return subprocess.run(cmd, cwd=cwd, env=env, capture_output=True, text=True, timeout=120)


def test_librarian_holds_port_once_during_run_then_releases(tmp_path, monkeypatch):
    meta = tmp_path / "meta"
    meta.mkdir()
    flag = tmp_path / "flag"
    srv = _start_stub_llm(meta, flag, stream=True)
    port = int(srv.server_address[1])
    try:
        p = _run([sys.executable, str(ROOT / "bin/librarian-dispatch.py"),
                  "--port", str(port), "--prompt", "hi", "--no-ledger"],
                 cwd=ROOT, env_extra={"FA_HOTSWAP_META_DIR": str(meta)})
        assert p.returncode == 0, p.stderr[-800:]
        assert flag.read_text() == "seen", "librarian must hold the port while it runs"
        hd = meta / "holders" / str(port)
        assert not (hd.is_dir() and any(hd.glob("*.json"))), \
            "holder must be released at exit (without --stop: it did not start the server)"
    finally:
        srv.shutdown()


def test_git_local_review_holds_discovered_port_once(tmp_path, monkeypatch):
    meta = tmp_path / "meta"
    meta.mkdir()
    flag = tmp_path / "flag"
    srv = _start_stub_llm(meta, flag, stream=False)
    port = int(srv.server_address[1])
    repo = tmp_path / "repo"
    repo.mkdir()
    try:
        _run(["git", "init", "-q"], cwd=repo, env_extra={})
        (repo / "f.txt").write_text("one\n", encoding="utf-8")
        _run(["git", "-c", "user.email=t@t", "-c", "user.name=t", "add", "f.txt"], cwd=repo, env_extra={})
        _run(["git", "-c", "user.email=t@t", "-c", "user.name=t", "commit", "-qm", "init"],
             cwd=repo, env_extra={})
        (repo / "f.txt").write_text("one\ntwo\n", encoding="utf-8")
        _run(["git", "add", "f.txt"], cwd=repo, env_extra={})
        p = _run([sys.executable, str(ROOT / "bin/git-local-review"),
                  "--url", f"http://127.0.0.1:{port}/v1"],
                 cwd=repo, env_extra={"FA_HOTSWAP_META_DIR": str(meta)})
        assert p.returncode == 0, p.stderr[-800:] + p.stdout[-400:]
        assert flag.read_text() == "seen", "git-local-review must hold the port while reviewing"
        hd = meta / "holders" / str(port)
        assert not (hd.is_dir() and any(hd.glob("*.json"))), "holder released at exit"
    finally:
        srv.shutdown()
