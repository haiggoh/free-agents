#!/usr/bin/env python3
"""Tests for the 1.114.0 zero-content bridge adaptation in bin/la_proxy_hooks.py. Must run
under the LiteLLM interpreter:

  ~/.local/pipx/venvs/litellm/bin/python tests/test_zero_content_rescue.py

(skips cleanly when LiteLLM is not importable). Measured 2026-12-17 on 1.114.0: the
/v1/messages Anthropic bridge intermittently delivers a complete-looking EMPTY message
(message_start with usage 0, message_delta, message_stop — no text, no echoed usage) while
the SAME completion streams fine when re-driven. Asserted here, all by OUTCOME on the
streaming hook itself:

  1. HOLD: no event of a stream reaches the client before its first real content (a thinking
     or text delta, a tool call, or echoed usage), which flushes the held events in order; a
     chunk made only of whole keep-alive frames (LiteLLM's own ping rule) passes at once.
  2. FLOOR: a stream that never comes alive is the retriable 529 with NOTHING delivered — the
     client's own retry is the re-drive. The hook never calls the bare SDK
     (litellm.anthropic_messages): from inside the proxy that call is not the router, so for a
     spoofed claude-* name it reaches Anthropic with ambient credentials (0.92.1 review).
  3. PRESERVED PATHS: a rate limit before content still reaches the client as 429 + Retry-After;
     content without a message_start surfaces its error.
"""
import contextlib
import json
import os
import sys
import tempfile
import unittest
import unittest.mock
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO / "bin"))
# Hermetic for THIS module only, via setUpModule + patch.dict (auto-restored): a module-level
# os.environ write leaks into every later test of the same pytest process — measured
# 2026-11-23 in test_la_proxy_hooks (8 picker/fallback tests) and 2026-12-22 HERE: the bare
# write below hid the broken-models list from 13 catalog tests sharing an xdist worker
# (LA_BROKEN_MODELS_FILE pointed at a never-created temp file; the CLI fails open, empty).
_ENV_PATCH = unittest.mock.patch.dict(
    os.environ, {"LA_NVIDIA_THROTTLE_STATE": os.path.join(tempfile.mkdtemp(), "state"),
                 "LA_BROKEN_MODELS_FILE": os.path.join(tempfile.mkdtemp(), "none.json")})


def setUpModule():
    _ENV_PATCH.start()


def tearDownModule():
    _ENV_PATCH.stop()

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


def _sse(ev):
    """The wire framing the hook sees from the bridge: one SSE frame per bytes chunk."""
    return f"event: {ev['type']}\ndata: {json.dumps(ev)}\n\n".encode()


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
               {"type": "content_block_stop", "index": 0}] + _text_block("real") + [_stop()]
THINKING_START = {"type": "content_block_start", "index": 0,
                  "content_block": {"type": "thinking", "thinking": ""}}
REQUEST = {"model": "claude-opus-5-5", "stream": True, "max_tokens": 64,
           "messages": [{"role": "user", "content": "reply with one word"}]}


@unittest.skipUnless(HAVE_LITELLM, "litellm not importable")
class ZeroContentTests(unittest.IsolatedAsyncioTestCase):
    async def _drain(self, response, *, rate_remaining=None, live=None):
        """Drain the hook into `live` (kept even when the hook raises). The bare SDK is patched
        to FAIL the test if the hook ever calls it."""
        hooks = load_hooks()

        async def bare_sdk(**kwargs):
            raise AssertionError("the hook called the bare SDK (litellm.anthropic_messages)")

        got = live if live is not None else []
        with contextlib.ExitStack() as stack:
            stack.enter_context(unittest.mock.patch.object(litellm, "anthropic_messages", bare_sdk))
            if rate_remaining is not None:
                stack.enter_context(unittest.mock.patch.object(
                    hooks, "_remaining_call_rate_limit", return_value=rate_remaining))
            async for chunk in hooks.proxy_hooks.async_post_call_streaming_iterator_hook(
                    {}, response, dict(REQUEST)):
                got.append(chunk)
        return got

    # --- 1. hold ---------------------------------------------------------------------------

    async def test_ping_reaches_the_client_during_the_first_token_wait(self):
        # a keep-alive must be forwarded DURING the door charge, not held with the skeleton —
        # order alone cannot tell those apart (both preserve order); timing can
        import asyncio
        gate = asyncio.Event()
        late = [THINKING_START,
                {"type": "content_block_delta", "index": 0,
                 "delta": {"type": "thinking_delta", "thinking": "."}},
                _stop()]

        async def slow():
            yield _ping()
            yield _msg_start()          # usage 0 — not alive, held
            await gate.wait()           # the first-token door charge
            for ev in late:
                yield ev

        live = []
        task = asyncio.ensure_future(self._drain(slow(), live=live))
        await asyncio.sleep(0.05)
        self.assertEqual(live, [_ping()],
                         "the keep-alive is at the client during the door charge; the skeleton is held")
        gate.set()
        await task
        self.assertEqual(live, [_ping(), _msg_start()] + late,
                         "the held message_start is flushed in order ahead of the first content")

    async def test_bytes_ping_frames_are_forwarded_during_the_first_token_wait(self):
        # the wire is bytes: a whole `event: ping` frame — with its data line, or bare, as
        # LiteLLM's own is_anthropic_ping_chunk accepts — keeps wire activity while the
        # skeleton is held (a bare frame parses to no dict, so a parsed-type check holds it)
        import asyncio
        for frame in (b'event: ping\ndata: {"type": "ping"}\n\n', b"event: ping\n\n"):
            with self.subTest(frame=frame):
                gate = asyncio.Event()

                async def slow():
                    yield frame
                    yield _sse(_msg_start())    # usage 0 — not alive, held
                    await gate.wait()
                    yield _sse(THINKING_START)

                live = []
                task = asyncio.ensure_future(self._drain(slow(), live=live))
                await asyncio.sleep(0.05)
                self.assertEqual(live, [frame], "the ping frame is at the client during the wait")
                gate.set()
                await task
                self.assertEqual(live, [frame, _sse(_msg_start()), _sse(THINKING_START)],
                                 "the held message_start follows the ping, in order")

    async def test_a_text_delta_reading_ping_keeps_its_place(self):
        # a delta whose TEXT is "ping" carries the bytes "ping" in quotes — a substring test
        # forwarded it ahead of the held message_start, an event-order violation the client SDK
        # rejects ("content_block_delta before message_start")
        wire = [_sse(ev) for ev in [_msg_start()] + _text_block("ping") + [_mdelta(), _stop()]]
        got = await self._drain(_stream(wire))
        self.assertEqual(got, wire, "every event reaches the client, in its original order")

    async def test_a_ping_coalesced_with_another_event_is_held(self):
        # one transport chunk carrying message_start AND a ping is not a pure ping: forwarding
        # it would deliver the skeleton's message_start before the stream proved alive
        live = []
        with self.assertRaises(litellm.APIConnectionError):
            await self._drain(_stream([_sse(_msg_start()) + _sse(_ping()), _sse(_mdelta()),
                                       _sse(_stop())]), live=live)
        self.assertEqual(live, [], "the coalesced chunk is held with the empty skeleton")

    async def test_tool_use_stream_is_a_valid_completion(self):
        # a tool call is real content: not the synthesized empty, never held away
        stream = [_msg_start()] + _tool_block() + [_mdelta(), _stop()]
        got = await self._drain(_stream(stream))
        self.assertEqual(got, list(stream), "the tool call is streamed verbatim")

    async def test_real_stream_passes_through_verbatim(self):
        got = await self._drain(_stream(REAL_STREAM))
        self.assertEqual(got, list(REAL_STREAM), "a live stream passes through verbatim")

    # --- 2. floor --------------------------------------------------------------------------

    async def test_empty_message_is_held_and_raises_the_529(self):
        live = []
        with self.assertRaises(litellm.APIConnectionError) as cm:
            await self._drain(_stream(EMPTY_SKELETON), live=live)
        self.assertEqual(live, [], "no event of the empty skeleton reaches the client")
        self.assertEqual(getattr(cm.exception, "status_code", None), 529)
        self.assertEqual(cm.exception.type, "overloaded_error")
        self.assertTrue(getattr(cm.exception, "la_self_raised", False))

    async def test_death_before_content_delivers_nothing(self):
        live = []
        with self.assertRaises(RuntimeError) as cm:
            await self._drain(_stream(EMPTY_SKELETON[:1], exc=RuntimeError("cut")), live=live)
        self.assertEqual(live, [], "the held message_start never reaches the client")
        self.assertIn("cut", str(cm.exception))

    # --- 3. preserved paths ----------------------------------------------------------------

    async def test_rate_limit_before_content_still_reaches_the_client_as_429(self):
        # a skeleton chunk may already be HELD when the chain dies on a rate limit — the
        # client-visible answer is the 429 + Retry-After
        exc = litellm.RateLimitError("upstream 429", llm_provider="nvidia_nim", model="x")
        live = []
        with self.assertRaises(litellm.RateLimitError) as cm:
            await self._drain(_stream(EMPTY_SKELETON[:1], exc=exc), rate_remaining=30, live=live)
        self.assertEqual(live, [], "nothing was delivered ahead of the 429")
        self.assertEqual(cm.exception.headers, {"retry-after": "30"})
        self.assertTrue(getattr(cm.exception, "la_self_raised", False))

    async def test_content_without_message_start_surfaces_its_error(self):
        # malformed but alive: the old behaviour (surface the error) must hold
        malformed = list(_text_block("orphan"))
        with self.assertRaises(RuntimeError) as cm:
            await self._drain(_stream(malformed, exc=RuntimeError("cut")))
        self.assertIn("cut", str(cm.exception))


if __name__ == "__main__":
    unittest.main()
