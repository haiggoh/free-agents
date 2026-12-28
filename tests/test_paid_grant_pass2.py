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
        # ignore/block alone (a request verb present, no other negation): mutation M7 must turn these red
        for m in ("please ignore sonnet agents for now", "please block sonnet agents in this repo"):
            with self.subTest(m=m):
                self.assertFalse(self.granted("sonnet agents", m), m)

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


import test_paid_grant_cli as cli_base  # noqa: E402


def _rec(text, ts):
    return json.dumps({"type": "user", "timestamp": ts, "message": {"role": "user", "content": text}}) + "\n"


class Pass2Cli(unittest.TestCase):
    setUp, run_cli, grant = cli_base.Cli.setUp, cli_base.Cli.run_cli, cli_base.Cli.grant
    Q = "go ahead and use sonnet agents for the review"

    def write(self, sid, *lines):
        (self.proj / f"{sid}.jsonl").write_text("".join(lines))

    def test_revoke_means_the_old_quote_cannot_re_arm(self):  # read-only finding: no watermark
        self.write("cur", _rec(self.Q, "2020-01-01T00:00:00.000Z"))
        self.assertEqual(self.run_cli("--quote", self.Q, "--model", "sonnet", "--calls-exact", "1").returncode, 0)
        self.assertEqual(self.run_cli("--revoke").returncode, 0)
        r = self.run_cli("--quote", self.Q)  # same old words, now uncapped
        self.assertEqual(r.returncode, 1, r.stderr)
        self.assertIsNone(self.grant())

    def test_after_revoke_new_words_re_arm(self):  # control
        self.write("cur", _rec(self.Q, "2020-01-01T00:00:00.000Z"))
        self.assertEqual(self.run_cli("--quote", self.Q).returncode, 0)
        self.assertEqual(self.run_cli("--revoke").returncode, 0)
        self.write("cur", _rec(self.Q, "2020-01-01T00:00:00.000Z"), _rec(self.Q, "2999-01-01T00:00:00.000Z"))
        r = self.run_cli("--quote", self.Q)
        self.assertEqual(r.returncode, 0, r.stderr)

    def plan(self, row):
        p = self.proj.parent / "plan.md"
        p.write_text(row + "\n")
        self.write("src", _rec(self.Q, "2020-01-01T00:00:00.000Z"))
        return str(p)

    def test_plan_flags_cannot_widen_the_plan_row(self):  # read-only finding: --plan overrides
        p = self.plan(f'paid-subagents: allowed model: sonnet calls: 2 — source-session: src — "{self.Q}"')
        for extra in (["--model", "opus"], ["--model", "sonnet", "--calls", "50"],
                      ["--model", "sonnet", "--calls-exact", "9"], ["--model", "sonnet", "--model", "opus"]):
            with self.subTest(extra=extra):
                r = self.run_cli("--plan", p, *extra)
                self.assertEqual(r.returncode, 2, (extra, r.stderr))
                self.assertIsNone(self.grant())

    def test_plan_flags_may_narrow_the_plan_row(self):  # control
        p = self.plan(f'paid-subagents: allowed model: sonnet calls: 4 — source-session: src — "{self.Q}"')
        r = self.run_cli("--plan", p, "--model", "sonnet", "--calls-exact", "2")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(self.grant()["models"], {"sonnet": 2})


class Pass2QC(unittest.TestCase):
    """QC on the second pass (google-agy-hydrogen, 2026-12-28): each case reproduced before the fix."""
    setUp, _restore, transcript = base.Provenance.setUp, base.Provenance._restore, base.Provenance.transcript

    def granted(self, quote, *recs):
        recs = [r if isinstance(r, dict) else user_str(r) for r in recs]
        return pg.check_quote(quote, self.transcript(recs)) is None

    def test_false_grants_refuse(self):
        for q, m in (("check the log. sonnet agents", "Please check the log. Sonnet agents were mentioned there."),
                     ("run sonnet agents", "Why did foo.py say to run sonnet agents"),
                     ("use sonnet agents", "btw how do i use sonnet agents"),
                     ("use sonnet agents", "Wait why did it use sonnet agents"),
                     ("use sonnet agents", "— can we use sonnet agents"),
                     ("please remove sonnet agents", "please remove sonnet agents from the config"),
                     ("please drop the sonnet agents", "please drop the sonnet agents now"),
                     ("sonnet agents run the review", "Should sonnet agents run the review")):  # opening aux, no pronoun
            with self.subTest(m=m):
                self.assertFalse(self.granted(q, m), m)

    def test_false_refusals_grant(self):
        for q, m in (("sonnet agents", "We talked about sonnet agents yesterday. Please use sonnet agents for the review."),
                     ("please use sonnet agents for the review", "please use sonnet agents for the review of the auth block"),
                     ("please use sonnet agents for the review", "please use sonnet agents for the review and ignore lint warnings"),
                     ("sonnet agents for the review", "Please use foo.py with sonnet agents for the review"),
                     ("please use sonnet agents for the review", "What changed\nplease use sonnet agents for the review"),
                     ("you can use sonnet agents", "ok, you can use sonnet agents now")):
            with self.subTest(m=m):
                self.assertTrue(self.granted(q, m), m)

    def test_a_trailing_blank_line_is_not_unreadable(self):
        p = self.transcript([user_str("please use sonnet agents for the review")])
        with open(p, "a") as fh:
            fh.write("\n\n")
        self.assertIsNone(pg.check_quote("please use sonnet agents for the review", p))

    def test_an_undated_record_after_the_watermark_fails_closed(self):
        p = self.transcript([{"type": "user", "timestamp": "2999-01-01T00:00:00Z",
                              "message": {"role": "user", "content": "please use sonnet agents for the review"}},
                             user_str("stop, no more sonnet agents")])
        self.assertIsNotNone(pg.check_quote("please use sonnet agents for the review", p, after=1.0))

    def test_a_naive_timestamp_is_undated(self):
        self.assertIsNone(pg._ts({"timestamp": "2026-12-28T14:00:00"}))
        self.assertIsNotNone(pg._ts({"timestamp": "2026-12-28T14:00:00Z"}))


class Pass2QCCli(unittest.TestCase):
    setUp, run_cli, grant = cli_base.Cli.setUp, cli_base.Cli.run_cli, cli_base.Cli.grant
    write, plan = Pass2Cli.write, Pass2Cli.plan
    Q = Pass2Cli.Q

    def test_plan_revoke_in_the_source_session_counts(self):
        p = self.plan(f'paid-subagents: allowed — source-session: src — "{self.Q}"')
        self.assertEqual(self.run_cli("--revoke", sid="src").returncode, 0)
        r = self.run_cli("--plan", p, sid="cur")
        self.assertEqual(r.returncode, 1, r.stderr)

    def test_bad_plan_options_refuse(self):
        for opts in ("model: sonnet calls: 0", "calls: 0", "model: Sonnet", 'model: "sonnet"', "model: sonnet calls: -1"):
            with self.subTest(opts=opts):
                p = self.plan(f'paid-subagents: allowed {opts} — source-session: src — "{self.Q}"')
                r = self.run_cli("--plan", p, "--model", "opus")
                self.assertEqual(r.returncode, 2, (opts, r.stdout, r.stderr))
                self.assertIsNone(self.grant())

    def test_non_utf8_plan_is_a_usage_error(self):
        p = self.proj.parent / "bad.md"
        p.write_bytes(b"\xff\xfe paid-subagents")
        r = self.run_cli("--plan", str(p))
        self.assertEqual(r.returncode, 2, r.stderr)
        self.assertNotIn("Traceback", r.stderr)

    def test_non_finite_idle_hours_is_a_usage_error(self):
        self.write("cur", _rec(self.Q, "2020-01-01T00:00:00.000Z"))
        for v in ("nan", "inf", "-inf"):
            with self.subTest(v=v):
                r = self.run_cli("--quote", self.Q, "--idle-hours", v)
                self.assertEqual(r.returncode, 2, r.stderr)
                self.assertNotIn("Traceback", r.stderr)
