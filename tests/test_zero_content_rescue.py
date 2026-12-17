#!/usr/bin/env python3
"""Tests for the 1.114.0 zero-content bridge adaptation in bin/la_proxy_hooks.py. Must run
under the LiteLLM interpreter:

  ~/.local/pipx/venvs/litellm/bin/python tests/test_zero_content_rescue.py

(skips cleanly when LiteLLM is not importable). Measured 2026-12-17 on 1.114.0: the
/v1/messages Anthropic bridge intermittently delivers a complete-looking EMPTY message
(message_start with usage 0, message_delta, message_stop — no text, no echoed usage) while
the SAME completion streams fine when re-driven. Three behaviours are asserted here, all by
OUTCOME on the streaming hook itself:

  1. BUFFER: the skeleton's chunks must never reach the client — a real stream's first real
     content (a thinking delta, a text delta, a tool call, or echoed usage) flushes the
     buffer; inert pings pass through immediately.
  2. RESCUE: when the stream ends empty (or dies before content), the hook re-drives the
     same bridge call (litellm.anthropic_messages) and streams the REAL answer — live, never
     re-buffered — and only raises the 529 when every re-drive is empty too.
  3. PRESERVED PATHS: a live stream is never re-driven; a rate limit before content still
     reaches the client as 429; content without a message_start is never duplicated by a
     re-drive; the depth guard blocks nested rescues.
"""
import contextlib
import os
import sys
import tempfile
import unittest
import unittest.mock
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO / "bin"))
os.environ.setdefault("LA_NVIDIA_THROTTLE_STATE", os.path.join(tempfile.mkdtemp(), "state"))
os.environ.setdefault("LA_BROKEN_MODELS_FILE", os.path.join(tempfile.mkdtemp(), "none.json"))

try:
    import litellm  # noqa: F401
    HAVE_LITELLM = True
except Exception:
    HAVE_LITELLM = False


def load_hooks():
    import importlib.util
    spec = importlib.util.spec_from_file_location("la_proxy_hooks", REPO / "bin" / "la_proxy_hooks.py")
    assert spec is not None and spec.loader is not None
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def _msg_start(usage=0, mid="msg_1"):
    return {"type": "message_start",
            "message": {"id": mid, "usage": {"input_tokens": usage, "output_tokens": 0}}}


def _mdelta():
    return {"type": "message_delta", "delta": {}, "usage": {"input_tokens": 0, "output_tokens": 0}}


def _ping():
    return {"type": "ping"}


def _stop():
    return {"type": "message_stop"}


def _stream(events, exc=None):
    async def gen():
        for ev in events:
            yield ev
        if exc is not None:
            raise exc
    return gen()


def _text_block(text, index=0):
    return [
        {"type": "content_block_start", "index": index, "content_block": {"type": "text", "text": ""}},
        {"type": "content_block_delta", "index": index, "delta": {"type": "text_delta", "text": text}},
        {"type": "content_block_stop", "index": index},
    ]


def _tool_block(index=0):
    return [
        {"type": "content_block_start", "index": index,
         "content_block": {"type": "tool_use", "id": "tool_1", "name": "Read", "input": {}}},
        {"type": "content_block_delta", "index": index,
         "delta": {"type": "input_json_delta", "partial_json": '{"file":'}},
        {"type": "content_block_stop", "index": index},
    ]


EMPTY_SKELETON = [_msg_start(), _mdelta(), _stop()]
REAL_STREAM = [_msg_start(usage=11, mid="msg_2"),
               {"type": "content_block_start", "index": 0,
                "content_block": {"type": "thinking", "thinking": ""}},
               {"type": "content_block_delta", "index": 0,
                "delta": {"type": "thinking_delta", "thinking": "ok"}},
               {"type": "content_block_stop", "index": 0}] + _text_block("rescued") + [_stop()]
REQUEST = {"model": "claude-opus-5-5", "stream": True, "max_tokens": 64,
           "messages": [{"role": "user", "content": "reply with one word"}]}


@unittest.skipUnless(HAVE_LITELLM, "litellm not importable")
class ZeroContentRescueTests(unittest.IsolatedAsyncioTestCase):
    async def _drain(self, response, *, depth=0, calls=None, rescue=None, rate_remaining=None,
                     live=None):
        hooks = load_hooks()

        async def fake_anthropic_messages(**kwargs):
            if rescue is None:
                raise AssertionError("a live stream must never be re-driven")
            if calls is not None:
                calls["n"] += 1
            assert kwargs.get("stream") is True
            return rescue(**kwargs)

        got = live if live is not None else []
        token = hooks._RESCUE_DEPTH.set(depth) if depth else None
        patches = [unittest.mock.patch.object(litellm, "anthropic_messages",
                                              fake_anthropic_messages)]
        if rate_remaining is not None:
            patches.append(unittest.mock.patch.object(hooks, "_remaining_call_rate_limit",
                                                      return_value=rate_remaining))
        try:
            with patches[0] if len(patches) == 1 else contextlib.ExitStack() as stack:
                if len(patches) > 1:
                    for p in patches:
                        stack.enter_context(p)
                async for chunk in hooks.proxy_hooks.async_post_call_streaming_iterator_hook(
                        {}, response, dict(REQUEST)):
                    got.append(chunk)
        finally:
            if token is not None:
                hooks._RESCUE_DEPTH.reset(token)
        return got

    # --- 1. buffer -------------------------------------------------------------------------

    async def test_empty_message_is_buffered_and_rescued(self):
        calls = {"n": 0}
        got = await self._drain(_stream(EMPTY_SKELETON), calls=calls, rescue=lambda **kw: _stream(REAL_STREAM))
        self.assertEqual(calls["n"], 1, "one rescue re-drive")
        self.assertEqual(got, list(REAL_STREAM),
                         "the skeleton never reaches the client; the rescued stream is streamed verbatim")

    async def test_ping_reaches_the_client_during_the_first_token_wait(self):
        # a keep-alive must be forwarded DURING the door charge, not held with the skeleton —
        # order alone cannot tell those apart (both preserve order); timing can
        import asyncio
        gate = asyncio.Event()
        calls = {"n": 0}

        async def slow():
            yield _ping()
            yield _msg_start()          # usage 0 — not alive, held
            await gate.wait()           # the first-token door charge
            yield {"type": "content_block_start", "index": 0,
                   "content_block": {"type": "thinking", "thinking": ""}}
            yield {"type": "content_block_delta", "index": 0,
                   "delta": {"type": "thinking_delta", "thinking": "."}}
            yield _stop()

        live = []
        task = asyncio.ensure_future(self._drain(slow(), calls=calls, live=live))
        await asyncio.sleep(0.05)
        self.assertEqual(live, [_ping()],
                         "the keep-alive is at the client during the door charge; the skeleton is held")
        gate.set()
        await task
        self.assertEqual(calls["n"], 0, "a live stream is never re-driven")

    async def test_tool_use_stream_is_a_valid_completion(self):
        # a tool call is real content: not the synthesized empty, never buffered away
        stream = [_msg_start()] + _tool_block() + [_mdelta(), _stop()]
        calls = {"n": 0}
        got = await self._drain(_stream(stream), calls=calls)
        self.assertEqual(calls["n"], 0, "a tool-use stream needs no rescue")
        self.assertEqual(got, list(stream), "the tool call is streamed verbatim")

    async def test_real_stream_flushes_at_first_content_without_rescue(self):
        calls = {"n": 0}
        got = await self._drain(_stream(REAL_STREAM), calls=calls)
        self.assertEqual(calls["n"], 0, "a live stream is never re-driven")
        self.assertEqual(got, list(REAL_STREAM), "a live stream passes through verbatim")

    # --- 2. rescue -------------------------------------------------------------------------

    async def test_every_rescue_empty_still_raises_the_529(self):
        with self.assertRaises(litellm.APIConnectionError) as cm:
            await self._drain(_stream(EMPTY_SKELETON), calls={"n": 0},
                              rescue=lambda **kw: _stream(EMPTY_SKELETON))
        self.assertEqual(getattr(cm.exception, "status_code", None), 529)
        self.assertEqual(cm.exception.type, "overloaded_error")
        self.assertTrue(getattr(cm.exception, "la_self_raised", False))

    async def test_rescue_makes_two_attempts_before_the_529(self):
        calls = {"n": 0}
        with self.assertRaises(litellm.APIConnectionError):
            await self._drain(_stream(EMPTY_SKELETON), calls=calls,
                              rescue=lambda **kw: _stream(EMPTY_SKELETON))
        self.assertEqual(calls["n"], 2, "two re-drive attempts, then the 529")

    async def test_rescue_stream_dying_after_content_is_not_re_driven(self):
        # the nested hook ends a mid-content death validly (its tail path): the delivered
        # partial IS the answer — a second attempt would duplicate the message
        def dying(**kw):
            return _stream(REAL_STREAM[:4], exc=RuntimeError("cut"))

        calls = {"n": 0}
        got = await self._drain(_stream(EMPTY_SKELETON), calls=calls, rescue=dying)
        self.assertEqual(calls["n"], 1, "no second attempt after delivered content")
        self.assertTrue(got, "the delivered partial reaches the client")

    # --- 3. preserved paths ----------------------------------------------------------------

    async def test_rate_limit_before_content_still_reaches_the_client_as_429(self):
        # a skeleton chunk may already be BUFFERED when the chain dies on a rate limit — the
        # client-visible answer is the 429 + Retry-After, not the re-drive
        exc = litellm.RateLimitError("upstream 429", llm_provider="nvidia_nim", model="x")
        with self.assertRaises(litellm.RateLimitError) as cm:
            await self._drain(_stream(EMPTY_SKELETON[:1], exc=exc), calls={"n": 0},
                              rate_remaining=30)
        self.assertEqual(cm.exception.headers, {"retry-after": "30"})
        self.assertTrue(getattr(cm.exception, "la_self_raised", False))

    async def test_content_without_message_start_is_never_duplicated(self):
        # malformed but alive: the old behaviour (surface the error) must hold — appending a
        # re-drive after delivered content would DUPLICATE the message
        malformed = list(_text_block("orphan"))
        calls = {"n": 0}
        with self.assertRaises(Exception) as cm:
            await self._drain(_stream(malformed, exc=RuntimeError("cut")), calls=calls)
        self.assertEqual(calls["n"], 0, "no re-drive is appended after delivered content")
        self.assertIn("cut", str(cm.exception))

    async def test_depth_guard_blocks_nested_rescue(self):
        calls = {"n": 0}
        with self.assertRaises(litellm.APIConnectionError):
            await self._drain(_stream(EMPTY_SKELETON), depth=1, calls=calls)
        self.assertEqual(calls["n"], 0, "a hook already inside a rescue never re-rescues")


if __name__ == "__main__":
    unittest.main()