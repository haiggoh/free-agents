#!/usr/bin/env python3
"""Task 1.1 tests: the Increment 2 broker route table (bin/fa_broker_routes.py)."""

from __future__ import annotations

import importlib.util
import re
import sys
from pathlib import Path

MODULE_PATH = Path(__file__).resolve().parent.parent / "bin" / "fa_broker_routes.py"
spec = importlib.util.spec_from_file_location("fa_broker_routes_unit", MODULE_PATH)
assert spec and spec.loader
fa_broker_routes = importlib.util.module_from_spec(spec)
sys.modules[spec.name] = fa_broker_routes
spec.loader.exec_module(fa_broker_routes)

# U7-measured Desktop rule: only claude-* / anthropic/claude-* shaped names are valid.
DESKTOP_NAME = re.compile(r"^claude-[a-z0-9-]+$")

# Desktop's gateway model-name check (functions l2/r2 in Claude.app app.asar, read 2026-12-26):
# a name must mention claude/anthropic/a family AND must not mention a non-Anthropic vendor.
# Its vendor blocklist is what rejected claude-free-gemini-3-8-flash & co in the 12-26 S3 run.
_DESKTOP_FAMILIES = ["sonnet", "opus", "haiku", "fable", "mythos"]
_DESKTOP_EXACT = re.compile(rf"^({'|'.join(_DESKTOP_FAMILIES)})(-[\d.]+)?$")
_DESKTOP_VENDORS = re.compile(
    r"ark-code|astron|command-r|deepseek|doubao|gemini|gemma|glm|gpt|grok|hermes|hy3|kimi|lfm|\bling\b"
    r"|llama|longcat|mimo|minimax|mistral|mixtral|moonshot|nemotron|openai|phi-|qianfan|qwen|tc-code|\bunic\b"
)


def desktop_gateway_ok(name: str) -> bool:
    t = name.lower()
    if _DESKTOP_VENDORS.search(t):
        return False
    return bool(_DESKTOP_EXACT.match(t)) or any(w in t for w in ["claude", *_DESKTOP_FAMILIES, "anthropic"])


def test_mirror_rejects_what_desktop_rejected():
    # positive control: the exact names Desktop flagged in the 12-26 screenshot
    assert not desktop_gateway_ok("claude-free-gemini-3-8-flash")
    assert not desktop_gateway_ok("claude-free-nvidia-glm-5-3-flash")
    assert desktop_gateway_ok("claude-free-nvidia-step5-preview")
    assert desktop_gateway_ok("claude-opus-5-5")


def test_every_real_catalog_route_passes_desktop_gateway_check():
    import json

    catalog = json.loads((MODULE_PATH.parent.parent / "config" / "dispatch-preferences.json").read_text())
    routes = fa_broker_routes.load_routes(catalog)
    assert len([r for r in routes if r.kind == "free"]) >= 3, "catalog yielded too few free routes to prove anything"
    bad = [r.name for r in routes if not desktop_gateway_ok(r.name)]
    assert not bad, f"Desktop would reject these route names: {bad}"


def test_vendor_aliases_render_desktop_valid_names():
    for alias in ["Gemini 3.8 Flash!", "nvidia-glm-5.3-flash", "mistral-codestral", "groq-gpt-oss-120b", "qwen4", "phi-5"]:
        name = fa_broker_routes.route_name(alias)
        assert DESKTOP_NAME.match(name) and desktop_gateway_ok(name), f"{alias!r} -> {name!r}"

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
    assert by_name[fa_broker_routes.route_name("mistral-large-4")].window is None
    assert by_name[fa_broker_routes.route_name("Gemini 3.8 Flash!")].window == 1048576
    assert by_name[fa_broker_routes.route_name("Gemini 3.8 Flash!")].upstream == "gemini/gemini-3.8-flash"
    # with a provider, "model" is the provider's own id, sent verbatim: a leading segment equal to the provider's
    # name is NVIDIA's org (live 12-27 404 when it was stripped), so it is kept, never de-duplicated
    assert by_name[fa_broker_routes.route_name("mistral-large-4")].upstream == "nvidia/nvidia/mistral-large-4-1t-a52b"
    # without a provider the row already carries "provider/model" and goes through as is
    no_prov = fa_broker_routes.load_routes({"order": [{"id": "np", "kind": "remote", "model": "groq/openai/gpt-oss-120b"}]})
    assert {r.name: r for r in no_prov}[fa_broker_routes.route_name("np")].upstream == "groq/openai/gpt-oss-120b"
    assert by_name[fa_broker_routes.route_name("Gemini 3.8 Flash!")].label == "Gemini 3.8 Flash"
    # excluded ids and non-remote entries are not free routes
    assert fa_broker_routes.route_name("nvidia-nemotron-3-ultra") not in by_name
    assert fa_broker_routes.route_name("qwen38") not in by_name

def test_window_falls_back_to_provider_limits_by_provider_and_model():
    catalog = {"order": [{"id": "groq-x", "kind": "remote", "provider": "groq", "model": "openai/gpt-oss-120b"}]}
    limits = {"groq:openai/gpt-oss-120b": {"context": 131072}}
    by_name = {r.name: r for r in fa_broker_routes.load_routes(catalog, limits)}
    assert by_name[fa_broker_routes.route_name("groq-x")].window == 131072
    # the catalog's own window still wins, and an unknown model stays None (admission fails closed)
    catalog["order"].append({"id": "own", "kind": "remote", "provider": "groq", "model": "openai/gpt-oss-120b", "context_window": 8000})
    catalog["order"].append({"id": "unknown", "kind": "remote", "provider": "groq", "model": "nope"})
    by_name = {r.name: r for r in fa_broker_routes.load_routes(catalog, limits)}
    assert by_name[fa_broker_routes.route_name("own")].window == 8000
    assert by_name[fa_broker_routes.route_name("unknown")].window is None


def test_a_paid_catalog_entry_is_never_a_free_route():
    catalog = {"order": [{"id": "meta-x", "kind": "remote", "provider": "meta", "model": "m", "paid": True}]}
    assert fa_broker_routes.route_name("meta-x") not in {r.name for r in fa_broker_routes.load_routes(catalog)}


def test_the_live_start_path_gives_real_routes_a_window():
    import json

    root = MODULE_PATH.parent.parent
    catalog = json.loads((root / "config" / "dispatch-preferences.json").read_text())
    limits = json.loads((root / "config" / "provider-limits.json").read_text())["models"]
    free = [r for r in fa_broker_routes.load_routes(catalog, limits) if r.kind == "free"]
    assert sum(1 for r in free if r.window) >= 3, [(r.label, r.window) for r in free]
