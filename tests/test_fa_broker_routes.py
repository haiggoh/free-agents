#!/usr/bin/env python3
"""Task 1.1 tests: the Increment 2 broker route table (bin/fa_broker_routes.py)."""

from __future__ import annotations

import importlib.util
import re
import sys
from pathlib import Path

MODULE_PATH = Path(__file__).resolve().parent.parent / "bin" / "fa_broker_routes.py"
spec = importlib.util.spec_from_file_location("fa_broker_routes", MODULE_PATH)
assert spec and spec.loader
fa_broker_routes = importlib.util.module_from_spec(spec)
sys.modules[spec.name] = fa_broker_routes
spec.loader.exec_module(fa_broker_routes)

# U7-measured Desktop rule: only claude-* / anthropic/claude-* shaped names are valid.
DESKTOP_NAME = re.compile(r"^claude-[a-z0-9-]+$")

CATALOG = {
    "order": [
        {
            "id": "Gemini 3.8 Flash!",
            "kind": "remote",
            "provider": "gemini",
            "model": "gemini-3.8-flash",
            "display": "Gemini 3.8 Flash",
            "family": "google",
            "context_window": 1048576,
        },
        {
            "id": "nvidia-nemotron-3-ultra",
            "kind": "remote",
            "provider": "nvidia",
            "model": "nvidia/nemotron-3-ultra-550b-a55b",
        },
        {"id": "qwen38", "kind": "local", "model": "local/qwen38"},
        {
            "id": "mistral-large-4",
            "kind": "remote",
            "provider": "nvidia",
            "model": "nvidia/mistral-large-4-1t-a52b",
            "display": "Le Chonk",
        },
    ],
    "exclusions": [{"id": "nvidia-nemotron-3-ultra", "reason": "user decision"}],
}


def test_route_name_matches_desktop_rule():
    for alias in ["Gemini 3.8 Flash!", "📡 Probe Emoji", "probe-bracket[1m]", "gpt-astra", "with  spaces"]:
        name = fa_broker_routes.route_name(alias)
        assert DESKTOP_NAME.match(name), f"{alias!r} -> {name!r} is not a valid Desktop route name"


def test_collision_raises():
    catalog = {
        "order": [
            {"id": "GLM 5.3", "kind": "remote", "provider": "nvidia", "model": "nvidia/glm-5.3"},
            {"id": "glm-5-3", "kind": "remote", "provider": "nvidia", "model": "nvidia/glm-5-3-x"},
        ]
    }
    try:
        fa_broker_routes.load_routes(catalog)
    except ValueError as exc:
        assert "GLM 5.3" in str(exc) and "glm-5-3" in str(exc), str(exc)
    else:
        raise AssertionError("expected ValueError naming both colliding aliases")


def test_default_names_are_paid():
    routes = {r.name: r for r in fa_broker_routes.load_routes({"order": []})}
    for name in ("claude-sonnet", "claude-haiku", "claude-opus-5-5"):
        assert name in routes, name
        assert routes[name].kind == "paid"


def test_unknown_window_is_none_not_zero():
    by_name = {r.name: r for r in fa_broker_routes.load_routes(CATALOG)}
    assert by_name["claude-free-mistral-large-4"].window is None
    assert by_name["claude-free-gemini-3-8-flash"].window == 1048576
    assert by_name["claude-free-gemini-3-8-flash"].upstream == "gemini/gemini-3.8-flash"
    # M-A finding 1: a model already carrying the provider prefix must not be double-prefixed
    assert by_name["claude-free-mistral-large-4"].upstream == "nvidia/mistral-large-4-1t-a52b"
    assert by_name["claude-free-gemini-3-8-flash"].label == "Gemini 3.8 Flash"
    # excluded ids and non-remote entries are not free routes
    assert "claude-free-nvidia-nemotron-3-ultra" not in by_name
    assert not any(r.kind == "free" and "qwen" in r.name for r in by_name.values())