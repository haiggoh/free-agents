"""Review 2026-12-28 #3 (peer 5972c2b3, Gemini 4 Hydrogen; reproduced by running): four ways the
paid-agent provenance check could GRANT on words that are not a request. Stripping can only ever
remove a negation, so it must only remove what the harness injected; every doubt must refuse."""
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import test_paid_grant_provenance as base  # noqa: E402
from test_paid_grant_provenance import pg, user_blocks, user_str  # noqa: E402

Q = "use sonnet agents"


class Review1228(unittest.TestCase):
    setUp, _restore, transcript = base.Provenance.setUp, base.Provenance._restore, base.Provenance.transcript  # fixtures only
    def test_nested_harness_tags_do_not_eat_the_users_negation(self):
        msg = ("don't do this <system-reminder>outer <system-reminder>inner</system-reminder> note"
               "</system-reminder> use sonnet agents")
        self.assertIn("don't", pg._strip(msg))
        self.assertIsNotNone(pg.check_quote(Q, self.transcript([user_str(msg)])))

    def test_the_users_own_tags_are_kept(self):
        msg = "use sonnet agents (<note>never do this</note>)"
        self.assertIn("never", pg._strip(msg))
        self.assertIsNotNone(pg.check_quote(Q, self.transcript([user_str(msg)])))

    def test_more_negations_refuse(self):
        for msg in ("paid agents are disabled now, use sonnet agents later maybe",
                    "I cancelled that: use sonnet agents was wrong",
                    "avoiding cost, so no — use sonnet agents only if asked",
                    "we stopped using sonnet agents last week",
                    "keep paid agents off, use sonnet agents never"):
            with self.subTest(msg=msg):
                q = "use sonnet agents" if "use sonnet agents" in msg else "using sonnet agents"
                self.assertIsNotNone(pg.check_quote(q, self.transcript([user_str(msg)])), msg)

    def test_a_question_is_not_a_request(self):
        msg = "why did it use sonnet agents?"
        self.assertIsNotNone(pg.check_quote("why did it use sonnet agents?", self.transcript([user_str(msg)])))
        self.assertIsNotNone(pg.check_quote("it use sonnet agents", self.transcript([user_str(msg)])))

    def test_a_later_revocation_wins(self):
        t = self.transcript([user_str("please use sonnet agents for the review"),
                             user_str("actually stop, no more sonnet agents")])
        self.assertIsNotNone(pg.check_quote("please use sonnet agents for the review", t))

    def test_a_clean_request_still_passes(self):
        t = self.transcript([user_blocks("<system-reminder>noise <system-reminder>x</system-reminder> y"
                                         "</system-reminder>", "please use sonnet agents for the review")])
        self.assertIsNone(pg.check_quote("please use sonnet agents for the review", t))
