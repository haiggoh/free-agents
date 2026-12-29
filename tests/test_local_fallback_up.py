#!/usr/bin/env python3
"""tests/test_local_fallback_up.py — 0.93.0: the flock-guarded local fallback starter.

Every test drives bin/la-local-fallback-up.sh with a STUB omlx (records argv, serves
/v1/models and one completion on the configured port) and a stub la-ram-preflight.sh —
never the real 33 GB load (that receipt is the ship task's dogfood). Ports are scratch
(864x), never 8060, never the protected bands. Servers are stopped by the pid the run
recorded (omlx.pid), never a pattern kill.
"""
import json
import os
import signal
import socket
import subprocess
import sys
import tempfile
import textwrap
import time
import unittest
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
SCRIPT = ROOT / "bin" / "la-local-fallback-up.sh"


def _free_port():
    """Return a currently-free TCP port on localhost (ephemeral bind, then release).

    Each test needs its own port: a module-level constant collides with live machine
    state (a server left listening on 8642) and with other tests in the same run,
    so models_up() short-circuits with 200 before the script under test is exercised.
    """
    s = socket.socket()
    try:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]
    finally:
        s.close()

STUB_OMLX = textwrap.dedent("""\
    #!/usr/bin/env python3
    import json, os, sys
    from http.server import BaseHTTPRequestHandler, HTTPServer
    with open(os.environ['STUB_OMLX_ARGV'], 'a') as f:
        f.write(json.dumps(sys.argv[1:]) + '\\n')
    port = int(sys.argv[sys.argv.index('--port') + 1])
    class H(BaseHTTPRequestHandler):
        def log_message(self, *a): pass
        def _send(self, obj, code=200):
            body = json.dumps(obj).encode()
            self.send_response(code)
            self.send_header('Content-Type', 'application/json')
            self.send_header('Content-Length', str(len(body)))
            self.end_headers()
            self.wfile.write(body)
        def do_GET(self):
            if self.path.endswith('/models'):
                self._send({'data': [{'id': 'Qwen4-35B-A3B-oQ4e-mtp'}]})
            else:
                self.send_response(404); self.end_headers()
        def do_POST(self):
            self.rfile.read(int(self.headers.get('Content-Length', 0)))
            if os.environ.get('STUB_FAIL_GENERATION'):
                self.send_response(500); self.end_headers(); return
            self._send({'choices': [{'message': {'role': 'assistant', 'content': 'ok'}}]})
    HTTPServer.allow_reuse_address = True
    HTTPServer(('127.0.0.1', port), H).serve_forever()
    """)

PREFLIGHT_OK = "#!/bin/sh\nexit 0\n"
PREFLIGHT_NO = "#!/bin/sh\necho 'would not fit' >&2\nexit 1\n"


class LocalFallbackUpTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.state = self.root / "state"
        self.state.mkdir()
        stubs = self.root / "stubs"
        stubs.mkdir()
        (stubs / "omlx").write_text(STUB_OMLX)
        os.chmod(stubs / "omlx", 0o755)
        (stubs / "la-ram-preflight.sh").write_text(PREFLIGHT_OK)
        os.chmod(stubs / "la-ram-preflight.sh", 0o755)
        self.argv_file = self.root / "omlx-argv.log"
        self.port = _free_port()
        self._write_cfg()
        self.env = dict(os.environ,
                        PATH=f"{stubs}:{os.environ['PATH']}",
                        LA_LOCAL_FALLBACK_CONFIG=str(self.cfg_path),
                        STUB_OMLX_ARGV=str(self.argv_file))

    def _write_cfg(self):
        self.cfg_path = self.root / "local-fallback.json"
        self.cfg_path.write_text(json.dumps({
            "member": "local:Qwen4-35B-A3B-oQ4e-mtp",
            "model_id": "Qwen4-35B-A3B-oQ4e-mtp",
            "provider": "local",
            "server": {"host": "127.0.0.1", "port": self.port,
                       "base_url": f"http://127.0.0.1:{self.port}/v1"},
            "state_dir": str(self.state),
            "up_script": "bin/la-local-fallback-up.sh",
            "ram_alias": "qwen4-35b-a3b-oq4e",
            "log": "start.log"}))

    def _run(self, *args, env=None, timeout=180):
        return subprocess.run(["bash", str(SCRIPT), *args], env=env or self.env,
                              text=True, capture_output=True, timeout=timeout)

    def _server_up(self, timeout=25):
        deadline = time.time() + timeout
        while time.time() < deadline:
            try:
                with urllib.request.urlopen(
                        f"http://127.0.0.1:{self.port}/v1/models", timeout=1) as r:
                    if r.status == 200:
                        return True
            except Exception:
                time.sleep(0.2)
        return False

    def _kill_started_server(self):
        """Stop a server the SCRIPT started, by the pid it recorded (Do-not rule)."""
        pf = self.state / "omlx.pid"
        if pf.exists():
            try:
                os.kill(int(pf.read_text().strip()), signal.SIGTERM)
            except (ProcessLookupError, ValueError):
                pass

    def _start_stub_server(self):
        stub = subprocess.Popen(
            [sys.executable, str(self.root / "stubs" / "omlx"), "serve",
             "--base-path", str(self.state / "omlx"),
             "--model-dir", str(self.state / "models"),
             "--port", str(self.port)],
            env=self.env, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        self.addCleanup(stub.kill)
        self.assertTrue(self._server_up(), "stub server did not come up")
        return stub

    def test_help_exits_zero(self):
        r = self._run("--help")
        self.assertEqual(r.returncode, 0)
        self.assertIn("flock", r.stdout, "the lock story must be documented in --help")

    def test_already_up_is_idempotent(self):
        self._start_stub_server()
        r = self._run()
        self.assertEqual(r.returncode, 0, r.stderr)
        # one argv line = our direct stub start only; the script started nothing
        self.assertEqual(self.argv_file.read_text().count("serve"), 1)
        self.assertFalse((self.state / "omlx.pid").exists(), "no pidfile for a server we did not start")

    def test_two_concurrent_callers_start_exactly_one_server(self):
        self.addCleanup(self._kill_started_server)
        procs = [subprocess.Popen(["bash", str(SCRIPT)], env=self.env, text=True,
                                  stdout=subprocess.PIPE, stderr=subprocess.PIPE)
                 for _ in range(2)]
        outs = [p.communicate(timeout=180) for p in procs]
        self.assertEqual([p.returncode for p in procs], [0, 0], f"{outs}")
        self.assertTrue(self._server_up())
        self.assertEqual(self.argv_file.read_text().count("serve"), 1,
                         "exactly ONE server start, no double start")
        # spawn-seam: the argv the script builds is the shape real omlx serve accepts
        argv = json.loads(self.argv_file.read_text().splitlines()[0])
        self.assertEqual(argv[0], "serve")
        self.assertEqual(argv[argv.index("--port") + 1], str(self.port))
        self.assertEqual(argv[argv.index("--model-dir") + 1], str(self.state / "models"))
        self.assertIn("--base-path", argv)

    def test_preflight_refusal_starts_nothing(self):
        (self.root / "stubs" / "la-ram-preflight.sh").write_text(PREFLIGHT_NO)
        r = self._run()
        self.assertEqual(r.returncode, 3, r.stderr)
        self.assertIn("RAM preflight refused", r.stderr)
        self.assertFalse(self.argv_file.exists(), "omlx must never be invoked")
        self.assertIn("refused: memory", (self.state / "start.log").read_text())

    def test_stale_lock_is_reclaimed(self):
        self.addCleanup(self._kill_started_server)
        holder = subprocess.Popen(
            [sys.executable, "-c",
             "import fcntl, os, sys, time\n"
             "fd = os.open(sys.argv[1], os.O_CREAT | os.O_RDWR, 0o600)\n"
             "fcntl.flock(fd, fcntl.LOCK_EX)\n"
             "print('held', flush=True)\n"
             "time.sleep(300)",
             str(self.state / "local-fallback.lock")],
            stdout=subprocess.PIPE, text=True)
        self.addCleanup(holder.kill)
        self.assertEqual(holder.stdout.readline().strip(), "held")
        os.kill(holder.pid, signal.SIGKILL)
        holder.wait()
        holder.stdout.read()  # drain: holder is dead, read hits EOF and closes the pipe
        r = self._run()
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertTrue(self.argv_file.exists(), "omlx must start after the dead holder")

    def test_readiness_requires_real_generation(self):
        self.addCleanup(self._kill_started_server)  # belt: the script stops its own failed start
        env = dict(self.env, STUB_FAIL_GENERATION="1")
        r = self._run(env=env)
        self.assertEqual(r.returncode, 7, r.stderr)
        self.assertIn("generation failed", r.stderr)
        self.assertIn("failed: generation", (self.state / "start.log").read_text())

    def test_missing_omlx_is_loud(self):
        stubs2 = self.root / "stubs2"
        stubs2.mkdir()
        (stubs2 / "la-ram-preflight.sh").write_text(PREFLIGHT_OK)
        os.chmod(stubs2 / "la-ram-preflight.sh", 0o755)
        env = dict(self.env, PATH=f"{stubs2}:/usr/bin:/bin")
        r = self._run(env=env)
        self.assertEqual(r.returncode, 4, r.stderr)
        self.assertIn("omlx not found", r.stderr)

    def test_check_flag_is_side_effect_free(self):
        r = self._run("--check")
        self.assertEqual(r.returncode, 1, "down: --check exits 1")
        self.assertFalse(self.argv_file.exists())
        self.assertFalse((self.state / "local-fallback.lock").exists())
        self._start_stub_server()
        r2 = self._run("--check")
        self.assertEqual(r2.returncode, 0, "up: --check exits 0")


if __name__ == "__main__":
    unittest.main()
