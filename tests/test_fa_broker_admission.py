#!/usr/bin/env python3
"""Task 1.5 tests: context-fit admission and local count_tokens (bin/fa_broker_admission.py)."""

from __future__ import annotations

import importlib.util
import inspect
import sys
from pathlib import Path

BIN = Path(__file__).resolve().parent.parent / "bin"
sys.path.insert(0, str(BIN))

spec = importlib.util.spec_from_file_location("fa_broker_admission", BIN / "fa_broker_admission.py")
assert spec and spec.loader
fa_broker_admission = importlib.util.module_from_spec(spec)
sys.modules[spec.name] = fa_broker_admission
spec.loader.exec_module(fa_broker_admission)

from fa_broker_routes import Route  # noqa: E402
from la_proxy_hooks import _estimate_tokens  # noqa: E402

FREE = Route(name="claude-free-glm-5-3-flash", label="GLM", kind="free", upstream="nvidia/glm-5.3-flash", window=1000)
NO_WINDOW = Route(name="claude-free-unknown", label="?", kind="free", upstream="x/y", window=None)


def test_estimate_within_window_is_admitted():
    body = {"messages": [{"role": "user", "content": "hi"}], "max_tokens": 100}
    assert fa_broker_admission.admit(FREE, body, "sess-1") is None


def test_completion_cap_is_not_input_tokens():
    # Desktop sends max_tokens=128000 on every main request (U7). The window check is about
    # INPUT: a tiny prompt with a huge output cap must be admitted on a 131072-token route.
    big = Route(name="claude-free-big", label="Big", kind="free", upstream="x/y", window=131072)
    body = {"messages": [{"role": "user", "content": "hi"}], "max_tokens": 128000, "stream": True}
    assert fa_broker_admission.admit(big, body, "sess-1") is None
    # system prompt and tools count as input
    huge_system = {"messages": [{"role": "user", "content": "hi"}], "system": "s" * 600000, "max_tokens": 10}
    assert fa_broker_admission.admit(big, huge_system, "sess-1")[0] == 400
    # count_tokens reports input only, and includes system + tools too
    assert fa_broker_admission.count_tokens_reply(body)["input_tokens"] < 50
    assert fa_broker_admission.count_tokens_reply(huge_system)["input_tokens"] > 100000


def test_overflow_refuses_with_exact_text_and_real_numbers():
    body = {"messages": [{"role": "user", "content": "x" * 8000}], "max_tokens": 100}
    est = fa_broker_admission.input_tokens(body)
    status, text = fa_broker_admission.admit(FREE, body, "sess-9")
    assert status == 400
    assert est > FREE.window
    assert text == f"does not fit {FREE.name} ({est} > {FREE.window} tokens); continue with: fa-takeover capture sess-9"


def test_unknown_window_refuses_fail_closed():
    decision = fa_broker_admission.admit(NO_WINDOW, {"messages": [], "max_tokens": 10}, "sess-1")
    assert decision is not None and decision[0] == 400
    assert NO_WINDOW.name in decision[1]


def test_paid_route_without_a_window_is_not_gated_but_a_known_window_is():
    # Review Focus 5 (fail closed) is about FREE routes. The Default entry's paid names have no
    # catalog window; refusing them would break every JoyIA request (found by the real-LiteLLM e2e).
    body = {"messages": [{"role": "user", "content": "hi"}], "max_tokens": 10}
    unknown = Route(name="claude-sonnet", label="s", kind="paid", upstream="claude-sonnet", window=None)
    assert fa_broker_admission.admit(unknown, body, "sess-1") is None
    small = Route(name="claude-haiku", label="h", kind="paid", upstream="claude-haiku", window=100)
    huge = {"messages": [{"role": "user", "content": "x" * 5000}], "max_tokens": 10}
    assert fa_broker_admission.admit(small, huge, "sess-1")[0] == 400


def test_count_tokens_reply_is_local_and_correct():
    body = {"messages": [{"role": "user", "content": "abcd" * 100}], "max_tokens": 5}
    reply = fa_broker_admission.count_tokens_reply(body)
    assert reply == {"input_tokens": fa_broker_admission.input_tokens(body)}
    # same estimator family as the proxy hooks (chars//4 of the prompt), WITHOUT the completion
    # cap: body has max_tokens=5, so leaking the cap in would move the number by 5 > tolerance 2
    assert abs(reply["input_tokens"] - _estimate_tokens({"messages": body["messages"]})) <= 2
    src = inspect.getsource(fa_broker_admission.count_tokens_reply)
    for banned in ("litellm", "urllib", "requests", "socket", "http"):
        assert banned not in src, banned


def test_admission_never_trims():
    body = {"messages": [{"role": "user", "content": "y" * 20000}], "max_tokens": 10}
    fa_broker_admission.admit(FREE, body, "sess-1")
    assert len(body["messages"][0]["content"]) == 20000  # body untouched: refuse, never trim