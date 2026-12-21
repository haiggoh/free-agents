#!/usr/bin/env python3
"""The launcher fixture must carry every file remote-session.sh SOURCES.

Why this exists (measured 2026-12-18): remote-session.sh grew a
`. "$SCRIPT_DIR/fa-claude-flags.sh"` source, but the launcher-contract harness copies a
HAND-MAINTAINED list of bin/ files into its sandbox — and no test watched that list. The
missing file surfaced only as exit 127 inside a launched subprocess ("fa_claude_flags_check:
command not found"), ~60 tests red across two files, and the failure looked like contention
until it was re-run isolated. Third instance of the same class (the annotated entries in
test_remote_session.py's copy list record the earlier two).

This test is the barrier: it builds the SAME fixture the harness builds and asserts every
file remote-session.sh sources (via `.` or `source`, with any variable-prefixed path) exists
in it. A new sourced dependency that misses the copy list fails here, in seconds, naming the
file — not 60 tests later.
"""

import re
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))  # the house import pattern

import test_remote_session as _rs  # the MODULE, not the class: a bound TestCase name in this
# module's namespace would be COLLECTED here and the whole harness suite would run in this file

# bin/<name> occurrences in remote-session.sh that are NOT files the sandbox needs: prose
# mentions (error text, help strings) and files the script itself writes at runtime.
PROSE_ONLY: set = set()


class LauncherFixtureDepsTests(unittest.TestCase):
    def setUp(self):
        self.harness = _rs.RemoteSessionTests()
        self.harness.setUp()
        self.addCleanup(self.harness.tearDown)

    def test_every_sourced_bin_file_is_in_the_fixture(self):
        src = (self.harness.root / "bin/remote-session.sh").read_text()
        # `. "$X/bin/f"` / `source "$X/bin/f"` / `source ${X}/bin/f`, X any shell variable.
        # Any source/exec of a $VAR/bin/file: the failure was a $SCRIPT_DIR-prefixed source.
        sourced = set(re.findall(
            r'(?:^|;|\s)(?:\.|source)\s+"?\$\{?[A-Za-z_][A-Za-z_0-9]*\}?/([\w.-]+)"?', src))
        missing = sorted(f"bin/{p}" for p in sourced if p not in PROSE_ONLY
                         and not (self.harness.root / "bin" / p).exists())
        self.assertEqual(missing, [],
                         f"remote-session.sh sources bin files the harness does not copy: "
                         f"{missing} — add them to RemoteSessionTests' copy list")


if __name__ == "__main__":
    unittest.main()