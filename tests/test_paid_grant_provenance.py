#!/usr/bin/env python3
"""bin/fa_paid_grant.py provenance (plan 2026-12-12 Task 2): a quote counts only when it is the
USER's own text in the named session's transcript — never assistant text, tool output, a hook-injected
<system-reminder> or an isMeta (skill body) record. Fixture transcripts live in temp dirs."""
import json
import os
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "bin"))
import fa_paid_grant as pg  # noqa: E402

Q = "please use sonnet agents for the review"


def user_str(text, **kw):
    return {"type": "user", "message": {"role": "user", "content": text}, **kw}


def user_blocks(*texts, **kw):
    return {"type": "user", "message": {"role": "user",
                                        "content": [{"type": "text", "text": t} for t in texts]}, **kw}


def assistant(text):
    return {"type": "assistant", "message": {"role": "assistant",
                                             "content": [{"type": "text", "text": text}]}}


def tool_result(text, tool_use_id="t1", tur=None):
    r = {"type": "user", "message": {"role": "user", "content": [
        {"type": "tool_result", "tool_use_id": tool_use_id, "content": text}]}}
    if tur is not None:
        r["toolUseResult"] = tur
    return r


class Provenance(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name) / "projects"
        (self.root / "-proj").mkdir(parents=True)
        self._old = os.environ.get("FA_TRANSCRIPTS_DIR")
        os.environ["FA_TRANSCRIPTS_DIR"] = str(self.root)
        self.addCleanup(self._restore)

    def _restore(self):
        if self._old is None:
            os.environ.pop("FA_TRANSCRIPTS_DIR", None)
        else:
            os.environ["FA_TRANSCRIPTS_DIR"] = self._old

    def transcript(self, records, sid="s1"):
        p = self.root / "-proj" / f"{sid}.jsonl"
        p.write_text("".join(json.dumps(r) + "\n" for r in records))
        return p

    def test_find_transcript(self):
        p = self.transcript([user_str(Q)])
        self.assertEqual(pg.find_transcript("s1"), p)
        self.assertIsNone(pg.find_transcript("nope"))

    def test_quote_in_user_record_passes(self):
        t = self.transcript([user_str("Hi.  Please   use Sonnet agents for the review, thanks")])
        self.assertIsNone(pg.check_quote(Q, t))

    def test_quote_in_text_block_beside_reminder_passes(self):
        t = self.transcript([user_blocks("<system-reminder>\nnoise\n</system-reminder>\n\n", Q)])
        self.assertIsNone(pg.check_quote(Q, t))

    def test_quote_in_queued_message_passes(self):
        t = self.transcript([{"type": "queue-operation", "operation": "remove", "content": Q}])
        self.assertIsNone(pg.check_quote(Q, t))

    def test_quote_only_in_askuserquestion_answer_refused(self):
        # the option LABELS are model-authored — a clicked answer is not the user's typed words
        t = self.transcript([tool_result("The user answered: …", tur={"questions": [],
                                                                      "answers": {"q?": Q}})])
        self.assertIsNotNone(pg.check_quote(Q, t))

    def test_quote_in_any_tag_wrapped_injection_refused(self):
        # not just <system-reminder>: every <tag>…</tag> span a hook injects is stripped
        t = self.transcript([user_blocks('<hook-context>\n' + Q + '\n</hook-context>')])
        self.assertIsNotNone(pg.check_quote(Q, t))

    def test_quote_only_in_nested_meta_refused(self):
        t = self.transcript([{"type": "user",
                              "message": {"role": "user", "content": Q, "isMeta": True}}])
        self.assertIsNotNone(pg.check_quote(Q, t))

    def test_bare_model_name_without_agent_word_refused(self):
        # "a sonnet about autumn" names a model but not agents — no grant
        q = "please write a sonnet about autumn tonight"
        t = self.transcript([user_str(q)])
        why = pg.check_quote(q, t)
        assert why is not None
        self.assertIn("paid", why)

    def test_quote_only_in_assistant_text_refused(self):
        t = self.transcript([user_str("review this please"), assistant(Q)])
        self.assertIsNotNone(pg.check_quote(Q, t))

    def test_quote_only_in_tool_result_refused(self):
        t = self.transcript([tool_result(f"echo output: {Q}", tur={"stdout": Q})])
        self.assertIsNotNone(pg.check_quote(Q, t))

    def test_quote_only_in_system_reminder_or_meta_refused(self):
        t = self.transcript([user_blocks(f"<system-reminder>\n{Q}\n</system-reminder>"),
                             user_blocks(Q, isMeta=True)])
        self.assertIsNotNone(pg.check_quote(Q, t))

    def test_negation_refused(self):
        for q in ("don't use sonnet agents here", "don’t use sonnet agents here",
                  "never use paid agents again", "do it without sonnet agents"):
            t = self.transcript([user_str(q)])
            self.assertIn("negat", pg.check_quote(q, t), q)

    def test_no_paid_keyword_refused(self):
        q = "use some agents for the review"
        t = self.transcript([user_str(q)])
        self.assertIn("paid", pg.check_quote(q, t))

    def test_short_quote_refused(self):
        t = self.transcript([user_str("sonnet")])
        self.assertIn("short", pg.check_quote("sonnet", t))

    def test_other_sessions_transcript_not_used(self):
        self.transcript([user_str(Q)], sid="other")
        t = self.transcript([user_str("hello there")], sid="s1")
        self.assertIsNotNone(pg.check_quote(Q, t))

    def test_curly_quotes_normalised(self):
        q = "use sonnet agents, it’s fine"
        t = self.transcript([user_str("use sonnet agents, it's fine")])
        self.assertIsNone(pg.check_quote(q, t))

    def test_transcripts_dir_set_but_missing_exits(self):
        os.environ["FA_TRANSCRIPTS_DIR"] = str(Path(self.tmp.name) / "missing")
        with self.assertRaises(SystemExit):
            pg.transcripts_root()

    def test_plan_row_parses_variants(self):
        row = pg.parse_plan_row('| Paid | paid-subagents: allowed model: sonnet calls: 3 — '
                                'source-session: abc-123 — "use sonnet agents for QC" |')
        self.assertEqual(row, {"models": ["sonnet"], "calls": 3, "source_session": "abc-123",
                               "quote": "use sonnet agents for QC"})
        row = pg.parse_plan_row("paid-subagents: allowed - source-session: s9 - “use paid agents now”")
        self.assertEqual(row, {"models": None, "calls": None, "source_session": "s9",
                               "quote": "use paid agents now"})

    def test_plan_row_missing_quote_is_none(self):
        self.assertIsNone(pg.parse_plan_row("paid-subagents: allowed — source-session: s9"))
        self.assertIsNone(pg.parse_plan_row("nothing to see"))

    def test_negated_message_cannot_donate_a_plain_substring(self):
        # QC residual: "don't use sonnet agents for the review" must NOT prove the quote
        # "use sonnet agents for the review" — the containing message is negation-checked too
        for sent in ("don't use sonnet agents for the review",
                     "don’t use sonnet agents for the review"):
            t = self.transcript([user_str(sent)])
            why = pg.check_quote("use sonnet agents for the review", t)
            assert why is not None, sent
            self.assertIn("negat", why, sent)

    def test_compaction_summary_is_not_the_users_text(self):
        # 2026-12-21 false positive: the harness writes the compaction summary as a user-role record
        # (isCompactSummary) that re-quotes the user's old messages; it is model-authored, so it must
        # never prove a quote, even a clean one (a summary could forge "use opus agents")
        t = self.transcript([user_str("This session is being continued. The user said: " + Q,
                                      isCompactSummary=True)])
        self.assertIn("not found", pg.check_quote(Q, t) or "")

    def test_negation_filled_summary_does_not_hide_the_typed_message(self):
        summary = user_str("This session is being continued. Never kill X; do not Y. User: " + Q,
                           isCompactSummary=True)
        t = self.transcript([summary, user_str("yes, " + Q)])
        self.assertIsNone(pg.check_quote(Q, t))

    def test_a_later_clean_message_beats_an_earlier_negated_one(self):
        # one negated mention must not end the scan when another typed message proves the quote
        t = self.transcript([user_str("don't " + Q), user_str("ok, " + Q)])
        self.assertIsNone(pg.check_quote(Q, t))

    # 2026-12-27 QC: queue-operation records also carry harness/peer text (71 task-notifications and
    # 37 cross-session messages in one real session) — those tags are stripped like a prompt's
    def test_queued_task_notification_refused(self):
        t = self.transcript([{"type": "queue-operation", "operation": "enqueue",
                              "content": "<task-notification>\n" + Q + "\n</task-notification>"}])
        self.assertIn("not found", pg.check_quote(Q, t) or "")

    def test_queued_cross_session_message_refused(self):
        # a PEER session's words are not the user's — a relay must never grant paid agents
        t = self.transcript([{"type": "queue-operation", "operation": "enqueue",
                              "content": '<cross-session-message from="uds:/tmp/x.sock">\n' + Q
                                         + "\n</cross-session-message>"}])
        self.assertIn("not found", pg.check_quote(Q, t) or "")

    def test_queued_typed_text_beside_reminder_passes(self):
        t = self.transcript([{"type": "queue-operation", "operation": "remove",
                              "content": "<system-reminder>\nnoise\n</system-reminder>\n" + Q}])
        self.assertIsNone(pg.check_quote(Q, t))

    def test_nested_tag_inside_an_injection_does_not_leak_its_tail(self):
        # the strip must end at the SAME tag's close, not at the first inner </note>
        t = self.transcript([user_blocks("<system-reminder><note>hi</note> " + Q + "</system-reminder>")])
        self.assertIn("not found", pg.check_quote(Q, t) or "")

    # 2026-12-27 review findings 4-7 (waypoint fa-paid-grant-provenance-gaps): fail closed
    def test_compact_summary_flag_on_the_message_is_refused(self):  # finding 4
        t = self.transcript([{"type": "user", "message": {"role": "user", "content": Q,
                                                          "isCompactSummary": True}}])
        self.assertIn("not found", pg.check_quote(Q, t) or "")

    def test_negation_in_another_block_of_the_same_message_refuses(self):  # finding 5
        t = self.transcript([user_blocks("don't do this:", Q)])
        self.assertIn("negation", pg.check_quote(Q, t) or "")

    # finding 6 (a later refusal revoking an earlier ask) is NOT here: revocation semantics are an
    # open user decision (a false revoke permanently breaks a plan row's closed source session)

    def test_more_negation_words_refuse(self):  # finding 7 + review 3/5
        for neg in ("i cannot", "you can't", "we won't", "stop", "instead of", "we shouldn't",
                    "it doesn't matter, neither", "cancel that,"):
            with self.subTest(neg=neg):
                t = self.transcript([user_str(f"{neg} {Q}")])
                self.assertIn("negation", pg.check_quote(Q, t) or "")

    def test_quote_match_is_anchored_at_word_boundaries(self):  # finding 7
        q = "sonnet agents for the review please"
        t = self.transcript([user_str("use non-sonnet agents for the review please")])
        self.assertIn("not found", pg.check_quote(q, t) or "")

    def test_unclosed_injected_tag_is_stripped_to_the_end(self):
        t = self.transcript([user_str("hi <system-reminder>\n" + Q)])
        self.assertIn("not found", pg.check_quote(Q, t) or "")

    # independent review 2026-12-27 (google-agy-hydrogen) on the first cut of this fix
    def test_users_own_angle_brackets_do_not_hide_a_negation(self):  # review 1
        for tail in (" of Vec<u8> — actually no, don't", " for <plan.md> — don't"):
            with self.subTest(tail=tail):
                t = self.transcript([user_str(Q + tail)])
                self.assertIn("negation", pg.check_quote(Q, t) or "")

    def test_nested_same_name_injection_does_not_leak_its_tail(self):  # review 2A
        t = self.transcript([user_str('<cross-session-message from="x"><cross-session-message>hi'
                                      "</cross-session-message> " + Q + "</cross-session-message>")])
        self.assertIn("not found", pg.check_quote(Q, t) or "")

    def test_injection_split_across_blocks_is_stripped(self):  # review 2B
        t = self.transcript([user_blocks("<system-reminder>", Q + "</system-reminder>")])
        self.assertIn("not found", pg.check_quote(Q, t) or "")

    def test_non_prefixed_paid_agents_refuse(self):  # review 5
        q = "please use non-paid agents for the review"
        t = self.transcript([user_str(q)])
        self.assertIn("negation", pg.check_quote(q, t) or "")

    def test_default_transcripts_root(self):
        # QC gap 13: with FA_TRANSCRIPTS_DIR unset the root is ~/.claude/projects
        os.environ.pop("FA_TRANSCRIPTS_DIR", None)
        old_home = os.environ.get("HOME")
        os.environ["HOME"] = self.tmp.name
        try:
            self.assertEqual(pg.transcripts_root(), Path(self.tmp.name) / ".claude" / "projects")
        finally:
            if old_home is None:
                os.environ.pop("HOME", None)
            else:
                os.environ["HOME"] = old_home
            os.environ["FA_TRANSCRIPTS_DIR"] = str(self.root)


if __name__ == "__main__":
    unittest.main()
