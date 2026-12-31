#!/usr/bin/env python3
"""Task 1.4 tests: session binding and the auxiliary-request policy (bin/fa_broker_binding.py)."""

from __future__ import annotations

import importlib.util
import sys
from pathlib import Path

MODULE_PATH = Path(__file__).resolve().parent.parent / "bin" / "fa_broker_binding.py"
spec = importlib.util.spec_from_file_location("fa_broker_binding", MODULE_PATH)
assert spec and spec.loader
fa_broker_binding = importlib.util.module_from_spec(spec)
sys.modules[spec.name] = fa_broker_binding
spec.loader.exec_module(fa_broker_binding)

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "bin"))
from fa_broker_routes import Route  # noqa: E402

FREE = Route(name="claude-free-glm-5-3-flash", label="GLM", kind="free", upstream="nvidia/glm-5.3-flash", window=131072)
FREE2 = Route(name="claude-free-mistral-large-4", label="Le Chonk", kind="free", upstream="nvidia/mistral-large-4", window=131072)
PAID_OPUS = Route(name="claude-opus-5-5", label="Opus", kind="paid", upstream="claude-opus-5-5", window=1000000)
ROUTES = {r.name: r for r in (FREE, FREE2, PAID_OPUS)}


def binder(aux=FREE):
    # strict_free is a route_for() argument per the plan signature, not constructor state
    return fa_broker_binding.Binder(aux_free_route=aux)


def test_free_model_binds_session_and_returns_free_route():
    b = binder()
    decision = b.route_for(FREE.name, "sess-1", {"messages": []}, ROUTES, False)
    assert decision.route is FREE and decision.reason == "model"


def test_bound_session_keeps_free_route_when_model_names_paid():
    b = binder()
    b.route_for(FREE.name, "sess-1", {}, ROUTES, False)
    for paid in ("claude-opus-5-5", "claude-haiku", "claude-sonnet"):
        decision = b.route_for(paid, "sess-1", {}, ROUTES, False)
        assert decision.route is FREE, paid
        assert decision.reason == "bound"


def test_paid_model_without_binding_stays_paid():
    decision = binder().route_for("claude-opus-5-5", None, {}, ROUTES, False)
    assert decision.route is PAID_OPUS and decision.reason == "model"


def test_session_less_aux_policy():
    body = {"messages": [], "max_tokens": 2248, "stream": False}
    # non-strict: the aux request follows its model's own route
    d = binder().route_for("claude-opus-5-5", None, body, ROUTES, False)
    assert d.route is PAID_OPUS and d.reason == "aux-default"
    # strict-free: aux goes to the free aux route, never paid (Review Focus 1)
    d = binder().route_for("claude-opus-5-5", None, body, ROUTES, True)
    assert d.route is FREE and d.reason == "aux-free"


def test_non_aux_session_less_under_strict_free_refuses():
    body = {"messages": [], "max_tokens": 4096, "stream": True, "tools": []}
    decision = binder().route_for("claude-opus-5-5", None, body, ROUTES, True)
    assert decision.route is None
    assert 400 <= decision.status < 500


def test_unknown_session_rebinds_from_free_model_name():
    # broker restart: the binding table is empty, the session id is unknown, but the
    # model name still routes to the free route AND re-binds the session (Review Focus 4)
    b = binder()
    decision = b.route_for(FREE.name, "unknown-session", {}, ROUTES, False)
    assert decision.route is FREE and decision.reason == "model"
    followup = b.route_for("claude-opus-5-5", "unknown-session", {}, ROUTES, False)
    assert followup.route is FREE and followup.reason == "bound"


def test_strict_free_refuses_unbound_paid_session():
    # M-A finding 5: an attributed (session-id) paid request that is NOT bound to a
    # free route must be refused under strict-free, never sent to JoyIA
    decision = binder().route_for("claude-opus-5-5", "sess-new", {}, ROUTES, True)
    assert decision.route is None and decision.status == 403


def test_bound_session_claude_subagent_names_follow_binding():
    # M-A finding 6: any claude-* name from a bound session follows the bound route
    b = binder()
    b.route_for(FREE.name, "sess-1", {}, ROUTES, False)
    decision = b.route_for("claude-3-5-haiku-20241022", "sess-1", {}, ROUTES, False)
    assert decision.route is FREE and decision.reason == "bound"


def test_binder_concurrent_bindings_are_isolated():
    import threading

    b = binder()
    errors = []

    def work(i):
        try:
            route = FREE if i % 2 == 0 else FREE2
            for _ in range(50):
                b.route_for(route.name, f"s{i}", {}, ROUTES, False)
                decision = b.route_for("claude-opus-5-5", f"s{i}", {}, ROUTES, False)
                assert decision.route is route, (i, decision)
        except AssertionError as exc:
            errors.append(exc)

    threads = [threading.Thread(target=work, args=(i,)) for i in range(8)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert not errors, errors


def test_two_sessions_interleaved_keep_separate_bindings():
    b = binder()
    b.route_for(FREE.name, "sess-a", {}, ROUTES, False)
    b.route_for(FREE2.name, "sess-b", {}, ROUTES, False)
    assert b.route_for("claude-opus-5-5", "sess-a", {}, ROUTES, False).route is FREE
    assert b.route_for("claude-opus-5-5", "sess-b", {}, ROUTES, False).route is FREE2


def test_strict_free_without_configured_aux_route_refuses():
    decision = binder(aux=None).route_for("claude-opus-5-5", None, {"max_tokens": 2248}, ROUTES, True)
    assert decision.route is None and 400 <= decision.status < 500


def test_unknown_model_name_is_refused():
    decision = binder().route_for("no-such-model", "sess-1", {}, ROUTES, False)
    assert decision.route is None and decision.status == 404