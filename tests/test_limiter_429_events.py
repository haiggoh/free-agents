#!/usr/bin/env python3
"""0.89.0 forensics: the throttle state file keeps no history, so 'what 429d between X and Y'
had no answer. Every note_429 now appends one JSON line to <state>.429.jsonl (both limiter
classes, both kinds), rotated to .429.jsonl.1 past 1 MB."""
import json
import os
import sys
import tempfile
import unittest
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO / "bin"))
import rate_limiter as rl  # noqa: E402

CLASSES = (rl.SlidingWindowLimiter, rl.SmoothTokenBucket)


class Clock:
    now = 1_000_000.0

    def __call__(self):
        return self.now


class Events429Tests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.clock = Clock()

    def limiter(self, cls):
        return cls(os.path.join(self.tmp.name, cls.__name__), rpm=40, clock=self.clock, cooldown=30)

    def events(self, cls):
        p = Path(os.path.join(self.tmp.name, cls.__name__ + ".429.jsonl"))
        return [json.loads(line) for line in p.read_text().splitlines()] if p.exists() else []

    def test_every_429_appends_one_event_with_when_kind_and_model(self):
        for cls in CLASSES:
            with self.subTest(cls=cls.__name__):
                b = self.limiter(cls)
                b.note_429(model="nvidia_nim/m")
                self.clock.now += 5
                b.note_429(model="nvidia_nim/m")
                ev = self.events(cls)
                self.assertEqual(len(ev), 2)
                self.assertEqual(ev[0]["model"], "nvidia_nim/m")
                self.assertIn(ev[0]["kind"], ("model_throttle", "rpm_overrun"))
                self.assertEqual(ev[1]["ts"] - ev[0]["ts"], 5)
                self.assertIn("pause", ev[0])

    def test_the_event_log_rotates_past_one_megabyte(self):
        for cls in CLASSES:
            with self.subTest(cls=cls.__name__):
                b = self.limiter(cls)
                log = Path(os.path.join(self.tmp.name, cls.__name__ + ".429.jsonl"))
                log.write_text("x" * 1_100_000)
                b.note_429(model="m")
                self.assertTrue(Path(str(log) + ".1").exists())
                self.assertEqual(len(self.events(cls)), 1)

    def test_an_unwritable_event_log_never_breaks_the_429_path(self):
        for cls in CLASSES:
            with self.subTest(cls=cls.__name__):
                b = self.limiter(cls)
                os.mkdir(os.path.join(self.tmp.name, cls.__name__ + ".429.jsonl"))  # a directory
                info = b.note_429(model="m")
                self.assertIn("pause", info)

    def test_a_lost_rotation_race_still_writes_the_event(self):
        """QC 2026-12-20: a second process finds the log already renamed (FileNotFoundError);
        the append must still run."""
        from unittest import mock
        for cls in CLASSES:
            with self.subTest(cls=cls.__name__):
                b = self.limiter(cls)
                log = Path(os.path.join(self.tmp.name, cls.__name__ + ".429.jsonl"))
                log.write_text("x" * 1_100_000)
                with mock.patch.object(rl.os, "replace", side_effect=FileNotFoundError):
                    b.note_429(model="m")
                self.assertIn('"model": "m"', log.read_text().splitlines()[-1])

    def test_any_logging_failure_never_breaks_the_429_path(self):
        from unittest import mock
        for cls in CLASSES:
            with self.subTest(cls=cls.__name__):
                b = self.limiter(cls)
                Path(os.path.join(self.tmp.name, cls.__name__ + ".429.jsonl")).write_text("seed\n")
                with mock.patch.object(rl, "EVENT_LOG_MAX_BYTES", "not-a-number"):  # TypeError, wrapper only
                    info = b.note_429(model="m")
                self.assertIn("pause", info)


if __name__ == "__main__":
    unittest.main()
