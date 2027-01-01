#!/usr/bin/env python3
"""The Model-tournament 'Show latest results' line, shared by csl and the GUI (catch-up plan)."""
import json
import os
import sys
import tempfile
import time
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "bin"))
import session_picker_model as m  # noqa: E402


class TournamentResultsLine(unittest.TestCase):
    def setUp(self):
        self.home = Path(tempfile.mkdtemp())

    def test_no_logs_dir(self):
        self.assertEqual(m.tournament_results_line(self.home), "no tournament receipts yet")

    def test_newest_receipt_summarised(self):
        logs = self.home / ".claude" / "logs"
        old = logs / "tournament-20261230"; old.mkdir(parents=True)
        (old / "results.json").write_text(json.dumps({"tasks": [{"id": "a", "score": 1}]}))
        os.utime(old / "results.json", (time.time() - 100, time.time() - 100))
        new = logs / "tournament-20270101"; new.mkdir()
        (new / "results-x.json").write_text(json.dumps(
            {"tasks": [{"id": "t1", "score": 5}, {"id": "t2", "score": None}, {"id": "t3", "score": 3}],
             "suite_sha": "abcdef1234567"}))
        self.assertEqual(m.tournament_results_line(self.home),
                         "tournament-20270101: t1=5 t3=3  sha abcdef12")

    def test_unreadable_receipt(self):
        d = self.home / ".claude" / "logs" / "tournament-x"; d.mkdir(parents=True)
        (d / "results.json").write_text("{not json")
        self.assertTrue(m.tournament_results_line(self.home).startswith("unreadable receipt: "))


if __name__ == "__main__":
    unittest.main()
