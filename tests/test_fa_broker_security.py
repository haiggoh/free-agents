#!/usr/bin/env python3
"""Task 1.3 tests: broker auth and request hygiene (bin/fa_broker_security.py)."""

from __future__ import annotations

import importlib.util
import inspect
import sys
import uuid
from pathlib import Path

MODULE_PATH = Path(__file__).resolve().parent.parent / "bin" / "fa_broker_security.py"
spec = importlib.util.spec_from_file_location("fa_broker_security", MODULE_PATH)
assert spec and spec.loader
fa_broker_security = importlib.util.module_from_spec(spec)
sys.modules[spec.name] = fa_broker_security
spec.loader.exec_module(fa_broker_security)

BROKER_KEY = "BROKER-KEY-XYZ"
GOOD = {"Authorization": f"Bearer {BROKER_KEY}", "Host": "127.0.0.1:4170"}


def test_missing_or_wrong_credential_is_401():
    host = {"Host": "127.0.0.1:4170"}
    assert fa_broker_security.check_inbound(dict(host), BROKER_KEY, 10, 1000)[0] == 401
    assert fa_broker_security.check_inbound(dict(host, Authorization="Bearer wrong"), BROKER_KEY, 10, 1000)[0] == 401
    assert fa_broker_security.check_inbound(dict(host, **{"x-api-key": "wrong"}), BROKER_KEY, 10, 1000)[0] == 401
    assert fa_broker_security.check_inbound(GOOD, BROKER_KEY, 10, 1000) is None
    assert fa_broker_security.check_inbound(dict(host, **{"x-api-key": BROKER_KEY}), BROKER_KEY, 10, 1000) is None
    # empty configured key must fail closed, not match an empty header
    assert fa_broker_security.check_inbound(dict(host, Authorization=""), "", 10, 1000)[0] == 401


def test_credential_verified_skips_only_the_credential_check():
    # LiteLLM authenticates first (master_key, secrets.compare_digest) and strips the key from the
    # headers its hooks see (litellm_pre_call_utils.py:1821); the hook may skip ONLY that check
    host = {"Host": "127.0.0.1:4170"}
    assert fa_broker_security.check_inbound(host, BROKER_KEY, 10, 1000, credential_verified=True) is None
    assert fa_broker_security.check_inbound({"Host": "evil.invalid"}, BROKER_KEY, 10, 1000, credential_verified=True)[0] == 421
    assert fa_broker_security.check_inbound(dict(host, Origin="http://x"), BROKER_KEY, 10, 1000, credential_verified=True)[0] == 403
    assert fa_broker_security.check_inbound(host, BROKER_KEY, 1001, 1000, credential_verified=True)[0] == 413
    assert fa_broker_security.check_inbound(host, BROKER_KEY, 10, 1000)[0] == 401  # default still demands it


def test_host_origin_body_checked_before_credentials():
    # M-A finding 4: no credential at all must still get 421/403/413, never an
    # auth-oracle 401 that reveals whether a guessed key is correct
    assert fa_broker_security.check_inbound({}, BROKER_KEY, 10, 1000)[0] == 421
    assert fa_broker_security.check_inbound({"Origin": "http://evil.example", "Host": "127.0.0.1:4170"}, BROKER_KEY, 10, 1000)[0] == 403
    assert fa_broker_security.check_inbound({"Host": "127.0.0.1:4170"}, BROKER_KEY, 1001, 1000)[0] == 413


def test_credential_compared_with_compare_digest():
    # both the x-api-key and the Authorization comparisons must use compare_digest,
    # so an == mutant (timing-unsafe) drops the count below 2
    src = inspect.getsource(fa_broker_security.check_inbound)
    assert src.count("compare_digest") >= 2


def test_non_loopback_host_is_421():
    bad = dict(GOOD, Host="example.invalid:4170")
    assert fa_broker_security.check_inbound(bad, BROKER_KEY, 10, 1000)[0] == 421
    assert fa_broker_security.check_inbound(dict(GOOD, Host="localhost:4170"), BROKER_KEY, 10, 1000)[0] == 421


def test_any_origin_is_403_no_cors():
    bad = dict(GOOD, Origin="http://evil.example")
    status, _ = fa_broker_security.check_inbound(bad, BROKER_KEY, 10, 1000)
    assert status == 403


def test_body_over_limit_is_413():
    status, text = fa_broker_security.check_inbound(GOOD, BROKER_KEY, 1001, 1000)
    assert status == 413
    assert "1001" in text and "1000" in text


def test_planted_key_never_reaches_upstream():
    planted = f"PLANTED-{uuid.uuid4()}"
    joyia_stub = "sk-joyia-STUB-do-not-ship"
    headers = {
        "Authorization": f"Bearer {planted}",
        "X-Api-Key": BROKER_KEY,
        "Cookie": f"session={joyia_stub}",
        "X-Forwarded-For": "10.0.0.1",
        "X-Forwarded-Proto": "https",
        "Proxy-Authorization": f"Bearer {joyia_stub}",
        "Host": "127.0.0.1:4170",
        "Anthropic-Version": "2023-06-01",
    }
    scrubbed = fa_broker_security.scrub_upstream_headers(headers)
    blob = str(scrubbed)
    assert planted not in blob
    assert joyia_stub not in blob
    assert "authorization" not in {k.lower() for k in scrubbed}
    assert "x-api-key" not in {k.lower() for k in scrubbed}
    assert "cookie" not in {k.lower() for k in scrubbed}
    assert not any(k.lower().startswith("x-forwarded-") for k in scrubbed)
    # M-A finding 3: the inbound loopback Host must NOT be forwarded upstream
    assert "host" not in {k.lower() for k in scrubbed}
    assert scrubbed["Anthropic-Version"] == "2023-06-01"
    # M-A finding 8: the broker key itself must never survive scrubbing
    assert BROKER_KEY not in str(scrubbed.values())