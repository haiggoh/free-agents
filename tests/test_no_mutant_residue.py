"""Barrier for left-in mutation residue (waypoint free-agents-left-in-mutant, obs 0319).

A mutation battery that forgets to revert one mutant ships a dead guard: the picker's R5
"Re-check reachability" key was dead in production from 0.6x until this fix because
`if False:  # MUTANT: guard removed` was committed inside feature commit cbe18720 (2026-11-27).
This test makes ANY residue under bin/ a gate failure, so the cleanup can no longer be an
assumption. Scope is bin/ per the waypoint; widen only if residue appears elsewhere.
"""
import re
import unittest
from pathlib import Path

BIN = Path(__file__).resolve().parent.parent / "bin"

# `if False:` has no legitimate use in this codebase's bin/ (census 2026-12-21: the only
# hit was the shipped residue itself); `MUTANT` markers are battery artifacts.
PATTERNS = (re.compile(r"\bif\s+False\s*:"), re.compile(r"\bMUTANT\b"))


class NoMutantResidueTests(unittest.TestCase):
    def test_bin_has_no_left_in_mutants(self):
        offenders = []
        for py in sorted(BIN.glob("*.py")):
            for n, line in enumerate(py.read_text(encoding="utf-8", errors="replace").splitlines(), 1):
                if any(p.search(line) for p in PATTERNS):
                    offenders.append(f"{py.name}:{n}: {line.strip()}")
        self.assertEqual(
            offenders, [],
            "left-in mutation residue in bin/ — revert the mutant (and fix the battery's "
            "cleanup proof) before committing:\n" + "\n".join(offenders))


if __name__ == "__main__":
    unittest.main()
