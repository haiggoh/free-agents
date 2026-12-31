#!/usr/bin/env python3
"""GET /v1/models on the broker front: the list Desktop discovers when its entry carries no inferenceModels
(plan 2026-12-28-broker-model-discovery-and-separate-profile, Task 1). In-process front, fake upstreams only."""

from __future__ import annotations

import json
import sys
import threading
import urllib.error
import urllib.request
from http.server import ThreadingHTTPServer
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO / "bin"))

import fa_broker_front as ff  # noqa: E402
from fa_broker_routes import Route, models_payload, offered_routes  # noqa: E402

KEY = "test-broker-key-" + "y" * 24
ROUTES = [
    {"name": "claude-sonnet", "label": "claude-sonnet", "kind": "paid", "upstream": "claude-sonnet", "window": None},
    {"name": "claude-opus-5-5", "label": "claude-opus-5-5", "kind": "paid", "upstream": "claude-opus-5-5", "window": None},
    {"name": "claude-free-aaaa0001", "label": "Big Remote", "kind": "free", "upstream": "nvidia/x/big", "window": 1048576},
    {"name": "claude-free-aaaa0002", "label": "Mid Remote", "kind": "free", "upstream": "nvidia/x/mid", "window": 490000},
    {"name": "claude-free-aaaa0003", "label": "No Window", "kind": "free", "upstream": "openrouter/x/nowin", "window": None},
    {"name": "claude-free-aaaa0004", "label": "qwen-x (local)", "kind": "free", "upstream": "local:qwen-x", "window": 262144},
    {"name": "claude-haiku", "label": "claude-haiku", "kind": "paid", "upstream": "claude-haiku", "window": None},
]
# Default's own rows, as `start` records them: sonnet and opus listed, haiku NOT (so it is never offered)
PAID_MODELS = [
    {"name": "claude-sonnet", "supports1m": True, "anthropicFamilyTier": "sonnet", "isFamilyDefault": True, "maxEffort": "max"},
    {"name": "claude-opus-5-5", "supports1m": False, "labelOverride": "Claude Opus 5.5", "anthropicFamilyTier": "opus"},
]


def _front(tmp: Path, version: str | None = None):
    runtime = {"routes": ROUTES, "paid_base_url": "http://127.0.0.1:9", "helper": ["/usr/bin/true"], "key_ttl_s": 60,
               "internal_port": 9, "strict_free": False, "local": None, "paid_models": PAID_MODELS}
    if version is not None:
        runtime["version"] = version
    app = ff.FrontApp(runtime, KEY, tmp / "ledger.jsonl", False)
    srv = ThreadingHTTPServer(("127.0.0.1", 0), ff.FrontHandler)
    srv.app = app
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    return srv


def _get(port: int, headers: dict) -> tuple[int, dict]:
    req = urllib.request.Request(f"http://127.0.0.1:{port}/v1/models?limit=1000", headers=headers)
    try:
        with urllib.request.urlopen(req, timeout=10) as r:
            return r.status, json.loads(r.read())
    except urllib.error.HTTPError as exc:
        return exc.code, json.loads(exc.read() or b"{}")


def test_models_needs_the_broker_key(tmp_path):
    srv = _front(tmp_path)
    try:
        port = srv.server_address[1]
        assert _get(port, {})[0] == 401
        assert _get(port, {"x-api-key": "wrong"})[0] == 401
        status, body = _get(port, {"x-api-key": KEY, "anthropic-version": "2023-06-01"})
        assert status == 200, body
        assert KEY not in json.dumps(body)
    finally:
        srv.shutdown()


def test_models_lists_exactly_the_offered_routes_with_labels(tmp_path):
    srv = _front(tmp_path)
    try:
        status, body = _get(srv.server_address[1], {"authorization": f"Bearer {KEY}"})
    finally:
        srv.shutdown()
    assert status == 200
    rows = {m["id"]: m for m in body["data"]}
    assert list(rows) == ["claude-sonnet", "claude-opus-5-5", "claude-free-aaaa0001", "claude-free-aaaa0002",
                          "claude-free-aaaa0004"], "runtime order; never a window-less route or one Default lacks"
    assert body["has_more"] is False and body["last_id"] == "claude-free-aaaa0004"
    assert rows["claude-free-aaaa0001"]["display_name"] == "Big Remote"
    assert rows["claude-free-aaaa0004"]["display_name"] == "qwen-x (local)"
    assert rows["claude-free-aaaa0002"]["max_input_tokens"] == 490000
    assert all(m["type"] == "model" for m in body["data"])


def test_free_rows_never_offer_a_1m_variant_and_paid_rows_copy_defaults_flags(tmp_path):
    rows = {m["id"]: m for m in models_payload([Route(**r) for r in ROUTES], PAID_MODELS)["data"]}
    # supports_1m=false wins over max_input_tokens in Desktop's parser: a free route never gets a [1m] picker variant
    assert rows["claude-free-aaaa0001"]["supports_1m"] is False
    assert rows["claude-sonnet"]["anthropic_family_tier"] == "sonnet"
    assert rows["claude-sonnet"]["supports_1m"] is True and rows["claude-sonnet"]["is_family_default"] is True
    assert rows["claude-opus-5-5"]["display_name"] == "Claude Opus 5.5"
    assert rows["claude-opus-5-5"]["supports_1m"] is False, "Default's flag, never an invented True"
    assert "is_family_default" not in rows["claude-opus-5-5"]
    assert "claude-haiku" not in rows, "a paid route Default does not list is never offered"


def test_without_defaults_rows_no_paid_model_is_offered():
    ids = [m["id"] for m in models_payload([Route(**r) for r in ROUTES])["data"]]
    assert ids and all(i.startswith("claude-free-") for i in ids)


def test_the_entry_and_the_endpoint_offer_the_same_models():
    import fa_broker_entry as fe
    routes = [Route(**r) for r in ROUTES]
    entry = fe.render_entry({"inferenceModels": PAID_MODELS}, routes, "http://127.0.0.1:4135", KEY, "static",
                            with_model_list=True)
    listed = [m["name"] for m in entry["inferenceModels"]]
    served = [m["id"] for m in models_payload(routes, PAID_MODELS)["data"]]
    assert sorted(listed) == sorted(served), "the static list and discovery never disagree, paid rows included"
    assert {r.name for r in offered_routes(routes) if r.kind == "free"} <= set(served)


def test_start_records_only_defaults_paid_rows():
    import fa_broker
    rows = fa_broker.paid_picker_rows({"inferenceModels": ["claude-haiku", {"name": "claude-opus-5-5", "supports1m": True},
                                                          {"name": "gpt-x"}, 7]})
    assert rows == [{"name": "claude-haiku"}, {"name": "claude-opus-5-5", "supports1m": True}]
    assert fa_broker.paid_picker_rows({}) == [] and fa_broker.paid_picker_rows({"inferenceModels": "x"}) == []


def test_the_default_entry_has_no_model_list_so_desktop_discovers():
    import fa_broker_entry as fe
    entry = fe.render_entry({"inferenceModels": [{"name": "claude-sonnet"}]}, [Route(**r) for r in ROUTES],
                            "http://127.0.0.1:4135", KEY, "static")
    assert "inferenceModels" not in entry
    assert entry["inferenceGatewayBaseUrl"] == "http://127.0.0.1:4135"


def test_other_get_paths_stay_404(tmp_path):
    srv = _front(tmp_path)
    try:
        req = urllib.request.Request(f"http://127.0.0.1:{srv.server_address[1]}/v1/other", headers={"x-api-key": KEY})
        try:
            urllib.request.urlopen(req, timeout=10)
            code = 200
        except urllib.error.HTTPError as exc:
            code = exc.code
    finally:
        srv.shutdown()
    assert code == 404


def test_paid_models_come_first_in_defaults_order_so_new_chats_start_paid():
    # Desktop: "Without inferenceModels, the default model is the first one in the picker" (user 2026-12-28: paid first)
    runtime_order = [ROUTES[2], ROUTES[1], ROUTES[3], ROUTES[0]]  # free, opus, free, sonnet — as a live runtime lists them
    ids = [m["id"] for m in models_payload([Route(**r) for r in runtime_order], PAID_MODELS)["data"]]
    assert ids == ["claude-sonnet", "claude-opus-5-5", "claude-free-aaaa0001", "claude-free-aaaa0002"]
