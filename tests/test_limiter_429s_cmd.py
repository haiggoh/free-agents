#!/usr/bin/env python3
"""`rate_limiter.py 429s`: the recent upstream-429 timeline with which proxy (port + plugin
version) drew each one. Replaces a hand-run recipe: owner pid -> listening port -> the
version in that port's proxy log head. Fakes only; no live proxy, no lsof."""
import contextlib
import io
import json
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

REPO = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO / "bin"))
import rate_limiter as rl  # noqa: E402


def ev(ts, n, pause, owner, model="z-ai/glm-5.3-flash"):
    return {"ts": ts, "kind": "model_throttle", "model": model, "pause": pause,
            "in_window": 4, "consecutive_429s": n, "owner": owner}


class Recent429sTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        d = Path(self.tmp.name)
        self.log = d / "state.429.jsonl"
        self.rundir = d / "run"
        self.rundir.mkdir()
        for port, head in (("4150", "x /cache/free-agents/0.99.1/install/y\n"),
                           ("4168", "x /cache/free-agents/0.105.0/install/y\n")):
            (self.rundir / f"proxy-{port}.yaml").write_text("model_list: []\n")
            (self.rundir / f"proxy-{port}.log").write_text(head)
        rows = [ev(1000.0, 1, 10, "pid-11"), ev(1500.0, 2, 15, "pid-22"),
                ev(1500.5, 3, 22, "pid-22"), ev(1600.0, 4, 34, "pid-99")]
        self.log.write_text("garbage line\n" + "".join(json.dumps(r) + "\n" for r in rows))
        self.listen = {"4150": ["11"], "4168": ["22"]}.get

    def rows(self, n=50):
        return rl.recent_429s(self.log, n, self.rundir, listen=lambda p: self.listen(p, []))

    def test_maps_owner_to_port_and_version(self):
        r = self.rows()
        self.assertEqual([(x["port"], x["version"]) for x in r],
                         [("4150", "0.99.1"), ("4168", "0.105.0"), ("4168", "0.105.0"),
                          ("gone", "")])

    def test_gap_and_burst(self):
        r = self.rows()
        self.assertEqual([x["gap"] for x in r], [None, 500.0, 0.5, 99.5])
        self.assertEqual([x["burst"] for x in r], [False, False, True, False],
                         "a 429 within 2 s of the previous one is a burst")

    def test_last_n_and_garbage_skipped(self):
        r = self.rows(n=2)
        self.assertEqual([x["n"] for x in r], [3, 4])
        self.assertEqual(r[0]["gap"], 0.5, "gap is measured against the event before, even outside the tail")

    def test_missing_log_is_empty_not_error(self):
        self.assertEqual(rl.recent_429s(self.log.with_name("nope"), 5, self.rundir,
                                        listen=lambda p: []), [])

    def test_cli_prints_table_and_json(self):
        with mock.patch.object(rl, "recent_429s", return_value=self.rows()) as fake, \
                mock.patch.object(rl, "get_limiter", return_value=mock.Mock(path=self.log)):
            out = io.StringIO()
            with contextlib.redirect_stdout(out):
                self.assertEqual(rl.main(["429s", "-n", "3"]), 0)
            self.assertEqual(fake.call_args.args[1], 3)
            self.assertIn("4168", out.getvalue())
            self.assertIn("0.99.1", out.getvalue())
            out = io.StringIO()
            with contextlib.redirect_stdout(out):
                self.assertEqual(rl.main(["429s", "--json"]), 0)
            self.assertEqual(len(json.loads(out.getvalue())), 4)

    def test_help_lists_subcommand(self):
        out = io.StringIO()
        with contextlib.redirect_stdout(out), self.assertRaises(SystemExit):
            rl.main(["--help"])
        self.assertIn("429s", out.getvalue())


if __name__ == "__main__":
    unittest.main()
