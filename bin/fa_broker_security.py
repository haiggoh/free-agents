#!/usr/bin/env python3
"""Broker inbound auth and upstream header hygiene (plan 2026-12-15-increment-2-desktop-broker-PLAN, Task 1.3).

check_inbound() gates every request Desktop sends the broker: the generated broker
credential (x-api-key or Authorization: Bearer, constant-time compared), a loopback
Host, no Origin (no CORS), and a bounded body. scrub_upstream_headers() strips every
credential-bearing header before anything is forwarded, so neither the inbound key
nor the helper-sourced JoyIA key can reach a free upstream.
"""

from __future__ import annotations

import argparse
import hmac
import re
from typing import Mapping, Optional

_LOOPBACK_HOST = re.compile(r"^127\.0\.0\.1(:\d{1,5})?$")

# Dropped on the way upstream: anything that can carry a credential or a client route.
_DROP_EXACT = ("authorization", "x-api-key", "cookie", "proxy-authorization", "host")
_DROP_PREFIX = ("x-forwarded-",)


def check_inbound(
    headers: Mapping[str, str],
    broker_key: str,
    body_len: int,
    max_body: int,
    *,
    credential_verified: bool = False,
) -> Optional[tuple[int, str]]:
    """Return None when the request may proceed, else (status, reason).

    M-A finding 4: Host/Origin/body are checked BEFORE the credential, so a
    cross-origin page cannot use the status code as an auth oracle.

    credential_verified=True is for a caller that runs AFTER another layer already
    authenticated the request (the LiteLLM callback: its master_key check is a
    secrets.compare_digest at user_api_key_auth.py:1223, and clean_headers strips the key
    before any hook sees the headers). It skips ONLY the credential check.
    """
    h = {str(k).lower(): str(v) for k, v in headers.items()}
    if not _LOOPBACK_HOST.match(h.get("host", "")):
        return (421, "misdirected request: loopback host required")
    if "origin" in h:
        return (403, "cross-origin requests are not accepted")
    if body_len > max_body:
        return (413, f"body of {body_len} bytes exceeds the {max_body}-byte limit")
    if credential_verified:
        return None
    if not broker_key:
        return (401, "unauthorized")  # fail closed: an empty configured key matches an empty header
    key_ok = hmac.compare_digest(h.get("x-api-key", "").encode(), broker_key.encode())
    bearer_ok = hmac.compare_digest(h.get("authorization", "").encode(), f"Bearer {broker_key}".encode())
    if not (key_ok or bearer_ok):
        return (401, "unauthorized")
    return None


def scrub_upstream_headers(headers: Mapping[str, str]) -> dict:
    """Return headers safe to forward upstream: no credentials, no client-route headers."""
    out = {}
    for k, v in headers.items():
        low = str(k).lower()
        if low in _DROP_EXACT or low.startswith(_DROP_PREFIX):
            continue
        out[k] = v
    return out


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.parse_args(argv)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())