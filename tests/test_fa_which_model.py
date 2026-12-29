#!/usr/bin/env python3
"""tests/test_fa_which_model.py — the served-model detector (waypoint nvidia-mistral-large4-is-eol,
Action 2): ask a session's LiteLLM proxy which model ACTUALLY served a turn.

Waypoint recipe (measured 2026-12-18): probe the proxy's /v1/messages and read the response's
.model — LiteLLM names the ACTUAL upstream (e.g. nvidia_nim/stepfun-ai/step-5-preview), not the
requested spoof id. The fallback chain in config only predicts; the response proves.

The master key is read from the proxy yaml into the script only — these tests assert it is
never echoed to stdout/stderr and that the mock server received it as the x-api-key header.
"""
import json
import os
import subprocess
import threading
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
SCRIPT = ROOT / "bin" / "fa-which-model.sh"
KEY = "sk-test-key-abc123"
SERVED = "nvidia_nim/stepfun-ai/step-5-preview"


class _MockProxy(BaseHTTPRequestHandler):
    mode = "ok"            # ok | badjson | error500 | slow
    seen = {}              # headers + path + body, recorded per request

    def do_POST(self):
        body = self.rfile.read(int(self.headers.get("Content-Length", 0)))
        _MockProxy.seen = {"key": self.headers.get("x-api-key"),
                           "path": self.path, "body": body.decode()}
        if _MockProxy.mode == "slow":
            import time
            time.sleep(3)
        if _MockProxy.mode == "error500":
            self.send_response(500)
            self.end_headers()
            self.wfile.write(b'{"error":"upstream"}')
            return
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.end_headers()
        if _MockProxy.mode == "badjson":
            self.wfile.write(b"not-json-at-all")
        else:
            self.wfile.write(json.dumps({
                "id": "msg_1", "type": "message", "role": "assistant",
                "model": SERVED,
                "content": [{"type": "text", "text": "pong"}],
            }).encode())

    def log_message(self, *a):  # silence request logging
        pass


def _start_server():
    srv = ThreadingHTTPServer(("127.0.0.1", 0), _MockProxy)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    return srv


def _rundir(tmp, port):
    rd = tmp / "local-agents-remote"
    rd.mkdir(parents=True, exist_ok=True)
    (rd / f"proxy-{port}.yaml").write_text(
        f"model: {SERVED}\nmaster_key: {KEY}\n")
    return tmp


class WhichModelTests(unittest.TestCase):
    def setUp(self):
        _MockProxy.mode = "ok"
        _MockProxy.seen = {}
        self.srv = _start_server()
        self.port = self.srv.server_address[1]
        self._tmps = []

    def tearDown(self):
        self.srv.shutdown()
        for t in self._tmps:
            t.cleanup()

    def _tmp(self):
        import tempfile
        t = tempfile.TemporaryDirectory()
        self._tmps.append(t)
        return Path(t.name)

    def run_script(self, args, tmp, extra_env=None):
        env = dict(os.environ, TMPDIR=str(tmp))
        env.update(extra_env or {})
        r = subprocess.run(["bash", str(SCRIPT), *args], env=env,
                           text=True, capture_output=True, timeout=60,
                           stdin=subprocess.DEVNULL, cwd=str(ROOT))
        return r

    def test_reports_the_served_model_and_hides_the_key(self):
        r = self.run_script([str(self.port)], _rundir(self._tmp(), self.port))
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertIn(SERVED, r.stdout)
        self.assertNotIn(KEY, r.stdout + r.stderr, "the master key must never be echoed")
        self.assertEqual(_MockProxy.seen["key"], KEY, "the mock must receive the key")
        self.assertEqual(_MockProxy.seen["path"], "/v1/messages")
        self.assertIn("claude-opus-5-5", _MockProxy.seen["body"])

    def test_json_envelope(self):
        r = self.run_script([str(self.port), "--json"], _rundir(self._tmp(), self.port))
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        env = json.loads(r.stdout)
        self.assertEqual(env["served"], SERVED)
        self.assertEqual(env["http"], 200)
        self.assertEqual(env["requested"], "claude-opus-5-5")

    def test_help_lists_usage_and_probes_nothing(self):
        r = self.run_script(["--help"], self._tmp())
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertIn("Usage", r.stdout + r.stderr)
        self.assertEqual(_MockProxy.seen, {}, "--help must not send a request")

    def test_missing_proxy_yaml_exits_2(self):
        r = self.run_script([str(self.port)], self._tmp())
        self.assertEqual(r.returncode, 2)
        self.assertIn("proxy", (r.stdout + r.stderr).lower())

    def test_unknown_flag_exits_2(self):
        r = self.run_script(["--nope", str(self.port)], self._tmp())
        self.assertEqual(r.returncode, 2)

    def test_non_numeric_port_exits_2(self):
        r = self.run_script(["abc"], self._tmp())
        self.assertEqual(r.returncode, 2)

    def test_bad_json_exits_4(self):
        _MockProxy.mode = "badjson"
        r = self.run_script([str(self.port)], _rundir(self._tmp(), self.port))
        self.assertEqual(r.returncode, 4)

    def test_upstream_500_exits_3(self):
        _MockProxy.mode = "error500"
        r = self.run_script([str(self.port)], _rundir(self._tmp(), self.port))
        self.assertEqual(r.returncode, 3)
        self.assertIn("500", r.stdout + r.stderr)

    def test_slow_proxy_honors_LA_FA_TIMEOUT_and_says_timed_out(self):
        # live finding 2026-12-22: the GLM lane's door charge + 429 cooling outran the
        # hardcoded 120s; the message must say "timed out", not "(proxy down?)"
        _MockProxy.mode = "slow"
        r = self.run_script([str(self.port)], _rundir(self._tmp(), self.port),
                            {"LA_FA_TIMEOUT": "1"})
        self.assertEqual(r.returncode, 3, r.stdout + r.stderr)
        self.assertIn("timed out", r.stderr)
        self.assertNotIn("proxy down?", r.stderr)

    def test_xtrace_from_the_caller_does_not_print_the_key(self):
        # review 2026-12-27 (Gemini 3.8 Flash): an inherited xtrace (SHELLOPTS=xtrace, bash -x)
        # traced `KEY=…` and the printf to stderr. The script must switch tracing off itself.
        r = self.run_script([str(self.port)], _rundir(self._tmp(), self.port),
                            {"SHELLOPTS": "xtrace"})
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr[-800:])
        self.assertNotIn(KEY, r.stdout + r.stderr, "an inherited xtrace must not leak the key")

    def test_empty_LA_FA_TIMEOUT_is_rejected_not_defaulted(self):
        # an explicit override that is set but invalid fails loudly; only UNSET means default
        r = self.run_script([str(self.port)], _rundir(self._tmp(), self.port), {"LA_FA_TIMEOUT": ""})
        self.assertEqual(r.returncode, 2, r.stdout + r.stderr)
        self.assertIn("LA_FA_TIMEOUT", r.stderr)
        self.assertEqual(_MockProxy.seen, {}, "an invalid override must stop before any request")

    def test_key_never_reaches_the_curl_argv(self):
        # review finding 2026-12-22 (Gemini 3.8 Flash): -H "x-api-key: $KEY" puts the key on
        # the curl argv, ps-visible for the whole probe. The key must travel via --config -
        # (stdin), not argv.
        tmp = _rundir(self._tmp(), self.port)
        shim = tmp / "shim"
        shim.mkdir()
        argv_file = tmp / "curl-argv.txt"
        fake_curl = shim / "curl"
        # record argv, then emit a canned response shaped like `curl -w '\n%{http_code}'`
        # output (body, newline, code, NO trailing newline)
        fake_curl.write_text(
            '#!/bin/sh\n'
            'printf "%s\\n" "$@" > "$FA_CURL_ARGV_FILE"\n'
            'printf \'{"model":"%s"}\\n%s\' "$FA_SERVED" 200\n')
        fake_curl.chmod(0o755)
        r = self.run_script([str(self.port)], tmp, {
            "PATH": f"{shim}:{os.environ['PATH']}",
            "FA_CURL_ARGV_FILE": str(argv_file),
            "FA_SERVED": SERVED,
        })
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertIn(SERVED, r.stdout)
        argv_text = argv_file.read_text()
        self.assertNotIn(KEY, argv_text, "the master key must not sit on the curl argv (ps-visible)")
        self.assertIn("--config", argv_text, "the key must travel via --config - (stdin)")


if __name__ == "__main__":
    unittest.main()
