"""Review 2026-12-28 second pass (peer 5972c2b3, agy Gemini 4 Hydrogen; each proven by running with
refusing controls). User rulings (session 748a88f9, AskUserQuestion): the sentence holding the quote
must be a REQUEST; text between two harness envelopes is the user's own (kept)."""
import json
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import test_paid_grant_provenance as base  # noqa: E402
from test_paid_grant_provenance import pg, user_str  # noqa: E402


class Pass2Provenance(unittest.TestCase):
    setUp, _restore, transcript = base.Provenance.setUp, base.Provenance._restore, base.Provenance.transcript

    def granted(self, quote, *msgs):
        return pg.check_quote(quote, self.transcript([user_str(m) for m in msgs])) is None

    def test_controls_still_grant(self):
        for q, m in (("use sonnet agents", "ok, use sonnet agents for this"),
                     ("please use sonnet agents for the review", "Hi. Please use Sonnet agents for the review, thanks"),
                     ("go ahead with opus agents", "go ahead with opus agents."),
                     ("spawn sonnet agents", "Spawn sonnet agents for the three files."),
                     ("sonnet agents", "Run this with sonnet agents.")):
            with self.subTest(m=m):
                self.assertTrue(self.granted(q, m), m)

    def test_a_bare_mention_is_not_a_request(self):  # finding 1, user ruling "request verb needed"
        self.assertFalse(self.granted("sonnet agents", "Update the docs for sonnet agents."))
        self.assertFalse(self.granted("sonnet agents", "The sonnet agents docs are stale. Please fix typos."))

    def test_ignore_block_and_free_only_refuse(self):  # finding 2
        for m in ("Ignore paid agents and stick to free lanes",
                  "Block paid agents and stick to free lanes",
                  "use sonnet agents? no wait, stick to free lanes",
                  "only free models today, use sonnet agents tomorrow"):
            with self.subTest(m=m):
                q = "use sonnet agents" if "use sonnet" in m else "paid agents"
                self.assertFalse(self.granted(q, m), m)

    def test_a_question_without_a_question_mark_refuses(self):  # finding 2
        self.assertFalse(self.granted("use paid agents", "why did it use paid agents"))
        self.assertFalse(self.granted("use sonnet agents", "can it use sonnet agents here"))

    def test_an_earlier_ban_then_a_mention_refuses(self):  # finding 3
        self.assertFalse(self.granted("sonnet agents", "Never use paid agents in this session.",
                                      "Check the sonnet agents docs."))

    def test_an_earlier_ban_then_a_real_request_grants(self):  # control: a later request supersedes
        self.assertTrue(self.granted("use sonnet agents", "Never use paid agents in this session.",
                                     "ok, changed my mind: use sonnet agents for the review."))

    def test_an_identifier_never_proves_the_quote(self):  # finding 4
        self.assertFalse(self.granted("sonnet agents", "Run the test_sonnet_agents suite"))
        self.assertFalse(self.granted("use sonnet agents", "please run use_sonnet_agents.py"))

    def test_underscore_negation_still_refuses(self):  # the "_" mapping stays in the NEGATION view
        self.assertFalse(self.granted("use sonnet agents", "use sonnet agents: not_allowed"))

    def test_text_between_harness_envelopes_counts_as_the_users(self):  # finding 5: user ruling, kept
        m = ("<task-notification>x</task-notification> please use opus agents "
             "<task-notification>y</task-notification>")
        self.assertTrue(self.granted("please use opus agents", m))

    def test_an_unreadable_line_after_the_request_refuses(self):  # finding 6: fail closed
        p = self.transcript([user_str("please use sonnet agents for the review")])
        with open(p, "a") as fh:
            fh.write('{"type":"user","message":{"role":"user","content":"stop, no more sonn\n')
        self.assertIsNotNone(pg.check_quote("please use sonnet agents for the review", p))

    def test_an_unreadable_line_before_the_request_is_ignored(self):  # control
        p = self.root / "-proj" / "s1.jsonl"
        p.write_text('{"type":"user","mess\n' + json.dumps(user_str("please use sonnet agents now")) + "\n")
        self.assertIsNone(pg.check_quote("please use sonnet agents now", p))


if __name__ == "__main__":
    unittest.main()
