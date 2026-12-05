"""Delegate prompts must pair every prohibition with its positive alternative.

Evidence (canonical copy: lasting-plans skills/plan-airtight/references/inversion-evidence.md):
bare negations are followed worst by LLMs and worsen with scale (Jang et al. 2022);
open models endorsed prohibited actions 77% under negated vs 24% under affirmative
phrasing (Truong et al. 2026). The rule: keep the prohibition, add the INSTEAD.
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

PROHIBITION = re.compile(r"(?i)\b(never|do not|don't)\b")
# A prohibition line is paired when it also carries a positive alternative:
# the word "instead", an arrow, or an imperative "do <verb>" that is not "do not".
MARKER = re.compile(r"(?i)instead|→|\bdo (?!not\b)[a-z-]+")


class DelegateNegationTests(unittest.TestCase):
    def test_no_bare_prohibition_line(self):
        bare = []
        for p in PROMPTS:
            for n, line in enumerate(p.read_text(encoding="utf-8").splitlines(), 1):
                if PROHIBITION.search(line) and not MARKER.search(line):
                    bare.append("%s:%d: %s" % (p.name, n, line[:80]))
        self.assertEqual(bare, [], "prohibition lines without an alternative: %s" % bare)

    def test_pinned_prompt_content_survives(self):
        # pinned by tests/test_routing_single_source_0540.py — these substrings
        # must stay verbatim in the remote prompt (append-only on those lines)
        raw = PROMPTS[0].read_text(encoding="utf-8")
        for needle in ("watched FAILING first", "turn the test RED",
                       "Never retry the same oversized call after that error — split it."):
            self.assertIn(needle, raw)

    def test_brief_the_delegate_pairs_and_premortens(self):
        sk = BRIEF.read_text(encoding="utf-8")
        self.assertIn("## Phrase prohibitions as DON'T → INSTEAD", sk)
        self.assertIn("assume the plan already failed", sk)


if __name__ == "__main__":
    unittest.main()
