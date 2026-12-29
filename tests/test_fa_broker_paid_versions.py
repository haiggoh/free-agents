#!/usr/bin/env python3
"""Task 6 (plan 2026-12-28-broker-auto-setup-and-restart): the broker offers one paid row per tier as the gateway's
tier alias (claude-sonnet / claude-haiku / claude-opus), labelled with the version the gateway says that alias serves
(user choice 2026-12-28: "Tier aliases + live labels"), and notes once when a tier moves. Fake gateway only."""

from __future__ import annotations

import json
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO / "bin"))
import fa_broker_paid as fbp  # noqa: E402
from fa_broker_routes import Route, models_payload  # noqa: E402

KEY = "synthetic-paid-key-" + "k" * 24
INFO = {"data": [
    {"model_name": "claude-sonnet", "litellm_params": {"model": "bedrock/eu.anthropic.claude-sonnet-5-6", "api_key": KEY}},
    {"model_name": "claude-opus", "litellm_params": {"model": "bedrock/eu.anthropic.claude-opus-5-5"}},
    {"model_name": "claude-haiku", "litellm_params": {"model": "bedrock/eu.anthropic.claude-haiku-5-5"}},
    {"model_name": "claude-opus-5-5", "litellm_params": {"model": "bedrock/eu.anthropic.claude-opus-5-5"}},
    {"model_name": "gpt-x", "litellm_params": {"model": "openai/gpt-x"}},
]}
MODELS = {"data": [
    {"id": "claude-sonnet", "max_input_tokens": 1000000}, {"id": "claude-opus", "max_input_tokens": 200000},
    {"id": "claude-haiku", "max_input_tokens": 1000000},
]}
DEFAULT_ROWS = [
    {"name": "claude-sonnet", "supports1m": True, "anthropicFamilyTier": "sonnet", "isFamilyDefault": True},
    {"name": "claude-haiku", "supports1m": True, "anthropicFamilyTier": "haiku", "isFamilyDefault": True},
    {"name": "claude-opus-5-5", "supports1m": True, "labelOverride": "Claude Opus 5.5", "anthropicFamilyTier": "opus",
     "isFamilyDefault": True},
]


def _fetch(path_map):
    def fetch(path, key):
        assert key == KEY
        if path not in path_map:
            raise OSError("unreachable")
        return path_map[path]
    return fetch


def test_discovery_reads_what_each_tier_alias_serves():
    got = fbp.discover_paid_versions(KEY, fetch=_fetch({"/model/info": INFO, "/v1/models": MODELS}))
    assert got == {"sonnet": {"target": "claude-sonnet-5-6", "label": "Claude Sonnet 5.6", "supports_1m": True},
                   "opus": {"target": "claude-opus-5-5", "label": "Claude Opus 5.5", "supports_1m": False},
                   "haiku": {"target": "claude-haiku-5-5", "label": "Claude Haiku 5.5", "supports_1m": True}}
    assert KEY not in json.dumps(got), "nothing from litellm_params but the model id ever leaves discovery"


def test_an_unreachable_or_garbled_gateway_gives_none():
    assert fbp.discover_paid_versions(KEY, fetch=_fetch({})) is None
    assert fbp.discover_paid_versions(KEY, fetch=_fetch({"/model/info": {"data": "x"}, "/v1/models": MODELS})) is None


def _routes():
    return [Route(name=n, label=n, kind="paid", upstream=n, window=None)
            for n in ("claude-sonnet", "claude-haiku", "claude-opus-5-5", "claude-opus")] + [
        Route(name="claude-free-a", label="Free A", kind="free", upstream="nvidia/a", window=1048576)]


def test_one_paid_row_per_tier_as_its_alias_with_the_live_label():
    versions = {"sonnet": {"target": "claude-sonnet-5-6", "label": "Claude Sonnet 5.6", "supports_1m": True},
                "opus": {"target": "claude-opus-5-5", "label": "Claude Opus 5.5", "supports_1m": False}}
    rows = models_payload(_routes(), DEFAULT_ROWS, versions)["data"]
    assert [r["id"] for r in rows] == ["claude-sonnet", "claude-haiku", "claude-opus", "claude-free-a"], \
        "Default's tier order; the pinned claude-opus-5-5 is offered as the claude-opus alias"
    by = {r["id"]: r for r in rows}
    assert by["claude-sonnet"]["display_name"] == "Claude Sonnet 5.6"
    assert by["claude-opus"]["display_name"] == "Claude Opus 5.5" and by["claude-opus"]["supports_1m"] is False
    assert by["claude-haiku"]["display_name"] == "claude-haiku", "no live data: Default's own label (none) -> the id"
    assert by["claude-haiku"]["supports_1m"] is True, "no live data: Default's flag"
    assert by["claude-opus"]["anthropic_family_tier"] == "opus"


def test_without_live_versions_the_rows_are_unchanged_from_default():
    rows = models_payload(_routes(), DEFAULT_ROWS)["data"]
    assert [r["id"] for r in rows][:3] == ["claude-sonnet", "claude-haiku", "claude-opus-5-5"]
    assert rows[2]["display_name"] == "Claude Opus 5.5"


def test_a_tier_move_is_recorded_once(tmp_path):
    state = tmp_path / "state"
    state.mkdir()
    v55 = {"opus": {"target": "claude-opus-5-5", "label": "Claude Opus 5.5", "supports_1m": True}}
    v56 = {"opus": {"target": "claude-opus-5-6", "label": "Claude Opus 5.6", "supports_1m": True}}
    assert fbp.note_tier_moves(state, v55) == [], "the first look records, it does not announce"
    assert fbp.note_tier_moves(state, v55) == []
    assert fbp.note_tier_moves(state, v56) == ["opus now serves Claude Opus 5.6 (was Claude Opus 5.5)"]
    assert fbp.take_tier_notice(state) == "opus now serves Claude Opus 5.6 (was Claude Opus 5.5)"
    assert fbp.take_tier_notice(state) == "", "shown once"
    assert fbp.note_tier_moves(state, None) == [], "an unreachable gateway never forgets or announces"


def test_start_records_live_versions_and_the_front_serves_them(tmp_path, monkeypatch):
    import fa_broker
    monkeypatch.setenv("FA_BROKER_PAID_DISCOVERY", "1")
    monkeypatch.setenv("FA_BROKER_STATE_DIR", str(tmp_path / "state"))
    (tmp_path / "state").mkdir()
    monkeypatch.setattr(fbp.PaidKey, "get", lambda self: KEY)
    monkeypatch.setattr(fbp, "make_fetch", lambda base: _fetch({"/model/info": INFO, "/v1/models": MODELS}))
    got = fa_broker._paid_versions(["/usr/bin/true"], "https://gw.example.invalid", 60)
    assert got["opus"]["label"] == "Claude Opus 5.5"
    assert (tmp_path / "state" / "paid-versions.json").exists()
    assert KEY not in (tmp_path / "state" / "paid-versions.json").read_text()
    monkeypatch.setattr(fbp, "make_fetch", lambda base: _fetch({}))
    assert fa_broker._paid_versions(["/usr/bin/true"], "https://gw.example.invalid", 60) is None
    monkeypatch.setenv("FA_BROKER_PAID_DISCOVERY", "0")
    assert fa_broker._paid_versions(["/usr/bin/true"], "https://gw.example.invalid", 60) is None


def test_an_alias_pointing_at_another_tier_is_ignored():
    crossed = {"data": [{"model_name": "claude-haiku", "litellm_params": {"model": "bedrock/eu.anthropic.claude-sonnet-5-5"}},
                        {"model_name": "claude-opus", "litellm_params": {"model": "bedrock/eu.anthropic.claude-opus-5-5"}}]}
    got = fbp.discover_paid_versions(KEY, fetch=_fetch({"/model/info": crossed, "/v1/models": MODELS}))
    assert set(got) == {"opus"}, "a haiku alias serving sonnet is never labelled as haiku"
