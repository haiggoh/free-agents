"""Delegate prompts must pair every prohibition with its positive alternative.

Sentence-scoped, not line-scoped: one INSTEAD must not license a second bare
prohibition in another sentence of the same line (milestone-QC finding
2026-12-05, out-of-family review). Evidence: bare negations are followed worst
by LLMs (Jang 2022; Truong 2026: 77% vs 24%); see lasting-plans
skills/plan-airtight/references/inversion-evidence.md.
"""
import re
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
PROMPTS = [
    ROOT / "config" / "remote-agent-system-prompt.txt",
    ROOT / "config" / "local-agent-system-prompt.txt",
]
BRIEF = ROOT / "skills" / "brief-the-delegate" / "SKILL.md"

PROHIBITION = re.compile(r"(?i)\b(never|do not|don't|must not|shall not|avoid)\b")
# A prohibition sentence is paired when it carries the word "instead", an
# arrow, or an em-dash alternative clause ("— split it").
MARKER = re.compile(r"(?i)instead|→|(?<=— )[A-Za-z]")
SENTENCE = re.compile(r"(?<=[.!?])\s+")


def bare_sentences(text):
    return [s for s in SENTENCE.split(text)
            if s.strip() and PROHIBITION.search(s) and not MARKER.search(s)]


class DelegateNegationTests(unittest.TestCase):
    def test_no_bare_prohibition_sentence(self):
        bare = []
        for p in PROMPTS:
            for s in bare_sentences(p.read_text(encoding="utf-8")):
                bare.append("%s: %s" % (p.name, s[:80]))
        self.assertEqual(bare, [], "bare prohibition sentences: %s" % bare)

    def test_pinned_prompt_content_survives(self):
        # pinned by tests/test_routing_single_source_0540.py — these substrings
        # must stay verbatim in the remote prompt (append-only on those lines)
        raw = PROMPTS[0].read_text(encoding="utf-8")
        for needle in ("watched FAILING first", "turn the test RED",
                       "Never retry the same oversized call after that error — split it."):
            self.assertIn(needle, raw)

    def test_brief_section_pairs_prohibitions(self):
        sk = BRIEF.read_text(encoding="utf-8")
        start = sk.index("## Phrase prohibitions as DON'T → INSTEAD")
        end = sk.index("\n## ", start)
        section = sk[start:end]
        self.assertGreater(len(section), 100, "section gutted, header only")
        self.assertEqual(bare_sentences(section), [],
                         "section example must itself pair its prohibition")

    def test_premortem_sits_in_judge_step(self):
        sk = BRIEF.read_text(encoding="utf-8")
        council = sk.index("## Briefing a council")
        phrase = sk.index("assume the plan already failed")
        decide = sk.index("3. **Decide", council)
        self.assertLess(council, phrase)
        self.assertLess(phrase, decide, "premortem phrase left the Judge step")


if __name__ == "__main__":
    unittest.main()
