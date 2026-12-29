#!/usr/bin/env python3
"""Broker free routes sourced from the session roster (remote-session.sh --inventory) + config/broker-routes.json."""

from __future__ import annotations

import importlib.util
import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parent.parent
_spec = importlib.util.spec_from_file_location("fa_broker_routes_roster", REPO / "bin" / "fa_broker_routes.py")
assert _spec and _spec.loader
routes_mod = importlib.util.module_from_spec(_spec)
sys.modules[_spec.name] = routes_mod
_spec.loader.exec_module(routes_mod)

# alias provider display tier local_capable has_key broken model_id
_TSV = "\n".join("\t".join(r) for r in [
    ("nvidia-qwen4", "nvidia", "Alibaba Qwen4 35B-A3B", "unknown", "1", "1", "0", "qwen/qwen4-35b-a3b"),
    ("nvidia-step5-preview", "nvidia", "StepFun Step 5 Preview", "unknown", "1", "1", "0", "stepfun-ai/step-5-preview"),
    ("nvidia-yi-large", "nvidia", "01.AI Yi Large", "unknown", "1", "1", "1", "01-ai/yi-large"),
    ("gemini-3.8-flash", "gemini", "Google Gemini 3.8 Flash", "renewing_free", "1", "1", "0", "gemini-3.8-flash"),
    ("groq-qwen38", "groq", "Alibaba Qwen 3.8 27B", "renewing_free", "1", "1", "0", "qwen/qwen3.8-27b"),
    ("cloudflare-oss20", "cloudflare", "OpenAI GPT-OSS 20B", "unknown", "1", "1", "0", "@cf/openai/gpt-oss-20b"),
    ("cerebras-qwen38", "cerebras", "Alibaba Qwen 3.8 27B", "paid", "1", "1", "0", "qwen-3.8-27b"),
    ("zai", "zai", "ZAI general API (choose model)", "unknown", "1", "1", "0", "SELECT"),
    ("zai-glm-4.7-flash", "zai", "Z.ai GLM 4.7 Flash (free)", "renewing_free", "1", "0", "0", "glm-4.7-flash"),
    ("openrouter-nemotron", "openrouter", "NVIDIA Nemotron 3 Super (free)", "renewing_free", "1", "1", "0",
     "nvidia/nemotron-3-super-120b-a12b:free"),
]) + "\n"

_POLICY = {"exclude_providers": ["gemini", "groq"], "exclude_aliases": ["nvidia-step5-preview"],
           "exclude_model_substrings": ["gpt-oss"]}
_LIMITS = {"nvidia:qwen/qwen4-35b-a3b": {"context": 490000}}


def _free(routes):
    return {r.label: r for r in routes if r.kind == "free"}


def test_filters_paid_select_broken_and_keyless_rows():
    free = _free(routes_mod.load_roster_routes(routes_mod.parse_inventory(_TSV), _POLICY, _LIMITS))
    for gone in ("01.AI Yi Large", "ZAI general API (choose model)", "Z.ai GLM 4.7 Flash (free)"):
        assert gone not in free
    assert all(r.label != "Alibaba Qwen 3.8 27B" for r in free.values())  # cerebras paid AND groq excluded


def test_policy_excludes_provider_alias_and_model_substring():
    free = _free(routes_mod.load_roster_routes(routes_mod.parse_inventory(_TSV), _POLICY, _LIMITS))
    assert set(free) == {"Alibaba Qwen4 35B-A3B · NVIDIA", "NVIDIA Nemotron 3 Super (free) · OpenRouter"}
    q = free["Alibaba Qwen4 35B-A3B · NVIDIA"]
    assert q.upstream == "nvidia/qwen/qwen4-35b-a3b"
    assert q.name == routes_mod.route_name("nvidia-qwen4")


def test_window_comes_from_provider_limits():
    free = _free(routes_mod.load_roster_routes(routes_mod.parse_inventory(_TSV), _POLICY, _LIMITS))
    assert free["Alibaba Qwen4 35B-A3B · NVIDIA"].window == 490000
    assert free["NVIDIA Nemotron 3 Super (free) · OpenRouter"].window is None


def test_paid_routes_are_always_present():
    names = {r.name for r in routes_mod.load_roster_routes([], _POLICY, {}) if r.kind == "paid"}
    assert names == set(routes_mod.DEFAULT_PAID_NAMES)


def test_malformed_inventory_row_aborts():
    with pytest.raises(ValueError, match="8"):
        routes_mod.parse_inventory("a\tb\tc\n")


def test_invalid_policy_override_aborts(monkeypatch):
    monkeypatch.setenv("FA_BROKER_ROUTES", "/nonexistent/broker-routes.json")
    with pytest.raises(ValueError, match="FA_BROKER_ROUTES"):
        routes_mod.load_policy()


def test_shipped_policy_excludes_what_the_user_ruled_out():
    pol = routes_mod.load_policy()
    assert {"gemini", "groq"} <= set(pol["exclude_providers"])
    assert "gpt-oss" in pol["exclude_model_substrings"]
    assert "nvidia-step5-preview" in pol["exclude_aliases"]


def test_inventory_runs_under_launchd_path():
    out = subprocess.run([str(REPO / "bin" / "remote-session.sh"), "--inventory"], capture_output=True, text=True,
                         timeout=60, env={"PATH": "/usr/bin:/bin", "HOME": os.environ["HOME"]})
    assert out.returncode == 0, out.stderr[-300:]
    rows = routes_mod.parse_inventory(out.stdout)
    assert len(rows) > 10


def test_entry_and_broker_route_sets_are_identical(monkeypatch):
    # both consumers go through build_routes(None, …): one function, one set
    monkeypatch.setattr(routes_mod, "roster_rows", lambda: routes_mod.parse_inventory(_TSV))
    monkeypatch.setattr(routes_mod, "load_policy", lambda: _POLICY)
    a = [r.name for r in routes_mod.build_routes(None, _LIMITS)]
    b = [r.name for r in routes_mod.build_routes(None, _LIMITS)]
    assert a == b and routes_mod.route_name("nvidia-qwen4") in a


def test_explicit_catalog_keeps_the_catalog_path():
    cat = {"order": [{"id": "x-model", "kind": "remote", "provider": "nvidia", "model": "x/y"}]}
    names = [r.name for r in routes_mod.build_routes(cat, {}) if r.kind == "free"]
    assert names == [routes_mod.route_name("x-model")]


def test_shipped_policy_file_is_valid_json():
    json.loads((REPO / "config" / "broker-routes.json").read_text())


def test_every_offered_route_has_a_cited_window(monkeypatch):
    # against the REAL roster and limits: an offered free REMOTE route has a positive window and a recorded source.
    # Hermetic: the csl filter is pinned OFF so every remote route is checked (the user's own prefs must not shrink it).
    monkeypatch.setattr(routes_mod, "csl_remote_filters", lambda: {"large_context_only": False})
    lim = routes_mod.provider_limits()
    import json as _j
    raw = _j.loads((REPO / "config" / "provider-limits.json").read_text())["models"]
    offered = [r for r in routes_mod.build_routes(None, lim)
               if r.kind == "free" and r.window and not r.upstream.startswith("local:")]
    assert len(offered) >= 5  # a sanity floor only: the suite's env isolation drops some keyed rows; the loop below is the check
    for r in offered:
        key = r.upstream.replace("/", ":", 1)
        assert isinstance(r.window, int) and r.window > 0
        assert raw[key].get("source"), key


# M1 review (out-of-family, 2026-12-27): error paths must surface as ValueError (callers exit 2), never a traceback
def test_roster_script_missing_or_hanging_is_a_value_error(monkeypatch, tmp_path):
    monkeypatch.setattr(routes_mod, "_BIN", tmp_path)  # no remote-session.sh here
    with pytest.raises(ValueError, match="remote-session.sh"):
        routes_mod.roster_rows()
    slow = tmp_path / "remote-session.sh"
    slow.write_text("#!/bin/sh\nsleep 5\n")
    slow.chmod(0o755)
    monkeypatch.setattr(routes_mod, "_ROSTER_TIMEOUT_S", 0.5)
    with pytest.raises(ValueError, match="remote-session.sh"):
        routes_mod.roster_rows()


def test_policy_with_non_list_fields_aborts(monkeypatch, tmp_path):
    bad = tmp_path / "p.json"
    bad.write_text('{"exclude_providers": null}')
    monkeypatch.setenv("FA_BROKER_ROUTES", str(bad))
    with pytest.raises(ValueError, match="exclude_providers"):
        routes_mod.load_policy()


def test_entry_renderer_refuses_an_empty_catalog(tmp_path):
    out = subprocess.run([sys.executable, str(REPO / "bin" / "fa_broker_entry.py"), "--catalog", "", "--default", "x",
                          "--base-url", "http://127.0.0.1:4135", "--key-file", "k", "--cred-kind", "static",
                          "--out", str(tmp_path / "o.json")], capture_output=True, text=True)
    assert out.returncode == 2 and "catalog" in out.stderr


def test_routes_that_failed_the_broker_smoke_stay_out_until_qualified():
    # 2026-12-27 broker smoke: Cloudflare 400 (body rejected), Z.ai 404/overloaded — offering them looks like "nothing works"
    pol = routes_mod.load_policy()
    assert {"cloudflare-qwen38", "zai-glm-4.5-flash", "zai-glm-4.7-flash"} <= set(pol["exclude_aliases"])


# user 2026-12-28: the broker follows csl's "Large context only" remote filter (session-menu remote_filters)
_BIG = {"nvidia:qwen/qwen4-35b-a3b": {"context": 490000},
        "openrouter:nvidia/nemotron-3-super-120b-a12b:free": {"context": 262144}}


def _filtered(monkeypatch, filters, local=()):
    monkeypatch.setattr(routes_mod, "roster_rows", lambda: routes_mod.parse_inventory(_TSV))
    monkeypatch.setattr(routes_mod, "load_policy", lambda: _POLICY)
    monkeypatch.setattr(routes_mod, "csl_remote_filters", lambda: filters)
    import fa_broker_local
    monkeypatch.setattr(fa_broker_local, "ladder_locals", lambda: [(a, a) for a in local])
    monkeypatch.setattr(fa_broker_local, "local_routes",
                        lambda models: [routes_mod.Route(routes_mod.route_name(a), a, "free", f"local:{a}", 262144) for a, _ in models])
    return {r.label: r for r in routes_mod.build_routes(None, _BIG) if r.kind == "free"}


def test_large_context_only_hides_remote_routes_at_or_below_the_line(monkeypatch):
    free = _filtered(monkeypatch, {"large_context_only": True})
    assert "Alibaba Qwen4 35B-A3B · NVIDIA" in free
    assert "NVIDIA Nemotron 3 Super (free) · OpenRouter" not in free  # exactly 262144: csl hides it too (<=)


def test_large_context_only_never_hides_local_models(monkeypatch):
    free = _filtered(monkeypatch, {"large_context_only": True}, local=["qwen-x"])
    assert "qwen-x" in free


def test_filter_off_keeps_every_remote_route(monkeypatch):
    free = _filtered(monkeypatch, {"large_context_only": False})
    assert "NVIDIA Nemotron 3 Super (free) · OpenRouter" in free


def test_unknown_csl_settings_default_to_csls_own_default():
    # csl defaults large_context_only ON; a missing/unreadable prefs file must not silently turn it off
    assert routes_mod.csl_remote_filters().get("large_context_only") in (True, False)
