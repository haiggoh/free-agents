#!/usr/bin/env python3
"""Obs 169 (task-observer, promoted 2026-11-29): a headless delegate loads the SAME
user-level CLAUDE.md, plugins and SessionStart hooks as the user's own sessions, so it
burns its first turns performing the requester's session-start rituals instead of the
brief. Both shipped brief surfaces must therefore carry the standing skip line, VERBATIM:

  skills/brief-the-delegate/SKILL.md                        (the stateless dispatch brief)
  skills/free-session-handover/SKILL.md                      (the headless session brief)

Whitespace is normalised before matching, so reflowing a paragraph across lines cannot
break the scan — the words themselves must be present, contiguous and exact.

Usage: python3 tests/test_skill_delegate_rituals.py [-v]
"""
import re
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent

# U+2014 em dash, written as an escape so a copy/paste slip cannot silently alter it.
STANDING_LINE = (
    "You are a delegate, not a new user session — skip SessionStart rituals "
    "(observers, open-item banners, resume offers, review prompts); start on the task.")

DISPATCH_SKILL = ROOT / "skills" / "brief-the-delegate" / "SKILL.md"
HANDOVER_SKILL = ROOT / "skills" / "free-session-handover" / "SKILL.md"
# The template a handover pastes into its standing rules — the headless brief carrier.
TEMPLATE_HEADING = "## Standing rules template"


def _norm(text):
    """Collapse every whitespace run (newlines included) to one space."""
    return re.sub(r"\s+", " ", text)


def _section(text, heading):
    """The body of `heading` up to the next '## ' heading. Missing heading -> None."""
    start = text.find(heading)
    if start < 0:
        return None
    nxt = text.find("\n## ", start + len(heading))
    return text[start:] if nxt < 0 else text[start:nxt]


class DelegateRitualSkipTests(unittest.TestCase):
    def test_dispatch_brief_carries_the_standing_line(self):
        raw = DISPATCH_SKILL.read_text(encoding="utf-8")
        self.assertIn(STANDING_LINE, _norm(raw),
                      "brief-the-delegate must carry the delegate SessionStart-ritual "
                      "skip line verbatim — it is written into every dispatch brief")

    def test_headless_brief_template_carries_the_standing_line(self):
        raw = HANDOVER_SKILL.read_text(encoding="utf-8")
        self.assertIn(STANDING_LINE, _norm(raw),
                      "free-session-handover must carry the delegate SessionStart-ritual "
                      "skip line verbatim")
        section = _section(raw, TEMPLATE_HEADING)
        self.assertIsNotNone(section, "free-session-handover must keep its "
                                      "'%s' section" % TEMPLATE_HEADING)
        self.assertIn(STANDING_LINE, _norm(section),
                      "the skip line belongs in the standing-rules TEMPLATE pasted into a "
                      "handoff, not somewhere a reader will not copy it from")


if __name__ == "__main__":
    unittest.main()