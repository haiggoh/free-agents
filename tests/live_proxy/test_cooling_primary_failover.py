#!/usr/bin/env python3
"""0.69.1 delivery proof, in the gated live_proxy suite: a COOLING primary with a healthy
fallback is never called upstream, and the fallback answers the client.

Why this file exists: tests/test_litellm_contract.py::test_7/7b prove the same thing but the
whole file is load_sensitive, which every gate deselects. They went red at 0.67.1 (commit
ac0f120b canonicalised the per-model cooldown key: 'nvidia_nim/vendor/x' -> 'vendor/x')
because their fixture planted the RAW key, and no gate noticed for five releases. Here the
primary has a PRODUCTION-shaped three-segment name (real NVIDIA ids are
nvidia_nim/<vendor>/<model>), and the seeded key is DERIVED from rate_limiter._cool_key, so
this test follows the product's key rule instead of a literal copy of it.
"""
import json
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "bin"))
from rate_limiter import _cool_key  # noqa: E402

TEST_MODEL = "claude-opus-5-5"
PRIMARY = "nvidia_nim/vendor/fake-primary"   # three segments, like nvidia_nim/mistralai/...


def test_cooling_primary_fails_over_with_zero_primary_hits(fake_upstream, live_proxy,
                                                           anthropic_stream, two_tier_config,
                                                           tmp_path):
    primary, fallback = fake_upstream("ok"), fake_upstream("ok")
    state = tmp_path / "cooling-primary-state"
    now = time.time()
    state.write_text(json.dumps({
        "stamps": [], "cooldown_until": 0.0, "limit": 40, "consecutive_429s": 0,
        "last_429_time": 0.0, "owners": {}, "waiters": {}, "deficit": {},
        # ONE spelling only — the product's canonical key, never a raw guess
        "models": {_cool_key(PRIMARY): {"until": now + 3600, "n": 3, "last": now}}}))
    config = two_tier_config(primary.port, fallback.port, hooks=True)
    assert "model: nvidia_nim/fake-primary" in config, "rig config shape changed"
    config = config.replace("model: nvidia_nim/fake-primary", f"model: {PRIMARY}")
    proxy = live_proxy(config, env={"LA_NVIDIA_THROTTLE_STATE": str(state),
                                    "LA_PROXY_FALLBACK_NAMES": "la-fallback-1"})
    try:
        status, events, _headers = anthropic_stream(proxy.port, model=TEST_MODEL)
        log = proxy.log_text()[-2000:]
        assert status == 200, (status, events, log)
        assert primary.hits() == [], ("the cooling primary was called upstream",
                                      primary.hits(), log)
        assert len(fallback.hits()) == 1, (fallback.hits(), log)
        assert "failing over to a fallback at once" in proxy.log_text(), log
    finally:
        proxy.stop()
