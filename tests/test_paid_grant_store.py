#!/usr/bin/env python3
"""bin/fa_paid_grant.py — the per-session paid-agent grant STORE (plan 2026-12-12 Task 1).

The grant is the barrier's exception: one session, armed by the user's verified words, bounded by a
sliding idle window and an OPTIONAL per-model call cap. Every case runs in a temp mark dir."""
import json
import multiprocessing
import os
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "bin"))
import fa_paid_grant as pg  # noqa: E402

H = 3600


def _race(mark_dir, q):
    os.environ["FA_FALLBACK_MARK_DIR"] = mark_dir
    import fa_paid_grant as g
    q.put(g.use_grant("s1", "Agent", "sonnet", now=10.0))


class Store(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self._old = os.environ.get("FA_FALLBACK_MARK_DIR")
        os.environ["FA_FALLBACK_MARK_DIR"] = self.tmp.name
        self.addCleanup(self._restore)

    def _restore(self):
        if self._old is None:
            os.environ.pop("FA_FALLBACK_MARK_DIR", None)
        else:
            os.environ["FA_FALLBACK_MARK_DIR"] = self._old

    def grant(self, models=None, sid="s1", now=0.0, **kw):
        return pg.write_grant(sid, source="chat", quote="use sonnet agents please", models=models,
                              estimate=None, now=now, **kw)

    def test_buffered_cap(self):
        self.assertEqual([pg.buffered_cap(n) for n in (1, 3, 10)], [5, 7, 20])

    def test_uncapped_any_model_allows_and_slides(self):
        self.grant()
        self.assertEqual(pg.use_grant("s1", "Agent", "opus", now=0.0)[0], "allow")
        self.assertEqual(pg.use_grant("s1", "Agent", None, now=3 * H)[0], "allow")
        self.assertEqual(pg.use_grant("s1", "Agent", "haiku", now=3 * H + 4 * H - 1)[0], "allow")
        self.assertIsNone(pg.use_grant("s1", "Agent", "haiku", now=3 * H + 8 * H))

    def test_idle_expiry_without_use(self):
        self.grant()
        self.assertIsNone(pg.use_grant("s1", "Agent", "sonnet", now=4 * H + 1))

    def test_idle_hours_override(self):
        self.grant(idle_s=60)
        self.assertIsNone(pg.use_grant("s1", "Agent", "sonnet", now=61))

    def test_per_model_cap_decrements(self):
        self.grant(models={"sonnet": 2})
        self.assertEqual(pg.use_grant("s1", "Agent", "sonnet", now=1)[0], "allow")
        self.assertEqual(pg.use_grant("s1", "Agent", "sonnet", now=2)[0], "allow")
        verdict, reason = pg.use_grant("s1", "Agent", "sonnet", now=3)
        self.assertEqual(verdict, "deny")
        self.assertIn("cap reached", reason)
        self.assertIn("re-arm", reason)

    def test_uncapped_model_entry(self):
        self.grant(models={"sonnet": None})
        for t in range(1, 30):
            self.assertEqual(pg.use_grant("s1", "Agent", "sonnet", now=t)[0], "allow")

    def test_model_filter_denies_other_model(self):
        self.grant(models={"sonnet": 3})
        self.assertEqual(pg.use_grant("s1", "Agent", "opus", now=1), ("deny", "pass model: sonnet"))
        self.assertEqual(pg.use_grant("s1", "Agent", None, now=1), ("deny", "pass model: sonnet"))
        self.assertEqual(pg.read_grant("s1", now=1)["models"], {"sonnet": 3})   # a deny spends nothing

    def test_workflow_allowed_under_filtered_grant_no_decrement(self):
        self.grant(models={"sonnet": 1})
        self.assertEqual(pg.use_grant("s1", "Workflow", None, now=1)[0], "allow")
        self.assertEqual(pg.read_grant("s1", now=1)["models"], {"sonnet": 1})

    def test_parallel_last_call_one_winner(self):
        self.grant(models={"sonnet": 1})
        ctx = multiprocessing.get_context("spawn")
        q = ctx.Queue()
        ps = [ctx.Process(target=_race, args=(self.tmp.name, q)) for _ in range(4)]
        for p in ps:
            p.start()
        for p in ps:
            p.join(30)
        verdicts = sorted(q.get(timeout=5)[0] for _ in ps)
        self.assertEqual(verdicts, ["allow", "deny", "deny", "deny"])

    def test_corrupt_or_foreign_grant_is_absent(self):
        p = self.grant()
        p.write_bytes(b"\x00not json")
        self.assertIsNone(pg.use_grant("s1", "Agent", "sonnet", now=1))
        p2 = self.grant(sid="s2")
        doc = json.loads(p2.read_text())
        doc["session_id"] = "someone-else"
        p2.write_text(json.dumps(doc))
        self.assertIsNone(pg.use_grant("s2", "Agent", "sonnet", now=1))

    def test_other_session_has_no_grant(self):
        self.grant(sid="s1")
        self.assertIsNone(pg.use_grant("s2", "Agent", "sonnet", now=1))

    def test_log_line_written(self):
        self.grant()
        pg.use_grant("s1", "Agent", "sonnet", now=1)
        log = (Path(self.tmp.name) / "grants.log").read_text()
        self.assertIn("s1", log)
        self.assertIn("Agent", log)
        self.assertIn("sonnet", log)
        self.assertIn("chat", log)

    def test_revoke_and_file_mode(self):
        p = self.grant()
        self.assertEqual(p.stat().st_mode & 0o777, 0o600)
        self.assertTrue(pg.revoke("s1"))
        self.assertIsNone(pg.read_grant("s1", now=1))
        self.assertFalse(pg.revoke("s1"))

    def test_session_id_is_sanitised(self):
        p = self.grant(sid="../evil/x")
        self.assertEqual(p.parent, Path(self.tmp.name))

    def test_workflow_use_is_logged(self):
        # QC gap 1: every granted call is logged — including Workflow, whose cap it does not spend
        self.grant(models={"sonnet": 1})
        self.assertEqual(pg.use_grant("s1", "Workflow", None, now=1)[0], "allow")
        lines = (Path(self.tmp.name) / "grants.log").read_text().splitlines()
        self.assertEqual(len(lines), 1)
        self.assertIn("tool=Workflow", lines[0])
        self.assertIn("session=s1", lines[0])
        self.assertIn("source=chat", lines[0])

    def test_log_line_fields_exact(self):
        self.grant()
        pg.use_grant("s1", "Agent", "sonnet", now=1)
        line = (Path(self.tmp.name) / "grants.log").read_text().strip()
        ts, event, fields = line.split(" ", 2)
        self.assertRegex(ts, r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}$")
        self.assertEqual(event, "use")
        self.assertEqual(dict(kv.split("=", 1) for kv in fields.split(" ")),
                         {"session": "s1", "tool": "Agent", "model": "sonnet", "source": "chat"})

    def test_denied_call_does_not_slide_window(self):
        # QC gap 2: only a GRANTED call refreshes last_used_at; a deny must not
        self.grant(models={"sonnet": None}, idle_s=100)
        self.assertEqual(pg.use_grant("s1", "Agent", "opus", now=50)[0], "deny")
        self.assertIsNone(pg.use_grant("s1", "Agent", "sonnet", now=101),
                          "last_used_at stayed 0 (deny at 50 must not slide): 101-0 > 100")

    def test_quote_stored_verbatim(self):
        # QC gap 7: the grant file carries the user's exact words — never a paraphrase
        self.grant()
        self.assertEqual(pg.read_grant("s1", now=1)["quote"], "use sonnet agents please")

    def test_buffered_cap_has_no_hard_maximum(self):
        # QC gap 10: "no hard maximums" — big estimates are buffered, not clamped or refused
        self.assertEqual(pg.buffered_cap(1000), 2000)
        self.assertEqual(pg.buffered_cap(10**6), 2 * 10**6)

    def test_workflow_unbounded_under_cap_is_pinned(self):
        # documented shortcut: a capped grant does not bound Workflow fan-out — pin the behaviour
        self.grant(models={"sonnet": 1})
        for t in range(1, 21):
            self.assertEqual(pg.use_grant("s1", "Workflow", None, now=t)[0], "allow")
        self.assertEqual(pg.read_grant("s1", now=21)["models"], {"sonnet": 1})


if __name__ == "__main__":
    unittest.main()
