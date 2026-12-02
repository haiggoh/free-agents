#!/usr/bin/env python3
"""tests/live_proxy/test_midstream_clean_end_live.py — R3 Task 2 live proof over REAL LiteLLM.

An upstream stream that dies AFTER >=1 chunk must end the Anthropic stream VALIDLY (complete
message, stop_reason end_turn, last text block starts "[free-agents] The provider closed"), never
a 500. Modes: toolcut (reasoning then hard close -> SPLIT), dier (same, -> SPLIT), toolburst with
silence > stream_timeout (LiteLLM's own timeout fires mid-silence -> SPLIT), die (text then close
-> GENERIC).
"""
import json

NVIDIA_MODEL = "claude-opus-5-5"

# ---- M1-dispatch gaps: drive the HOOK's except-branch wiring directly (needs litellm) -------

import asyncio
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "bin"))
import la_proxy_hooks as hooks_mod  # noqa: E402
import pytest  # noqa: E402


class _FakeStream:
    def __init__(self, chunks, exc):
        self._chunks, self._exc = chunks, exc

    def __aiter__(self):
        return self

    async def __anext__(self):
        if self._chunks:
            return self._chunks.pop(0)
        raise self._exc


def _run_hook(chunks, exc):
    hook = hooks_mod.LAProxyHooks()

    async def collect():
        out = []
        async for c in hook.async_post_call_streaming_iterator_hook(
                {}, _FakeStream(list(chunks), exc), {}):
            out.append(c)
        return out

    return asyncio.run(collect())


def test_hook_wiring_emits_tail_after_midstream_death(monkeypatch, tmp_path):
    # 0.67.3: the streamed hint is the short YELLOW user warning; the agent guidance goes to
    # the proxy-<port>.midstream.json sidecar the Stop hook reads.
    monkeypatch.setenv("LA_PROXY_PORT", "4199")
    monkeypatch.setenv("RUNDIR", str(tmp_path))
    chunks = [
        b'event: message_start\ndata: {"type": "message_start", "message": {"usage": {"input_tokens": 5}}}\n\n',
        b'event: content_block_start\ndata: {"type": "content_block_start", "index": 0, "content_block": {"type": "thinking"}}\n\n',
    ]
    out = _run_hook(chunks, RuntimeError("cut"))
    assert out[:2] == chunks, "original chunks must pass through untouched"
    tail = [json.loads(c.decode().split("data: ", 1)[1]) for c in out[2:]]
    assert tail[-1]["type"] == "message_stop"
    assert tail[-2]["delta"]["stop_reason"] == "end_turn"
    assert tail[-2]["usage"]["output_tokens"] == 0
    text = [e for e in tail if e["type"] == "content_block_delta"][0]["delta"]["text"]
    assert text.startswith("\x1b[33m[free-agents] The provider closed"), text
    assert text.endswith("\x1b[0m"), text
    assert "6,000 characters" not in text, "agent guidance must not be streamed"
    note = json.loads((tmp_path / "proxy-4199.midstream.json").read_text())
    assert "Write large files in parts" in note["agent"]


def test_hook_reraises_when_no_message_start():
    chunks = [b'event: ping\ndata: {"type": "ping"}\n\n']
    with pytest.raises(RuntimeError):
        _run_hook(chunks, RuntimeError("cut"))


def test_hook_no_tail_after_message_stop():
    # R3 review (important): a read error AFTER a complete message must not append a
    # second content block + message_stop (invalid stream) — the hook just returns.
    chunks = [
        b'event: message_start\ndata: {"type": "message_start", "message": {"usage": {"input_tokens": 5}}}\n\n',
        b'event: content_block_start\ndata: {"type": "content_block_start", "index": 0, "content_block": {"type": "text"}}\n\n',
        b'event: content_block_delta\ndata: {"type": "content_block_delta", "index": 0, "delta": {"type": "text_delta", "text": "hi"}}\n\n',
        b'event: message_delta\ndata: {"type": "message_delta", "delta": {"stop_reason": "end_turn"}, "usage": {"output_tokens": 3}}\n\n',
        b'event: message_stop\ndata: {"type": "message_stop"}\n\n',
    ]
    out = _run_hook(chunks, RuntimeError("truncated body after finish"))
    assert out == chunks, f"no tail may follow a message_stop: {out}"


def _texts(events):
    return "".join(e.get("delta", {}).get("text") or ""
                   for e in events if e.get("type") == "content_block_delta")


def _assert_clean_end(status, events, expect_split, proxy=None):
    assert status == 200, (status, events)
    types = [e.get("type") for e in events]
    assert types[-1] == "message_stop", types
    md = [e for e in events if e.get("type") == "message_delta"]
    assert md and (md[-1].get("delta") or {}).get("stop_reason") == "end_turn", events
    text = _texts(events)
    # the hint is the FINAL text block (partial text may precede it — that is the point of GENERIC)
    assert "[free-agents] The provider closed" in text, text
    if expect_split:
        # 0.67.3: short yellow hint in-stream; the recovery guidance is in the sidecar note
        assert "\x1b[33m" in text and text.endswith("\x1b[0m"), text
        assert "6,000 characters" not in text, text
    else:
        assert "resuming automatically" in text, text   # 0.68.1: the Stop hook resumes the session
    if proxy is not None:
        assert "mid-stream death after" in proxy.log_text(), proxy.log_text()[-800:]


def test_toolcut_clean_end_split(fake_upstream, live_proxy, anthropic_stream, two_tier_config):
    up = fake_upstream("toolcut")
    proxy = live_proxy(two_tier_config(up.port, None, hooks=True))
    try:
        up.set_mode("toolcut 2")
        status, events, _ = anthropic_stream(proxy.port, NVIDIA_MODEL, timeout=30)
        _assert_clean_end(status, events, expect_split=True, proxy=proxy)
        assert len(up.hits()) == 1, f"no retry after a clean end: {up.hits()}"
    finally:
        proxy.stop()


def test_dier_clean_end_split(fake_upstream, live_proxy, anthropic_stream, two_tier_config):
    up = fake_upstream("dier")
    proxy = live_proxy(two_tier_config(up.port, None, hooks=True))
    try:
        status, events, _ = anthropic_stream(proxy.port, NVIDIA_MODEL, timeout=30)
        _assert_clean_end(status, events, expect_split=True)
    finally:
        proxy.stop()


def test_toolburst_stream_timeout_clean_end_split(fake_upstream, live_proxy, anthropic_stream,
                                                    two_tier_config):
    up = fake_upstream("toolburst")
    proxy = live_proxy(two_tier_config(up.port, None, hooks=True, stream_timeout=3))
    try:
        up.set_mode("toolburst 5")   # silence 5 s > stream_timeout 3 s -> LiteLLM cuts mid-silence
        status, events, _ = anthropic_stream(proxy.port, NVIDIA_MODEL, timeout=30)
        _assert_clean_end(status, events, expect_split=True)
    finally:
        proxy.stop()


def test_die_after_text_clean_end_generic(fake_upstream, live_proxy, anthropic_stream,
                                          two_tier_config):
    up = fake_upstream("die")
    proxy = live_proxy(two_tier_config(up.port, None, hooks=True))
    try:
        status, events, _ = anthropic_stream(proxy.port, NVIDIA_MODEL, timeout=30)
        _assert_clean_end(status, events, expect_split=False)
    finally:
        proxy.stop()
