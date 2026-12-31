#!/usr/bin/env python3
"""LiteLLM behaviour contract: start a REAL LiteLLM proxy (the installed pipx one, through our
trust wrapper and proxy hooks) against a fake upstream on 127.0.0.1, and assert what reaches
the upstream and what Claude Code gets back.

WHY: 0.38.1 depends on LiteLLM internals that a release can move without breaking any import
-- each item below was MEASURED on 1.105.1 and is a silent failure if it regresses:
  1. openai/ routes stay on /chat/completions (use_chat_completions_url_for_anthropic_messages);
     otherwise every non-NVIDIA provider 404s on /responses.
  2. A failure answers with the real error, not a cooldown "429 Try again in 5 seconds".
  3. An account refusal reaches the client as 402: LiteLLM's /v1/messages endpoint ignores a
     failure hook's return value, so la_proxy_hooks rewrites the exception in place.
  4. groq/ never carries prompt_cache_key.
  5. Native lane (supported_endpoints): the body is forwarded to /v1/messages with thinking and
     output_config.effort intact -- LiteLLM drops both for an unregistered id -- and per-turn
     effort is folded into the request.
  6. A 429 on the primary is answered by the first healthy fallback on the SAME port (spoofed
     and subagent ids, streaming and not; the generic "*" key rescues subagent ids), and an
     account refusal is NOT papered over by a fallback (test 3 runs with fallbacks configured).
  7. A model cooling in the rate limiter (per-model 429 classification) fails over with ZERO
     upstream hits and no 40 RPM slot spent: the pre-call hook raises at once.
Run after every LiteLLM upgrade (tests/litellm-upgrade-check.sh does). Never calls a real provider.

Usage: python3 tests/test_litellm_contract.py [-v]
Environment: LA_LITELLM_PY  interpreter of the LiteLLM install (default: the pipx venv)
"""
import json
import os
import socket
import subprocess
import sys
import tempfile
import threading
import time
import unittest
import urllib.error
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(Path(__file__).resolve().parent))          # for loadscale
import loadscale   # noqa: E402 — load-scaled timeouts (waypoint pty-litellm-venv-tests-flake)
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "bin"))
from rate_limiter import _cool_key  # noqa: E402 — the product's per-model cooldown key (0.69.1)
import pytest      # noqa: E402

LITELLM_PY = Path(os.environ.get("LA_LITELLM_PY") or
                  Path.home() / ".local/pipx/venvs/litellm/bin/python")
MASTER = "sk-local-agents-remote"


def free_port():
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def read_json_with_retry(path, timeout=10.0):
    """0.49.8: read the limiter state file tolerantly. The limiter writes it while the
    proxy serves; under gate load a read can land on an empty/partial file (JSONDecodeError
    at char 0 seen 2026-10-31, blocking a release). The value settles within a second."""
    deadline = time.time() + timeout
    last_err = ""
    while time.time() < deadline:
        try:
            return json.loads(path.read_text())
        except (json.JSONDecodeError, OSError) as e:
            last_err = str(e)
            time.sleep(0.1)
    raise AssertionError(f"state file {path} never became valid JSON within {timeout}s: {last_err}")


class StateFileReadTests(unittest.TestCase):
    # load_sensitive: spawns real litellm proxy processes
    @pytest.mark.load_sensitive
    def test_retries_until_the_state_file_becomes_valid_json(self):
        """0.49.8: the limiter writes its state file while the proxy serves; under gate
        load the read can land on an empty/partial file (JSONDecodeError at char 0, seen
        2026-10-31 blocking a release). The value settles within a second — poll for it."""
        d = tempfile.TemporaryDirectory()
        self.addCleanup(d.cleanup)
        p = Path(d.name) / "state.json"
        p.write_text("")                      # empty now, as during a torn write

        def fill():
            time.sleep(0.3)
            p.write_text('{"tokens": 5}')
        t = threading.Thread(target=fill)
        t.start()
        self.addCleanup(t.join)
        self.assertEqual(read_json_with_retry(p), {"tokens": 5})


class Upstream:
    """Fake provider: records every request; answers (status, body) planted per test."""

    def __init__(self):
        self.requests, self.status, self.body = [], 200, None
        self.path_status = {}  # per-path override, so one path can 429 while another stays healthy
        self.queue = []        # statuses for the NEXT requests, consumed in order (then the defaults)
        self.chat_usage = None  # planted usage for chat replies (None = the 1+1 default)
        self.delay = 0.0        # seconds to park EVERY request (overlapping-order tests)
        outer = self

        class H(BaseHTTPRequestHandler):
            def do_POST(self):
                raw = self.rfile.read(int(self.headers.get("content-length", 0)))
                body = json.loads(raw or b"{}")
                outer.requests.append({"path": self.path, "body": body})
                usage, delay = outer.chat_usage, outer.delay   # snapshot BEFORE parking
                if delay:
                    time.sleep(delay)
                status = (outer.queue.pop(0) if outer.queue
                          else outer.path_status.get(self.path, outer.status))
                if status != 200:
                    out = json.dumps(outer.body).encode()
                elif body.get("stream"):
                    self.send_response(200)
                    self.send_header("content-type", "text/event-stream")
                    self.end_headers()
                    if self.path.endswith("/v1/messages"):
                        events = ('data: {"type":"content_block_delta","index":0,'
                                  '"delta":{"type":"text_delta","text":"PONG"}}',
                                  'data: {"type":"message_delta","delta":{"stop_reason":"end_turn"},"usage":{}}',
                                  'data: [DONE]')
                    else:
                        events = ['data: {"id":"c1","object":"chat.completion.chunk",'
                                  '"choices":[{"index":0,"delta":{"content":"PONG"}}]}']
                        if usage:
                            # the final chunk carries the usage, as providers do; without
                            # it a streamed reply has NO usage for the success hook
                            events.append('data: {"id":"c1","object":"chat.completion.chunk",'
                                          '"choices":[],"usage":' + json.dumps(usage) + '}')
                        events.append('data: [DONE]')
                        events = tuple(events)
                    for e in events:
                        self.wfile.write(e.encode() + b"\n\n")
                    return
                elif self.path.endswith("/v1/messages"):
                    out = json.dumps({"id": "msg_1", "type": "message", "role": "assistant", "model": "x",
                                      "content": [{"type": "text", "text": "PONG"}], "stop_reason": "end_turn",
                                      "stop_sequence": None, "usage": {"input_tokens": 1, "output_tokens": 1}}).encode()
                else:
                    payload = {"id": "c1", "object": "chat.completion", "created": 1, "model": "x",
                               "service_tier": "on_demand", "choices": [{"index": 0, "finish_reason": "stop",
                                            "message": {"role": "assistant", "content": "PONG"}}]}
                    if usage is None:      # the fixture default: a small usage, as most providers send
                        payload["usage"] = {"prompt_tokens": 1, "completion_tokens": 1, "total_tokens": 2}
                    elif usage:            # planted usage; {} plants NO usage key (discriminant)
                        payload["usage"] = usage
                    out = json.dumps(payload).encode()
                self.send_response(status)
                self.send_header("content-type", "application/json")
                self.send_header("content-length", str(len(out)))
                self.end_headers()
                self.wfile.write(out)

            def log_message(self, *a):  # noqa: D401
                pass

        self.server = ThreadingHTTPServer(("127.0.0.1", 0), H)
        self.base = f"http://127.0.0.1:{self.server.server_port}"
        threading.Thread(target=self.server.serve_forever, daemon=True).start()


@unittest.skipUnless(LITELLM_PY.exists(), "no LiteLLM install at LA_LITELLM_PY / the pipx venv")
class LiteLLMContract(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.up = Upstream()
        cls.tmp = tempfile.TemporaryDirectory()
        d = Path(cls.tmp.name)
        os.symlink(ROOT / "bin/la_proxy_hooks.py", d / "la_proxy_hooks.py")
        settings = ("litellm_settings:\n  drop_params: true\n"
                    "  use_chat_completions_url_for_anthropic_messages: true\n"
                    "  disable_anthropic_gemini_context_caching_transform: true\n"
                    "  callbacks: [la_proxy_hooks.proxy_hooks]\n"
                    "router_settings:\n  retry_policy:\n    BadRequestErrorRetries: 1\n"
                    "    RateLimitErrorRetries: 0\n"
                    # The product shape (write_proxy_config): every spoofed id, the subagent
                    # catch-all, and the generic "*" key list the chain in order. A "claude-*"
                    # KEY does not match a subagent id (measured 2026-10-21) -- the "*" key is
                    # what rescues them.
                    "  fallbacks: [{\"claude-opus-5-5\": [\"la-fallback-1\", \"la-fallback-2\"]}, "
                    "{\"claude-*\": [\"la-fallback-1\", \"la-fallback-2\"]}, "
                    "{\"*\": [\"la-fallback-1\", \"la-fallback-2\"]}]\n"
                    "  disable_cooldowns: true\n"
                    f"general_settings:\n  master_key: {MASTER}\n")
        dep = lambda name, model, extra="": (  # noqa: E731
            f"  - model_name: {name}\n    litellm_params:\n      model: {model}\n"
            f"      api_key: sk-fixture\n      api_base: {cls.up.base}\n{extra}")
        native = '    model_info:\n      supported_endpoints: ["/v1/messages"]\n'
        cfg = d / "proxy.yaml"
        cfg.write_text("model_list:\n"
                       + dep("chat-route", "openai/vendor/chat-model")
                       + dep("groq-route", "groq/openai/gpt-oss-120b")
                       + dep("native-route", "openai/vendor/native-model", native)
                       # 0.40.0 contract: the SESSION shape -- spoofed id + subagent catch-all
                       # + fallback chain, exactly as write_proxy_config emits them. The
                       # fallbacks sit on the NATIVE path so a planted status can throttle
                       # the primary (/chat/completions) while the fallbacks stay healthy
                       # (/v1/messages) -- fixture plumbing, the failover mechanics are
                       # path-agnostic.
                       + dep("claude-opus-5-5", "openai/vendor/chat-model")
                       + dep("claude-*", "openai/vendor/chat-model")
                       + dep("la-fallback-1", "openai/vendor/fallback-model-1", native)
                       + dep("la-fallback-2", "openai/vendor/fallback-model-2", native)
                       + settings)
        cls.port = free_port()
        env = dict(os.environ, LA_REMOTE_PROVIDER="fixture", LA_PROXY_HOOKS_RATE_LIMIT="0",
                   LA_PASSTHROUGH_MODELS="vendor/native-model,vendor/fallback-model-1,vendor/fallback-model-2",
                   LITELLM_LOCAL_MODEL_COST_MAP="True")
        cls.log = open(d / "proxy.log", "w")
        cls.proc = subprocess.Popen([str(LITELLM_PY), str(ROOT / "bin/litellm-with-trust.py"),
                                     "--config", str(cfg), "--port", str(cls.port)],
                                    stdout=cls.log, stderr=subprocess.STDOUT, env=env, cwd=d)
        deadline = time.time() + 120 * loadscale.current_scale()
        while time.time() < deadline:
            if cls.proc.poll() is not None:
                raise RuntimeError("proxy died at startup:\n" + (d / "proxy.log").read_text()[-3000:])
            try:
                urllib.request.urlopen(f"http://127.0.0.1:{cls.port}/health/liveliness", timeout=2 * loadscale.current_scale())
                return
            except Exception:
                time.sleep(1)
        raise RuntimeError("proxy not ready in 120s")

    @classmethod
    def tearDownClass(cls):
        cls.proc.terminate()
        try:
            cls.proc.wait(10)
        except subprocess.TimeoutExpired:
            cls.proc.kill()
        cls.log.close()
        cls.up.server.shutdown()
        if os.environ.get("LA_CONTRACT_KEEP_LOG"):
            print((Path(cls.tmp.name) / "proxy.log").read_text()[-6000:])
        cls.tmp.cleanup()

    def setUp(self):
        self.up.requests.clear()
        self.up.status, self.up.body = 200, None
        self.up.path_status = {}

    def post(self, body):
        req = urllib.request.Request(
            f"http://127.0.0.1:{self.port}/v1/messages", data=json.dumps(body).encode(), method="POST",
            headers={"x-api-key": MASTER, "content-type": "application/json",
                     "anthropic-version": "2023-06-01"})
        try:
            with urllib.request.urlopen(req, timeout=60 * loadscale.current_scale()) as r:
                return r.status, json.loads(r.read())
        except urllib.error.HTTPError as e:
            return e.code, json.loads(e.read() or b"{}")

    def post_stream(self, body):
        """Same request with stream:true, returning (status, raw SSE text)."""
        req = urllib.request.Request(
            f"http://127.0.0.1:{self.port}/v1/messages", data=json.dumps(body).encode(), method="POST",
            headers={"x-api-key": MASTER, "content-type": "application/json",
                     "anthropic-version": "2023-06-01"})
        try:
            with urllib.request.urlopen(req, timeout=60 * loadscale.current_scale()) as r:
                return r.status, r.read().decode()
        except urllib.error.HTTPError as e:
            return e.code, (e.read() or b"").decode()

    def msg(self, model, **extra):
        return {"model": model, "max_tokens": 64, "messages": [{"role": "user", "content": "hi"}], **extra}

    # load_sensitive: spawns real litellm proxy processes
    @pytest.mark.load_sensitive
    def test_1_openai_route_uses_chat_completions(self):
        status, _ = self.post(self.msg("chat-route"))
        self.assertEqual(status, 200)
        self.assertEqual([r["path"] for r in self.up.requests], ["/chat/completions"])

    # load_sensitive: spawns real litellm proxy processes
    @pytest.mark.load_sensitive
    def test_2_failure_is_not_masked_by_a_cooldown(self):
        self.up.status, self.up.body = 404, {"error": {"message": "fixture not found"}}
        codes = [self.post(self.msg("chat-route"))[0] for _ in range(3)]
        self.assertEqual(codes, [404, 404, 404], "a cooldown 429 would hide the real error")

    # load_sensitive: spawns real litellm proxy processes
    @pytest.mark.load_sensitive
    def test_3_account_refusal_reaches_client_as_402(self):
        # 0.40.0: an account refusal is KEY-WIDE, and the fallback chain is same-provider
        # same-key, so every chain member refuses identically, the chain exhausts within this
        # one request, and the rewritten 402 still reaches the client -- a fallback can never
        # paper it over. (A healthy-fallback + account-primary combination is unreachable in
        # the product; LiteLLM's generic fallback path is exception-agnostic, so the 402
        # guarantee rests on the chain sharing the key, which write_proxy_config enforces by
        # building the chain from ONE provider.) The global plant models exactly that shape.
        self.up.status = 429
        self.up.body = {"error": {"message": "Insufficient balance or no resource package. Please recharge."}}
        status, body = self.post(self.msg("chat-route"))
        self.assertEqual(status, 402, body)
        self.assertIn("ACCOUNT", json.dumps(body))
        self.assertIn("Insufficient balance", json.dumps(body))

    # load_sensitive: spawns real litellm proxy processes
    @pytest.mark.load_sensitive
    def test_4_groq_never_carries_prompt_cache_key(self):
        status, body = self.post(self.msg("groq-route", metadata={"user_id": json.dumps({"session_id": "abc"})}))
        self.assertEqual(status, 200, body)
        self.assertTrue(self.up.requests)
        self.assertNotIn("prompt_cache_key", self.up.requests[0]["body"])

    # load_sensitive: spawns real litellm proxy processes
    @pytest.mark.load_sensitive
    def test_5_native_lane_forwards_thinking_and_effort(self):
        status, _ = self.post({"model": "native-route", "max_tokens": 64000,
                               "thinking": {"type": "adaptive"}, "output_config": {"effort": "high"},
                               "messages": [{"role": "user", "content": "a"},
                                            {"role": "system", "content": "note",
                                             "output_config": {"effort": "max"}},
                                            {"role": "user", "content": "b"}]})
        self.assertEqual(status, 200)
        req = self.up.requests[0]
        self.assertEqual(req["path"], "/v1/messages")
        self.assertEqual(req["body"].get("thinking"), {"type": "adaptive"})
        self.assertEqual(req["body"].get("output_config"), {"effort": "max"}, "per-turn effort folded")
        self.assertTrue(all("output_config" not in m for m in req["body"]["messages"]))


    # load_sensitive: spawns real litellm proxy processes
    @pytest.mark.load_sensitive
    def test_6_primary_throttle_fails_over_in_place(self):
        """0.40.0: a 429 on the session model is answered by the first HEALTHY fallback on the
        same port -- no restart, and no 429 ever reaches Claude Code. Covers the spoofed id
        AND a subagent id (the generic "*" key rescues those; a "claude-*" KEY does not match
        one -- measured 2026-10-21), streaming and non-streaming, and proves the answer came
        from the first fallback in the chain, not the throttled primary."""
        self.up.path_status["/chat/completions"] = 429
        self.up.body = {"error": {"message": "fixture: upstream throttled"}}

        # Spoofed session id, non-streaming.
        status, body = self.post(self.msg("claude-opus-5-5"))
        self.assertEqual(status, 200, body)
        self.assertEqual(body["content"][0]["text"], "PONG")
        self.assertEqual(self.up.requests[-1]["body"]["model"], "vendor/fallback-model-1",
                         "the first fallback in the chain answers")

        # Subagent id through the claude-* catch-all deployment -> the "*" fallback key.
        self.up.requests.clear()
        status, body = self.post(self.msg("claude-haiku-9"))
        self.assertEqual(status, 200, body)
        self.assertEqual(body["content"][0]["text"], "PONG")
        self.assertEqual(self.up.requests[-1]["body"]["model"], "vendor/fallback-model-1",
                         "a subagent id is rescued by the generic key")

        # Streaming, spoofed id: the SSE body carries the fallback's answer.
        status, raw = self.post_stream(self.msg("claude-opus-5-5", stream=True))
        self.assertEqual(status, 200, raw)
        self.assertIn("PONG", raw)


    # load_sensitive: spawns real litellm proxy processes
    @pytest.mark.load_sensitive
    def test_7_cooling_primary_fails_over_with_no_upstream_hit(self):
        self._cooling_primary_case("sliding_window")

    # load_sensitive: spawns real litellm proxy processes
    @pytest.mark.load_sensitive
    def test_7b_same_in_smooth_bucket_mode(self):
        """The picker can save mode=smooth_bucket (the maintainer's machine had): the bucket
        must fast-fail a cooling model too, or the whole per-model cooldown is inert there."""
        self._cooling_primary_case("smooth_bucket")

    # load_sensitive: spawns real litellm proxy processes
    @pytest.mark.load_sensitive
    def test_8_one_request_books_one_slot(self):
        """0.40.1 hotfix: a /v1/messages request to an NVIDIA model runs the deployment hook
        TWICE with one litellm_call_id -- the anthropic_messages call as it arrives and the
        translated acompletion that goes upstream (probed on LiteLLM 1.105.1: both from
        utils.py wrapper_async). Each booked a slot, so 40 RPM was really 20. Only the
        upstream call books now, streaming or not, in both limiter modes."""
        for mode in ("sliding_window", "smooth_bucket"):
            for stream in (False, True):
                with self.subTest(mode=mode, stream=stream):
                    self._cooling_primary_case(mode, cooling=False, stream=stream)

    @unittest.expectedFailure
    # load_sensitive: spawns real litellm proxy processes
    @pytest.mark.load_sensitive
    def test_8b_a_hidden_sdk_retry_that_succeeds_books_its_slot(self):
        """KNOWN GAP (0.40.1, waypoint): a 429 the OpenAI SDK retries ITSELF and then wins
        reaches no hook -- no failure event, one deployment-hook pass -- so 2 upstream
        attempts book 1 slot. max_retries: 0 is still ignored on nvidia_nim (re-probed on
        LiteLLM 1.105.1). Until 0.40.1 the double-booking hid this by accident. Bounded (at
        most SDK_HIDDEN_RETRIES per throttle event, only while NVIDIA already 429s) and
        self-correcting (the next failed 429 books its hidden attempts and pauses). When
        retries become countable this passes -- then drop the expectedFailure."""
        self._cooling_primary_case("sliding_window", cooling=False, primary_429=True)

    def _cooling_primary_case(self, mode, cooling=True, stream=False, primary_429=False):
        """0.40.0 Phase 2: a model cooling in the limiter (per-model 429 classification)
        never sees a request -- the pre-call hook raises at once, the router answers from
        the fallback, and the cooling model books NO 40 RPM slot. Own proxy instance: the
        shared one runs with the hooks' limiter disabled."""
        d = tempfile.TemporaryDirectory()
        self.addCleanup(d.cleanup)
        dd = Path(d.name)
        state = dd / "limiter-state.json"
        state.write_text(json.dumps({
            "stamps": [], "cooldown_until": 0.0, "consecutive_429s": 0,
            "last_429_time": 0.0,
            # The pre-call hook sees the deployment model WITH its provider prefix
            # (the same string _is_nvidia matches on).
            # The limiter keys cooldowns by _cool_key (since 0.67.1: "nvidia_nim/vendor/x" ->
            # "vendor/x"); a literal raw key here made test_7/7b red for five releases.
            "models": ({_cool_key("nvidia_nim/vendor/chat-model"):
                        {"until": time.time() + 300, "n": 3, "last": time.time()}}
                       if cooling else {})}))
        os.symlink(ROOT / "bin/la_proxy_hooks.py", dd / "la_proxy_hooks.py")
        cfg = dd / "proxy.yaml"
        cfg.write_text("model_list:\n"
                       f"  - model_name: claude-opus-5-5\n    litellm_params:\n"
                       f"      model: nvidia_nim/vendor/chat-model\n"
                       f"      api_key: sk-fixture\n      api_base: {self.up.base}\n"
                       f"  - model_name: la-fallback-1\n    litellm_params:\n"
                       f"      model: nvidia_nim/vendor/fallback-model-1\n"
                       f"      api_key: sk-fixture\n      api_base: {self.up.base}\n"
                       "litellm_settings:\n  drop_params: true\n"
                       "  use_chat_completions_url_for_anthropic_messages: true\n"
                       "  disable_anthropic_gemini_context_caching_transform: true\n"
                       "  callbacks: [la_proxy_hooks.proxy_hooks]\n"
                       "router_settings:\n  retry_policy:\n    RateLimitErrorRetries: 0\n"
                       "  fallbacks: [{\"claude-opus-5-5\": [\"la-fallback-1\"]}, "
                       "{\"*\": [\"la-fallback-1\"]}]\n"
                       "  disable_cooldowns: true\n"
                       f"general_settings:\n  master_key: {MASTER}\n")
        port = free_port()
        # The proxy's limiter reads the picker's SAVED settings (user-level, live machine
        # state). A saved mode=smooth_bucket made this proxy run the legacy bucket, whose
        # model_cooling is always 0 -> no fast-fail -> the cooling primary was called and
        # this test failed on the user's machine only (2026-10-22). Defaults, not the user.
        cfg_home = dd / "session-menu"
        cfg_home.mkdir()
        env = {k: v for k, v in os.environ.items() if not k.startswith("LA_NVIDIA_")}
        env.update(LA_PROXY_HOOKS_RATE_LIMIT="1",
                   FREE_AGENTS_CONFIG_DIR=str(cfg_home),
                   LA_NVIDIA_MODE=mode,
                   # CONTENTION PIN (2026-10-25, the fa-gate-test-flakes pattern): the bucket
                   # refills at rpm/60 tokens/s. At the default 40 that is ~0.67 tokens/s, so
                   # a post-consumption write-back lagging 1.5 s under a loaded gate refills
                   # the consumed token and the booked read comes back 6, not 5 (measured
                   # twice today, once blocking a release). Pin rpm=1: one token of refill
                   # then takes 60 s — no realistic lag crosses it — and the arithmetic
                   # (capacity 6, one consumed) stays exact. The assertion is unchanged.
                   LA_NVIDIA_RPM="1",
                   LA_NVIDIA_THROTTLE_STATE=str(state),
                   LA_PROXY_FALLBACK_NAMES="la-fallback-1",
                   LITELLM_LOCAL_MODEL_COST_MAP="True")
        log = open(dd / "proxy.log", "w")
        proc = subprocess.Popen([str(LITELLM_PY), str(ROOT / "bin/litellm-with-trust.py"),
                                 "--config", str(cfg), "--port", str(port)],
                                stdout=log, stderr=subprocess.STDOUT, env=env, cwd=dd)
        self.addCleanup(log.close)

        def _stop():
            proc.terminate()
            try:
                proc.wait(10)
            except subprocess.TimeoutExpired:
                proc.kill()
        self.addCleanup(_stop)
        deadline = time.time() + 120 * loadscale.current_scale()
        while time.time() < deadline:
            if proc.poll() is not None:
                self.fail("proxy died at startup:\n" + (dd / "proxy.log").read_text()[-3000:])
            try:
                urllib.request.urlopen(f"http://127.0.0.1:{port}/health/liveliness", timeout=2)
                break
            except Exception:
                time.sleep(1)
        else:
            self.fail("second proxy not ready in 120s")

        self.up.requests.clear()
        if primary_429:
            self.up.body = {"error": {"message": "Too Many Requests", "type": "rate_limit"}}
            self.addCleanup(setattr, self.up, "body", None)
            self.up.queue = [429]
        if stream:
            status, raw = self.post_raw_at(port, self.msg("claude-opus-5-5", stream=True))
            self.assertEqual(status, 200, raw)
            self.assertIn("PONG", raw)
        else:
            status, body = self.post_at(port, self.msg("claude-opus-5-5"))
            self.assertEqual(status, 200, body)
            self.assertEqual(body["content"][0]["text"], "PONG")
        st = read_json_with_retry(state)
        booked = (int(st["tokens"]) if mode == "smooth_bucket" else len(st["stamps"]))
        log_tail = "proxy log:\n" + (dd / "proxy.log").read_text()[-2000:]
        if primary_429:
            # Whichever layer retries (the SDK's own retry inside one LiteLLM call, booked
            # as a hidden attempt, or the router's failover), every REAL upstream attempt
            # owns exactly one slot -- no more (the double-booking), no fewer (a dedupe).
            sent = [r["body"]["model"] for r in self.up.requests]
            self.assertEqual(len(sent), 2, sent)
            self.assertEqual(booked, len(sent), f"sent {sent}; " + log_tail)
            return
        if not cooling:
            self.assertEqual([r["body"]["model"] for r in self.up.requests], ["vendor/chat-model"])
            # ONE slot for ONE upstream request: 1 stamp, or a full bucket (6) minus 1.
            self.assertEqual(booked, 5 if mode == "smooth_bucket" else 1, log_tail)
            return
        # THE acceptance: the cooling model saw ZERO requests — exactly one went to the
        # fallback — and the cooling model booked NO slot and did NOT have its cooldown
        # extended (the pre-call raise must not loop back through note_429, or a throttled
        # model would cool forever off its own fast-fails).
        self.assertEqual([r["body"]["model"] for r in self.up.requests],
                         ["vendor/fallback-model-1"],
                         "the cooling primary must not be called upstream")
        self.assertEqual(st["models"][_cool_key("nvidia_nim/vendor/chat-model")]["n"], 3,
                         "the fast-fail must not feed back into note_429")
        # Exactly ONE slot, the fallback's: the cooling model contributed none (0.40.0), and
        # the fallback's request books once, not twice (0.40.1). The bucket starts full
        # (capacity 6; the planted state has no tokens) and refill during the request adds
        # a fraction, never a whole token.
        self.assertEqual(booked, 5 if mode == "smooth_bucket" else 1, log_tail)

    def post_at(self, port, body):
        req = urllib.request.Request(
            f"http://127.0.0.1:{port}/v1/messages", data=json.dumps(body).encode(), method="POST",
            headers={"x-api-key": MASTER, "content-type": "application/json",
                     "anthropic-version": "2023-06-01"})
        try:
            with urllib.request.urlopen(req, timeout=60 * loadscale.current_scale()) as r:
                return r.status, json.loads(r.read())
        except urllib.error.HTTPError as e:
            return e.code, json.loads(e.read() or b"{}")

    def post_raw_at(self, port, body):
        """post_at for a streamed reply: (status, raw SSE text)."""
        req = urllib.request.Request(
            f"http://127.0.0.1:{port}/v1/messages", data=json.dumps(body).encode(), method="POST",
            headers={"x-api-key": MASTER, "content-type": "application/json",
                     "anthropic-version": "2023-06-01"})
        try:
            with urllib.request.urlopen(req, timeout=60 * loadscale.current_scale()) as r:
                return r.status, r.read().decode()
        except urllib.error.HTTPError as e:
            return e.code, (e.read() or b"").decode()


@unittest.skipUnless(LITELLM_PY.exists(), "no LiteLLM install at LA_LITELLM_PY / the pipx venv")
class TpmReceiptContract(unittest.TestCase):
    """Task 3 (0.63.4): the whole receipts chain over the REAL LiteLLM /v1/messages
    route — book at the grant, usage from the response, settle to EXACTLY the real
    usage in the sidecar — on a TPM-limited provider (groq, tpm 8000 in a TEMP limits
    file; the repo's own file is never touched). Own proxy instance: the shared
    LiteLLMContract harness runs with the hooks' limiter disabled."""

    @classmethod
    def setUpClass(cls):
        cls.up = Upstream()
        cls.tmp = tempfile.TemporaryDirectory()
        d = Path(cls.tmp.name)
        limits = json.loads((ROOT / "config" / "provider-limits.json").read_text())
        limits["providers"]["groq"]["tpm"] = 8000     # the test's own figure, pinned here
        (d / "limits.json").write_text(json.dumps(limits))
        os.symlink(ROOT / "bin/la_proxy_hooks.py", d / "la_proxy_hooks.py")
        cfg = d / "proxy.yaml"
        cfg.write_text("model_list:\n"
                       "  - model_name: tpm-route\n    litellm_params:\n"
                       "      model: groq/openai/gpt-oss-120b\n"
                       f"      api_key: sk-fixture\n      api_base: {cls.up.base}\n"
                       "litellm_settings:\n  drop_params: true\n"
                       "  use_chat_completions_url_for_anthropic_messages: true\n"
                       "  disable_anthropic_gemini_context_caching_transform: true\n"
                       "  callbacks: [la_proxy_hooks.proxy_hooks]\n"
                       f"general_settings:\n  master_key: {MASTER}\n")
        cls.limiter_dir = d / "limiter"
        cls.quota_path = cls.limiter_dir / "groq.state.quota"
        cls.port = free_port()
        env = {k: v for k, v in os.environ.items() if not k.startswith("LA_NVIDIA_")}
        env.update(FA_PROVIDER_LIMITS=str(d / "limits.json"),
                   FA_LIMITER_DIR=str(cls.limiter_dir),
                   LA_PROXY_HOOKS_RATE_LIMIT="1",
                   FREE_AGENTS_CONFIG_DIR=str(d / "session-menu"),
                   LITELLM_LOCAL_MODEL_COST_MAP="True")
        (d / "session-menu").mkdir()
        cls.log = open(d / "proxy.log", "w")
        cls.proc = subprocess.Popen([str(LITELLM_PY), str(ROOT / "bin/litellm-with-trust.py"),
                                     "--config", str(cfg), "--port", str(cls.port)],
                                    stdout=cls.log, stderr=subprocess.STDOUT, env=env, cwd=d)
        deadline = time.time() + 120 * loadscale.current_scale()
        while time.time() < deadline:
            if cls.proc.poll() is not None:
                raise RuntimeError("proxy died at startup:\n" + (d / "proxy.log").read_text()[-3000:])
            try:
                urllib.request.urlopen(f"http://127.0.0.1:{cls.port}/health/liveliness",
                                       timeout=2 * loadscale.current_scale())
                return
            except Exception:
                time.sleep(1)
        raise RuntimeError("proxy not ready in 120s")

    @classmethod
    def tearDownClass(cls):
        cls.proc.terminate()
        try:
            cls.proc.wait(10)
        except subprocess.TimeoutExpired:
            cls.proc.kill()
        cls.log.close()
        cls.up.server.shutdown()
        if os.environ.get("LA_CONTRACT_KEEP_LOG"):
            print((Path(cls.tmp.name) / "proxy.log").read_text()[-6000:])
        cls.tmp.cleanup()

    def setUp(self):
        self.up.requests.clear()
        self.up.status, self.up.body = 200, None
        self.up.path_status = {}
        self.up.chat_usage = None
        self.up.delay = 0.0
        # ONE proxy (and one sidecar) serves the whole class: assert DELTAS against
        # this snapshot, not absolute totals — unittest runs the methods in one
        # shared limiter state (measured: a sibling test's booking leaked in).
        q0 = self._quota() if self.quota_path.exists() else {"day": {"tokens": 0, "requests": 0},
                                                             "settled": {}}
        self._day0 = q0["day"]["tokens"]
        self._req0 = q0["day"]["requests"]
        self._settled0 = set(q0.get("settled", {}))
        self._t0 = time.time()

    def msg(self, model, **extra):
        return {"model": model, "max_tokens": 64, "messages": [{"role": "user", "content": "hi"}], **extra}

    def post(self, body):
        req = urllib.request.Request(
            f"http://127.0.0.1:{self.port}/v1/messages", data=json.dumps(body).encode(), method="POST",
            headers={"x-api-key": MASTER, "content-type": "application/json",
                     "anthropic-version": "2023-06-01"})
        try:
            with urllib.request.urlopen(req, timeout=60 * loadscale.current_scale()) as r:
                return r.status, json.loads(r.read())
        except urllib.error.HTTPError as e:
            return e.code, json.loads(e.read() or b"{}")

    def post_stream(self, body):
        req = urllib.request.Request(
            f"http://127.0.0.1:{self.port}/v1/messages", data=json.dumps(body).encode(), method="POST",
            headers={"x-api-key": MASTER, "content-type": "application/json",
                     "anthropic-version": "2023-06-01"})
        try:
            with urllib.request.urlopen(req, timeout=60 * loadscale.current_scale()) as r:
                return r.status, r.read().decode()
        except urllib.error.HTTPError as e:
            return e.code, (e.read() or b"").decode()

    def _quota(self):
        return read_json_with_retry(self.quota_path)

    def _quota_eventually(self, want_day_delta, want_settled, timeout=20.0):
        """The success callback fires AFTER the response reaches the client, so the
        sidecar read races the settle — poll for the DELTA against this test's
        snapshot (a plain sleep would flake exactly when the gate loads the box)."""
        deadline = time.time() + timeout * loadscale.current_scale()
        last = None
        while time.time() < deadline:
            q = self._quota()
            last = q
            new_settled = len(set(q.get("settled", {})) - self._settled0)
            if (q["day"]["tokens"] - self._day0 == want_day_delta
                    and new_settled >= want_settled):
                return q
            time.sleep(0.2)
        raise AssertionError(
            f"sidecar never settled to day-delta={want_day_delta} "
            f"with {want_settled} newly settled receipt(s) within {timeout}s "
            f"[snapshot: day0={self._day0} req0={self._req0} settled0={sorted(self._settled0)}]: {last}")

    # load_sensitive: spawns real litellm proxy processes
    @pytest.mark.load_sensitive
    def test_tpm_route_settles_exact_receipt_over_http(self):
        self.up.chat_usage = {"prompt_tokens": 1000, "completion_tokens": 250,
                              "total_tokens": 1250}
        status, body = self.post(self.msg("tpm-route", max_tokens=2000))
        self.assertEqual(status, 200, body)
        self.assertTrue(self.up.requests, "no upstream request was captured")
        status2, raw = self.post_stream(self.msg("tpm-route", max_tokens=2000, stream=True))
        self.assertEqual(status2, 200, raw)
        self.assertIn("PONG", raw)
        # Two bookings (one per grant) + two settles (one per success callback): the
        # sidecar must hold EXACTLY the real usage — booked-minus-refunded, whichever
        # way the estimate erred. Missing usage, a callback that never ran or a skipped
        # case all leave the estimates unrefunded and fail this assert by name.
        q = self._quota_eventually(2500, 2)
        self.assertEqual(q["day"]["requests"] - self._req0, 2)
        # each settled stamp holds exactly that request's real usage
        stamps = [s for s in q["tpm"]["stamps"] if s["t"] >= self._t0]
        self.assertEqual(sum(s["n"] for s in stamps), 2500)
        for r in self.up.requests:
            leaked = [k for k in r["body"] if str(k).startswith("_la_")]
            self.assertEqual(leaked, [], f"private keys forwarded upstream: {leaked}")

    # load_sensitive: spawns real litellm proxy processes
    @pytest.mark.load_sensitive
    def test_two_overlapping_requests_out_of_order_over_http(self):
        # A parks 3 s inside the delayed upstream; B is fired 0.6 s later with no delay
        # and settles FIRST. Each request settles its OWN receipt: the sidecar ends at
        # exactly the sum of the real usages, whichever order the settles ran.
        self.up.delay = 3.0
        self.up.chat_usage = {"prompt_tokens": 1000, "completion_tokens": 250,
                              "total_tokens": 1250}
        results = {}

        def a_call():
            results["a"] = self.post(self.msg("tpm-route", max_tokens=2000))

        t = threading.Thread(target=a_call)
        t.start()
        time.sleep(0.6)                    # A is parked in the delayed upstream
        self.up.delay = 0.0
        self.up.chat_usage = {"prompt_tokens": 200, "completion_tokens": 100,
                              "total_tokens": 300}
        results["b"] = self.post(self.msg("tpm-route", max_tokens=2000))
        t.join(30)
        self.assertEqual(results["b"][0], 200, results["b"])
        self.assertEqual(results["a"][0], 200, results["a"])
        q = self._quota_eventually(1250 + 300, 2)
        self.assertEqual(q["day"]["requests"] - self._req0, 2)
        stamps = [s for s in q["tpm"]["stamps"] if s["t"] >= self._t0]
        self.assertEqual(sum(s["n"] for s in stamps), 1250 + 300)

    # load_sensitive: spawns real litellm proxy processes
    @pytest.mark.load_sensitive
    def test_no_private_keys_upstream_over_http(self):
        # The 0.63.1 rule re-asserted on the receipt routes: nothing internal may ride
        # to the provider, on any provider.
        self.up.chat_usage = {"prompt_tokens": 10, "completion_tokens": 5,
                              "total_tokens": 15}
        status, body = self.post(self.msg("tpm-route"))
        self.assertEqual(status, 200, body)
        self.assertTrue(self.up.requests, "no upstream request was captured")
        for r in self.up.requests:
            leaked = [k for k in r["body"] if str(k).startswith("_la_")]
            self.assertEqual(leaked, [], f"private keys forwarded upstream: {leaked}")


if __name__ == "__main__":
    unittest.main(verbosity=2)
