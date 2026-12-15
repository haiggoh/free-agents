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


def test_overflow_refuses_with_exact_text_and_real_numbers():
    body = {"messages": [{"role": "user", "content": "x" * 8000}], "max_tokens": 100}
    est = _estimate_tokens(dict(body))
    status, text = fa_broker_admission.admit(FREE, body, "sess-9")
    assert status == 400
    assert est > FREE.window
    assert text == f"does not fit {FREE.name} ({est} > {FREE.window} tokens); continue with: fa-takeover capture sess-9"


def test_unknown_window_refuses_fail_closed():
    decision = fa_broker_admission.admit(NO_WINDOW, {"messages": [], "max_tokens": 10}, "sess-1")
    assert decision is not None and decision[0] == 400
    assert NO_WINDOW.name in decision[1]


def test_count_tokens_reply_is_local_and_correct():
    body = {"messages": [{"role": "user", "content": "abcd" * 100}], "max_tokens": 5}
    reply = fa_broker_admission.count_tokens_reply(body)
    assert reply == {"input_tokens": _estimate_tokens(dict(body))}
    src = inspect.getsource(fa_broker_admission.count_tokens_reply)
    for banned in ("litellm", "urllib", "requests", "socket", "http"):
        assert banned not in src, banned


def test_admission_never_trims():
    body = {"messages": [{"role": "user", "content": "y" * 20000}], "max_tokens": 10}
    fa_broker_admission.admit(FREE, body, "sess-1")
    assert len(body["messages"][0]["content"]) == 20000  # body untouched: refuse, never trim