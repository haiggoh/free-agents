#!/usr/bin/env python3
"""Half-open probe for an expired per-model cooldown (fa-limiter-shared-cooldown-strands).

Measured 2026-12-23 (.nvidia_throttle_state.429.jsonl): the GLM entry's n climbed 1->13 in
cycles of about 2 h, with one upstream 429 landing right as each cooldown EXPIRED. Proxies that
honor the cooldown fail over, so they never send the model and never produce the success that
clears it. At expiry they all fire at once, the stampede draws a 429, and n escalates to the
900 s cap. Fix: once the cooldown has expired, model_gate() lets exactly ONE caller probe; the
rest keep failing over until the probe's 200 clears the entry or its 429 re-arms it.
"""
import asyncio
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

REPO = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO / "bin"))
import rate_limiter as rl  # noqa: E402

CLASSES = (rl.SlidingWindowLimiter, rl.SmoothTokenBucket)
M = "nvidia_nim/z-ai/glm-5.3-flash"


class FakeClock:
    def __init__(self, now=1_000_000.0):
        self.now = now

    def __call__(self):
        return self.now


class ProbeGateTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.clock = FakeClock()

    def pair(self, cls):
        """Two proxies sharing one state file."""
        p = os.path.join(self.tmp.name, cls.__name__)
        return (cls(p, rpm=40, clock=self.clock, cooldown=10),
                cls(p, rpm=40, clock=self.clock, cooldown=10))

    def expire(self, b):
        self.clock.now += b.model_cooling(M) + 0.1

    def test_only_one_probe_after_expiry(self):
        for cls in CLASSES:
            with self.subTest(cls=cls.__name__):
                a, b = self.pair(cls)
                a.note_429(model=M)
                self.assertGreater(a.model_gate(M), 0.0, "still cooling: no probe")
                self.expire(a)
                self.assertEqual(a.model_gate(M), 0.0, "first caller after expiry probes")
                self.assertGreater(b.model_gate(M), 0.0, "a second proxy must not stampede")
                self.assertEqual(a.try_acquire(model=M), 0.0, "the probe itself gets a token")

    def test_a_model_that_never_cooled_is_never_probe_claimed(self):
        """Review 2026-12-28 #1: a model with NO cooldown entry is healthy. The gate used to claim a
        probe slot for it anyway, so a second proxy on the same healthy model failed over for up to
        PROBE_TTL (la_proxy_hooks asks the gate on every chained request)."""
        for cls in CLASSES:
            with self.subTest(cls=cls.__name__):
                a, b = self.pair(cls)
                self.assertEqual(a.model_gate(M), 0.0)
                self.assertEqual(b.model_gate(M), 0.0, "a healthy model must not make the 2nd proxy fail over")
                self.assertEqual(a.model_gate(M), 0.0)

    def test_after_the_probe_succeeds_nobody_is_held_back(self):
        for cls in CLASSES:
            with self.subTest(cls=cls.__name__):
                a, b = self.pair(cls)
                a.note_429(model=M)
                self.expire(a)
                self.assertEqual(a.model_gate(M), 0.0, "a probes")
                a.note_success(model=M)
                self.assertEqual(b.model_gate(M), 0.0, "cleared: b goes straight through")
                self.assertEqual(a.model_gate(M), 0.0)
                self.assertEqual(b.model_gate(M), 0.0, "and keeps going through: no fresh claim")

    def test_colliding_claimer_ids_cannot_both_hold_probe(self):
        """Two proxies whose probe-claimer ids collide (e.g. same pid across
        processes) must not both believe they hold the probe slot; the second
        caller keeps failing over. id(self) alone is only unique within one
        process, so the claimer id folds in os.getpid()."""
        for cls in CLASSES:
            with self.subTest(cls=cls.__name__):
                a, b = self.pair(cls)
                a.note_429(model=M)
                self.expire(a)
                # Cross-process collision: same pid for both instances.
                with mock.patch.object(os, "getpid", return_value=424242):
                    self.assertEqual(a.model_gate(M), 0.0, "first caller after expiry probes")
                    self.assertGreater(b.model_gate(M), 0.0,
                                       "colliding claimer id must not both hold probe")

    def test_same_address_in_two_processes_cannot_both_hold_probe(self):
        """Review 2026-12-28 #6: id(self) is an address, so two PROCESSES can hold limiters at the
        same id; the claimer must fold in the pid for both classes (SlidingWindow used bare id)."""
        for cls in CLASSES:
            with self.subTest(cls=cls.__name__):
                a, b = self.pair(cls)
                a.note_429(model=M)
                self.expire(a)
                with mock.patch.object(rl, "id", create=True, side_effect=lambda o: 7):
                    with mock.patch.object(os, "getpid", return_value=1001):
                        self.assertEqual(a.model_gate(M), 0.0, "process 1001 claims the probe")
                    with mock.patch.object(os, "getpid", return_value=1002):
                        self.assertGreater(b.model_gate(M), 0.0, "process 1002, same address: fails over")

    def test_probe_success_clears_for_everyone(self):
        for cls in CLASSES:
            with self.subTest(cls=cls.__name__):
                a, b = self.pair(cls)
                a.note_429(model=M)
                self.expire(a)
                a.model_gate(M)
                a.note_success(M)
                self.assertEqual(b.model_gate(M), 0.0)
                self.assertEqual(b.model_gate(M), 0.0, "cleared, not a new probe slot")

    def test_probe_429_rearms_and_next_expiry_probes_again(self):
        for cls in CLASSES:
            with self.subTest(cls=cls.__name__):
                a, b = self.pair(cls)
                a.note_429(model=M)
                self.expire(a)
                a.model_gate(M)
                a.note_429(model=M)                    # the probe drew a real 429
                self.assertGreater(b.model_gate(M), 0.0)
                self.expire(a)
                self.assertEqual(b.model_gate(M), 0.0, "re-arm must release the old probe claim")

    def test_lost_probe_frees_the_slot_after_ttl(self):
        for cls in CLASSES:
            with self.subTest(cls=cls.__name__):
                a, b = self.pair(cls)
                a.note_429(model=M)
                self.expire(a)
                a.model_gate(M)                        # probe never reports back
                self.clock.now += rl.PROBE_TTL + 0.1
                self.assertEqual(b.model_gate(M), 0.0)

    def test_second_429_while_cooling_does_not_escalate(self):
        # 33b1b53b post-ship review (2026-12-25): requests already in flight when a
        # cooldown arms come back 429 while now < until; each bumped n and extended
        # the pause, so one throttle event cost 2-3 backoff steps (measured n12->13
        # within 0 s). A 429 that lands while the model is ALREADY cooling must not
        # increment n nor extend the cooldown; at expiry (now >= until) the probe
        # 429 must still increment.
        for cls in CLASSES:
            with self.subTest(cls=cls.__name__):
                a, b = self.pair(cls)
                first = a.note_429(model=M)
                self.assertEqual(first["consecutive_429s"], 1)
                straggler = a.note_429(model=M)          # same tick: an in-flight straggler
                self.assertEqual(straggler["consecutive_429s"], 1,
                                 "in-flight 429 must not bump n")
                self.assertAlmostEqual(a.model_cooling(M), 10.0,
                                       "cooldown must not extend")
                self.assertAlmostEqual(straggler["pause"], 10.0,
                                       "pause reports the remaining wait")
                self.expire(a)
                probe = a.note_429(model=M)              # real 429 at expiry still increments
                self.assertEqual(probe["consecutive_429s"], 2)

    def test_model_cooling_stays_a_pure_read(self):
        for cls in CLASSES:
            with self.subTest(cls=cls.__name__):
                a, b = self.pair(cls)
                a.note_429(model=M)
                self.expire(a)
                self.assertEqual(a.model_cooling(M), 0.0)
                self.assertEqual(b.model_gate(M), 0.0, "model_cooling must not claim the probe")


try:
    import litellm  # noqa: F401
    HAVE_LITELLM = True
except Exception:
    HAVE_LITELLM = False


@unittest.skipUnless(HAVE_LITELLM, "needs litellm")
class HookProbeTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        env = {"LA_NVIDIA_THROTTLE_STATE": os.path.join(self.tmp.name, "st"),
               "LA_PROXY_FALLBACK_NAMES": "la-fallback-1",
               "LA_PROXY_HOOKS_RATE_LIMIT": "1"}
        p = mock.patch.dict(os.environ, env)
        p.start()
        self.addCleanup(p.stop)
        import la_proxy_hooks
        self.mod = la_proxy_hooks
        self.clock = FakeClock()
        self.hooks = [la_proxy_hooks.LAProxyHooks() for _ in range(2)]
        for h in self.hooks:
            h._bucket = rl.SlidingWindowLimiter(env["LA_NVIDIA_THROTTLE_STATE"], rpm=40,
                                                clock=self.clock, cooldown=10)

    def call(self, h, call_type=None):
        import contextlib
        import io
        with contextlib.redirect_stderr(io.StringIO()):
            return asyncio.run(h.async_pre_call_deployment_hook({"model": M}, call_type))

    def test_second_proxy_fails_over_while_first_probes(self):
        import litellm
        a, b = self.hooks
        a._bucket.note_429(model=M)
        self.clock.now += a._bucket.model_cooling(M) + 0.1
        self.call(a)                                    # the probe goes upstream
        with self.assertRaises(litellm.RateLimitError) as cm:
            self.call(b)
        self.assertTrue(getattr(cm.exception, "la_self_raised", False))

    def test_anthropic_outer_layer_does_not_steal_the_probe(self):
        # one /v1/messages request runs the hook twice: the outer anthropic_messages
        # layer, then the inner acompletion that goes upstream. Only the inner claims.
        a, _ = self.hooks
        a._bucket.note_429(model=M)
        self.clock.now += a._bucket.model_cooling(M) + 0.1
        self.call(a, call_type="anthropic_messages")
        self.call(a)                                    # must not raise


if __name__ == "__main__":
    unittest.main()
