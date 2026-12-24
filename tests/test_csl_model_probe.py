#!/usr/bin/env python3
"""tests/test_csl_model_probe.py — R5 Task 1: the unreachable-model probe engine.

Contract (waypoint free-agents-detect-listed-but, user design 2026-11-24):
- 16-token probe, deadline measured FROM PROVIDER SEND (queued/cooldown time never counts).
- limiter gate refuses the send -> "unknown" (never "unreachable"), send not attempted.
- provider answers 200 -> "reachable"; provider silent past the deadline -> "unreachable";
  429/other send failures -> "unknown".
- marks live under the R1-A config dir, carry a TTL, and EXPIRE (dropped on load past TTL) —
  a still-listed model is "temporarily" unreachable, never "retired".
"""
import importlib.util
import json
import sys
import tempfile
import time
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "bin"))
spec = importlib.util.spec_from_file_location("csl_model_probe", ROOT / "bin" / "csl-model-probe.py")
probe = importlib.util.module_from_spec(spec)
sys.modules["csl_model_probe"] = probe
spec.loader.exec_module(probe)


class FakeClock:
    def __init__(self, now=1000.0):
        self.now = now

    def monotonic(self):
        return self.now


class ProbeTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.clock = FakeClock()

    def _probe(self, send, gate=lambda: True, deadline_s=20.0):
        return probe.probe_alias("nvidia-glm53", send=send, gate=gate,
                                 deadline_s=deadline_s, clock=self.clock.monotonic)

    def test_reachable_when_provider_answers(self):
        r = self._probe(send=lambda: ("200", b"ok"))
        self.assertEqual(r["state"], "reachable")

    def test_unreachable_when_provider_silent_past_deadline(self):
        def send():
            self.clock.now += 25.0          # provider never answers within the deadline
            raise TimeoutError("no answer")
        r = self._probe(send=send, deadline_s=20.0)
        self.assertEqual(r["state"], "unreachable")

    def test_unknown_when_limiter_gate_refuses_and_send_not_attempted(self):
        calls = []
        r = self._probe(send=lambda: calls.append(1) or ("200", b""), gate=lambda: False)
        self.assertEqual(r["state"], "unknown")
        self.assertEqual(calls, [], "a probe that could not be sent must not send")

    def test_unknown_on_429(self):
        r = self._probe(send=lambda: ("429", b""))
        self.assertEqual(r["state"], "unknown")

    def test_queued_time_never_counts_against_the_deadline(self):
        # the gate "waits" 25 s in the queue (fake clock — LONGER than the 20 s deadline),
        # then allows; the deadline must start at the send, so the probe still reads reachable
        def gate():
            self.clock.now += 25.0
            return True
        r = self._probe(send=lambda: ("200", b"ok"), gate=gate, deadline_s=20.0)
        self.assertEqual(r["state"], "reachable")

    def test_marks_round_trip_and_expire(self):
        cfg = Path(self.tmp.name)
        probe.save_mark(cfg, "nvidia-glm53", "unreachable", ttl_s=900.0, now=self.clock.now)
        marks = probe.load_marks(cfg, now=self.clock.now)
        self.assertIn("nvidia-glm53", marks)
        self.assertEqual(marks["nvidia-glm53"]["state"], "unreachable")
        later = probe.load_marks(cfg, now=self.clock.now + 901.0)
        self.assertNotIn("nvidia-glm53", later, "an expired mark must be dropped, never persisted")

    def test_marks_live_under_the_config_dir(self):
        cfg = Path(self.tmp.name)
        probe.save_mark(cfg, "a", "reachable", ttl_s=60.0, now=0.0)
        f = cfg / probe.MARKS_NAME
        self.assertTrue(f.exists())
        doc = json.loads(f.read_text())
        self.assertEqual(doc["a"]["state"], "reachable")


class DeleteMarkTests(unittest.TestCase):
    """R5 deeper half: a recovered model's mark must be REMOVABLE (the re-check key drops
    it) — the module shipped without any way to delete, so a recovered model stayed greyed
    until its TTL ran out."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.cfg = Path(self.tmp.name)

    def test_delete_mark_removes_only_its_alias(self):
        probe.save_mark(self.cfg, "a1", "unreachable", ttl_s=900.0, now=1000.0)
        probe.save_mark(self.cfg, "a2", "unreachable", ttl_s=900.0, now=1000.0)
        probe.delete_mark(self.cfg, "a1")
        marks = probe.load_marks(self.cfg, now=1000.0)
        self.assertNotIn("a1", marks)
        self.assertIn("a2", marks, "deleting one alias must not touch the others")

    def test_delete_mark_on_missing_alias_is_a_noop(self):
        probe.delete_mark(self.cfg, "never-marked")   # must not raise, must not create a file
        self.assertFalse((self.cfg / probe.MARKS_NAME).exists())


class SweepTests(unittest.TestCase):
    """R5 Task 3: the background sweeper — probes ONLY listed-but-unmarked models, one in
    flight per provider (sequential here), saves each result; an expired mark reads as
    unmarked, so the sweep re-probes it; a gate-refused probe saves "unknown", never
    "unreachable"."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.cfg = Path(self.tmp.name)
        self.clock = FakeClock()
        self.sent = []
        self.gated = []

    def _agents(self):
        return [("a1", "prov-x", "m1"), ("a2", "prov-x", "m2"), ("b1", "prov-y", "m3")]

    def _sweep(self, agents=None, gate=None):
        return probe.sweep(agents or self._agents(), cfg=self.cfg,
                           send_for=lambda p, m: self.sent.append((p, m)) or ("200", b"ok"),
                           gate=(lambda p: self.gated.append(p) or True) if gate is None else gate,
                           clock=self.clock.monotonic, epoch=self.clock.monotonic)

    def test_sweep_probes_only_unmarked_and_saves(self):
        probe.save_mark(self.cfg, "a1", "unreachable", ttl_s=900.0, now=self.clock.now)
        self._sweep()
        self.assertEqual(sorted(self.sent), [("prov-x", "m2"), ("prov-y", "m3")],
                         "a marked model must not be re-probed by the sweep")
        marks = probe.load_marks(self.cfg, now=self.clock.now)
        self.assertEqual(marks["a2"]["state"], "reachable")
        self.assertEqual(marks["b1"]["state"], "reachable")

    def test_sweep_reprobes_an_expired_mark(self):
        probe.save_mark(self.cfg, "a1", "unreachable", ttl_s=900.0, now=self.clock.now)
        self.clock.now += 901.0                     # past the TTL: the mark reads as gone
        self._sweep()
        self.assertIn(("prov-x", "m1"), self.sent, "an expired mark must be re-probed")

    def test_sweep_gate_refused_saves_unknown(self):
        self._sweep(gate=lambda p: False)
        marks = probe.load_marks(self.cfg, now=self.clock.now)
        self.assertEqual(marks["a1"]["state"], "unknown",
                         "a probe that could not be sent is unknown, never unreachable")

    def test_sweep_consults_the_gate_once_per_probe(self):
        self._sweep()
        self.assertEqual(sorted(self.gated), ["prov-x", "prov-x", "prov-y"],
                         "bucket accounting: one gate check per probe, per provider")


class ExpiredAliasTests(unittest.TestCase):
    def test_expired_aliases_lists_only_past_ttl(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        cfg = Path(tmp.name)
        probe.save_mark(cfg, "fresh", "unreachable", ttl_s=900.0, now=1000.0)
        probe.save_mark(cfg, "stale", "unreachable", ttl_s=10.0, now=1000.0)
        self.assertEqual(probe.expired_aliases(cfg, now=1005.0), [])
        self.assertEqual(probe.expired_aliases(cfg, now=1011.0), ["stale"])


class ReviewFindingsTests(unittest.TestCase):
    """The cross-family review (Gemini 3.8 Flash, 2026-12-22) found two clock/exception
    domain bugs the self-consistent fake clocks could not see. Each test here fails on
    the pre-fix code."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.cfg = Path(self.tmp.name)

    def test_sweep_marks_read_back_with_real_epoch_expiry(self):
        # sweep's clock default was monotonic; load_marks expires against time.time().
        # With REAL clocks everywhere, a just-swept mark must still be alive on load.
        probe.sweep([("a1", "prov-x", "m1")], cfg=self.cfg,
                    send_for=lambda p, m: ("200", b"ok"))
        marks = probe.load_marks(self.cfg)          # default now=time.time()
        self.assertIn("a1", marks,
                      "a fresh swept mark must survive an epoch-based expiry check")

    def test_urlopen_wrapped_timeout_is_unreachable(self):
        # urllib raises URLError(reason=socket.timeout) for a silent provider; the
        # classify must look INSIDE the wrapper, not only at the exception itself.
        import urllib.error
        exc = urllib.error.URLError(TimeoutError("timed out"))
        self.assertEqual(probe.classify_send(None, exc), "unreachable")

    def test_sweep_never_probes_the_same_alias_twice(self):
        seen = []
        probe.sweep([("a1", "prov-x", "m1"), ("a1", "prov-x", "m1")], cfg=self.cfg,
                    send_for=lambda p, m: seen.append(1) or ("200", b"ok"))
        self.assertEqual(len(seen), 1, "a fresh mark must dedupe within one sweep")


class Review2FindingsTests(unittest.TestCase):
    """The GLM 5.3 pre-release re-review (N-2b): F2 concurrency, F4 the 3.9 timeout
    alias, F6 the per-call priority lane."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.cfg = Path(self.tmp.name)

    def test_socket_timeout_is_unreachable_on_the_39_floor(self):
        # socket.timeout is NOT TimeoutError before 3.10 (this plugin's floor is 3.9):
        # a real urlopen timeout arrives as socket.timeout and must read unreachable.
        import socket
        self.assertEqual(probe.classify_send(None, socket.timeout("timed out")),
                         "unreachable")

    def test_concurrent_save_and_delete_do_not_lose_updates(self):
        # Reviewer recipe: a saver and a deleter race on the marks file; the deletion
        # must not be resurrected by a stale snapshot, and neither write may be lost.
        import threading
        probe.save_mark(self.cfg, "a2", "unreachable", ttl_s=900.0, now=1000.0)
        def saver():
            for i in range(60):
                probe.save_mark(self.cfg, "a1", "unreachable", ttl_s=900.0, now=1000.0 + i)
        def deleter():
            for i in range(60):
                probe.delete_mark(self.cfg, "a2")
        t1, t2 = threading.Thread(target=saver), threading.Thread(target=deleter)
        t1.start(); t2.start(); t1.join(); t2.join()
        doc = json.loads((self.cfg / probe.MARKS_NAME).read_text())
        self.assertIn("a1", doc, "the saver's last write must not be lost")
        self.assertNotIn("a2", doc, "a deletion must not be resurrected by a stale snapshot")

    def test_sweep_requests_the_priority_lane_per_call(self):
        seen = {}
        real_gate = probe.limiter_gate
        probe.limiter_gate = lambda p, **k: seen.setdefault("kwargs", k) or True
        try:
            probe.sweep([("a1", "prov-x", "m1")], cfg=self.cfg, priority=True,
                        send_for=lambda p, m: ("200", b"ok"))
        finally:
            probe.limiter_gate = real_gate
        self.assertEqual(seen["kwargs"].get("priority"), True,
                         "the sweep must request HIGH priority per call, not via the env")


if __name__ == "__main__":
    unittest.main()
