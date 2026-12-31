#!/usr/bin/env python3
"""Task 5 Step 5 — invariant 1 delivery proof: NO provider bucket grants more than its
rpm in any 60 s window ACROSS PROCESSES. Two real proxies share one sandbox limiter
state; 12 concurrent requests against rpm=6 must never produce more than 6 GRANTS in
any 60 s window, read from the limiter's own state file.

0.92.1: the assertion moved from the fake's hit timestamps to the limiter's grant
stamps. A hit lags its grant by the proxy's forward latency — sub-second on a quiet
box, unbounded on a loaded one (measured in the 0.92.1 ship gate: proxies ready in
376 s, 7 legal-grant hits inside one 59 s hit-anchored window; same flake class killed
the 0.87.2 ship as "10 <= 6"). Grant stamps carry no such lag, but the state file keeps
only a rolling 60 s of them (pruned and rewritten on every acquire), so the test POLLS
it during the run and merges what it sees: each stamp survives on disk >=60 s after its
grant, so a 1 s poll observes every grant before eviction. The stamp count is
cross-footed against the fake's independent hit count, so neither an under-booking
limiter nor a missed capture passes silently.
"""
import json
import threading
import time
import unittest
from pathlib import Path

RPM = 6
N_REQUESTS = 12
STATE_POLL_S = 1.0
WINDOW_S = 60.0

LIMITS_DOC = {
    "schema_version": 1, "session_min_context": 262145, "large_context_threshold": 262144,
    "providers": {
        "nvidia": {"rpm": RPM, "tpm": None, "rpd": None, "rpw": None, "tpd": None,
                   "dispatch_only": False, "reserves_on_request": False,
                   "measured_at": "2026-11-22", "source": "test override (FA_PROVIDER_LIMITS)"},
    },
    "models": {},
}


def stamp_key(s) -> tuple:
    """rate_limiter's stamp: {"t": ts, "o": owner}, or a bare float (pre-0.50.1 legacy)."""
    if isinstance(s, dict):
        try:
            t = float(s.get("t", 0.0))
        except (TypeError, ValueError):
            t = 0.0
        return (round(t, 6), str(s.get("o", "")))
    try:
        return (round(float(s), 6), "")
    except (TypeError, ValueError):
        return (0.0, "")


def max_in_window(ts, window=WINDOW_S):
    """Largest count of stamps in any `window`-long span anchored at a stamp."""
    ts = sorted(ts)
    if not ts:
        return 0
    return max(sum(1 for u in ts if t0 <= u < t0 + window) for t0 in ts)


class StampWindowMath(unittest.TestCase):
    """Teeth of the sliding-window assertion, no rig needed: a legal 6+6 two-burst
    pattern must pass, a 7-in-one-window overspend must trip it."""

    def test_legal_two_bursts_pass(self):
        t0 = time.time()
        ts = [t0 + i * 0.1 for i in range(6)] + [t0 + 60.5 + i * 0.1 for i in range(6)]
        self.assertLessEqual(max_in_window(ts), RPM)

    def test_seven_in_one_window_trips(self):
        t0 = time.time()
        with self.assertRaises(AssertionError):
            assert max_in_window([t0 + i * 0.1 for i in range(7)]) <= RPM

    def test_half_open_boundary_is_pinned(self):
        t0 = 1000.0
        # 6 stamps at t0, a 7th EXACTLY one window later: outside [t0, t0+60), so 6.
        self.assertEqual(max_in_window([t0] * 6 + [t0 + 60.0]), 6)
        # A 7th a hair INSIDE the window must be counted: 7.
        self.assertEqual(max_in_window([t0] * 6 + [t0 + 59.999999]), 7)

    def test_stamp_key_normalizes_both_shapes(self):
        self.assertEqual(stamp_key({"t": 5.0, "o": "p1"}), (5.0, "p1"))
        self.assertEqual(stamp_key(5.0), (5.0, ""))
        self.assertEqual(stamp_key("junk"), (0.0, ""))


def _read_state_files(shared: Path, out: set) -> None:
    """Merge grant stamps from every limiter state file under `shared` into `out`. The
    nvidia throttle state is `<shared>/state`; provider buckets live at
    `<shared>/limiter/*.state` — watching both (re-globbed every round: bucket files are
    created on first acquire) keeps the capture honest about which limiter the hooks
    engaged. A torn read (the writer rewrites under flock) skips that file; the next
    round re-reads it."""
    paths = [shared / "state", *sorted((shared / "limiter").glob("*.state"))]
    for p in paths:
        try:
            data = json.loads(p.read_text())
        except (OSError, ValueError):
            continue
        for s in data.get("stamps", []):
            key = stamp_key(s)
            if key[0] > 0:
                out.add(key)


def _poll_stamps(shared: Path, stop: threading.Event, out: set) -> None:
    """Poll `_read_state_files` every STATE_POLL_S until `stop`, then sweep once more:
    the final grant batch lands between the last in-loop poll and stop.set() — without
    the post-loop sweep it is lost whenever that window is shorter than one poll."""
    while not stop.wait(STATE_POLL_S):
        _read_state_files(shared, out)
    _read_state_files(shared, out)


def test_rpm_never_exceeded_across_two_proxies(fake_upstream, live_proxy, anthropic_stream,
                                               two_tier_config, tmp_path):
    fake = fake_upstream("ok")
    limits = tmp_path / "limits.json"
    limits.write_text(json.dumps(LIMITS_DOC))
    shared = tmp_path / "shared"
    env = {"FA_PROVIDER_LIMITS": str(limits),
           "LA_NVIDIA_THROTTLE_STATE": str(shared / "state"),
           "FA_LIMITER_DIR": str(shared / "limiter")}
    p1 = live_proxy(two_tier_config(fake.port, None, hooks=True), env=env)
    p2 = live_proxy(two_tier_config(fake.port, None, hooks=True), env=env)
    stamps: set = set()
    stop = threading.Event()
    poller = threading.Thread(target=_poll_stamps, args=(shared, stop, stamps), daemon=True)
    poller.start()
    try:
        statuses = [None] * N_REQUESTS          # assigned by index: no shared append
        barrier = threading.Barrier(N_REQUESTS)

        def call(i, port):
            barrier.wait(timeout=60)            # release all 12 together: a starved
            status, _, _ = anthropic_stream(port, timeout=300)  # client must not space
            statuses[i] = status                # the grants FOR the limiter

        threads = [threading.Thread(target=call, args=(i, p1.port if i % 2 == 0 else p2.port,))
                   for i in range(N_REQUESTS)]
        for t in threads:
            t.start()
        for t in threads:
            t.join(300)
        assert not any(t.is_alive() for t in threads), "a request never completed"
        assert all(s == 200 for s in statuses), statuses
        hits = fake.hits()
        assert len(hits) == N_REQUESTS, hits
    finally:
        stop.set()
        poller.join(3)
        p1.stop()
        p2.stop()
    grant_ts = sorted(t for t, _ in stamps)
    assert len(grant_ts) == N_REQUESTS, (
        f"the limiter's state recorded {len(grant_ts)} grant stamps for {N_REQUESTS} "
        f"hits — a limiter that under-books its grants, or a capture that missed them "
        f"(state files under {shared})")
    worst = max_in_window(grant_ts)
    assert worst <= RPM, \
        f"{worst} grants in one 60 s window (rpm={RPM}): {grant_ts}"
