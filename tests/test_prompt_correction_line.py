#!/usr/bin/env python3
"""Both free-lane session system prompts carry the correction-is-a-claim line (2026-12-14):
a free reviewer disproved `bin/rtc-ship.sh` with `ls`, then wrote a replacement `rtc-ship` CLI
that did not exist either — the correction got less checking than the claim it refuted. The
line sits next to the existing verify rule, the narrow channel free-lane models actually read."""
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
PROMPTS = [ROOT / "config" / "local-agent-system-prompt.txt",
           ROOT / "config" / "remote-agent-system-prompt.txt"]
# The FULL sentence is pinned (QC M2, 2026-12-14): a prefix pin stayed green with the
# operative half deleted or moved out of the verify rule.
LINE = ("A correction is a new claim: when you disprove a path or command, probe the "
        "replacement just like the claim it replaces before writing it down (Glob/Read for a "
        "path, `command -v` for a command).")


class PromptCorrectionLineTests(unittest.TestCase):
    def test_both_prompts_carry_the_line(self):
        for p in PROMPTS:
            self.assertIn(LINE, p.read_text(encoding="utf-8"), p.name)

    def test_line_sits_in_the_verify_rule(self):
        for p, anchor in ((PROMPTS[0], "Verify paths and schemas"),
                          (PROMPTS[1], "Verify before asserting.")):
            for para in p.read_text(encoding="utf-8").split("\n\n"):
                if anchor in para:
                    self.assertIn(LINE, para, p.name)
                    break
            else:
                self.fail("%s lacks the anchor %r" % (p.name, anchor))


if __name__ == "__main__":
    unittest.main()
