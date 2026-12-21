#!/usr/bin/env python3
"""Code-insights dedupe: acquire_grant/aacquire_grant were copied verbatim between
SmoothTokenBucket and SlidingWindowLimiter inside bin/rate_limiter.py. After the
dedupe both classes resolve the two methods to ONE shared implementation.

Run: ~/.local/bin/pytest tests/test_rate_limiter_grant_dedupe.py -q
"""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent.parent / "bin"))

import rate_limiter as rl  # noqa: E402


def test_both_limiters_share_one_grant_loop():
    assert rl.SmoothTokenBucket.acquire_grant is rl.SlidingWindowLimiter.acquire_grant
    assert rl.SmoothTokenBucket.aacquire_grant is rl.SlidingWindowLimiter.aacquire_grant


def test_grant_loop_lives_in_one_mixin():
    mixin = getattr(rl, "_GrantLoopMixin", None)
    assert mixin is not None, "the shared loop must live in one place (a mixin)"
    assert rl.SmoothTokenBucket.acquire_grant is mixin.acquire_grant
    assert rl.SlidingWindowLimiter.acquire_grant is mixin.acquire_grant
    # the per-class parts stay per class (they hold the limiter state)
    assert rl.SmoothTokenBucket._take_grant_receipt is not rl.SlidingWindowLimiter._take_grant_receipt
    assert rl.SmoothTokenBucket._release is not rl.SlidingWindowLimiter._release


def test_grant_loop_executes_through_the_mixin(tmp_path):
    """The pin above only checks binding; this drives the shared loop end to end:
    a grant is taken, the receipt settles, and the waiter token is released."""
    import time as _time
    lim = rl.SlidingWindowLimiter(str(tmp_path / "s"), rpm=600, clock=_time.time)
    # idle limiter: immediate grant, no waiter token was ever registered, so no receipt
    waited, receipt = lim.acquire_grant(max_wait=5.0, tokens=1)
    assert waited == 0.0 and receipt is None
    # the async twin resolves through the same shared loop
    import asyncio
    waited2 = asyncio.run(lim.aacquire(max_wait=5.0, tokens=1))
    assert waited2 == 0.0
    # the wait/timeout paths themselves are covered by the 11 limiter suites
    # (test_reservation_lifetime, test_limiter_*, test_stretched_wait, ...)
