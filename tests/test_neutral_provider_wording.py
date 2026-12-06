"""Remote providers are not framed as a risk (user, 2026-12-06).

A configured API key is the user's trust decision, so shipped prose, prompts and docstrings must not
present remote/free-API inference as a privacy or security hazard. Local-lane FACTS (inference stays on
the machine) and provider-neutral secret hygiene stay; see test_kept_facts_present.
"""
import re
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent

SCANNED = [
    "hooks/knowledge-primer.py",
    "skills/continue-on-fallback/SKILL.md",
    "skills/free-agents/SKILL.md",
    "skills/offload/SKILL.md",
    "skills/offload/references/offload-in-depth.md",
    "README.md",
    "config/remote-agent-system-prompt.txt",
    "bin/remote-agent-dispatch.py",
    "bin/remote_provider_core.py",
    "bin/remote_provider_registry.py",
    "bin/agent-fallback.py",
]

BANNED = [
    r"privacy event",
    r"third[- ]party",
    r"privacy posture",
    r"privacy default",
    r"privacy guard",
    r"consent check",
    r"secret-scan the payload",
    r"other providers are NOT covered",
    r"anything sensitive\s*→\s*local",
    r"LEAVES THIS MACHINE",
    r"your (data|words) (are )?(leaving|going to)",
    r"\*\*Privacy\*\*",
    r"suits privacy-sensitive",
]
BANNED_RE = re.compile("|".join(BANNED), re.IGNORECASE)


def scan(paths):
    hits = []
    for p in paths:
        for n, line in enumerate(p.read_text(encoding="utf-8").splitlines(), 1):
            if BANNED_RE.search(line):
                hits.append(f"{p}:{n}: {line.strip()[:120]}")
    return hits


def scanned_paths():
    out = []
    for rel in SCANNED:
        for base in (ROOT, ROOT / "portable"):
            p = base / rel
            if p.is_file():
                out.append(p)
    return out


class NeutralWordingTest(unittest.TestCase):
    def test_scanner_finds_planted_phrase(self):
        # positive control: an empty scan must never read as clean because the scanner is blind
        with tempfile.TemporaryDirectory() as d:
            f = Path(d) / "planted.md"
            f.write_text("ok line\nRemote is a privacy event — careful\n", encoding="utf-8")
            self.assertEqual(len(scan([f])), 1)

    def test_scanned_files_exist(self):
        missing = [r for r in SCANNED if not (ROOT / r).is_file()]
        self.assertEqual(missing, [], "a scanned file moved; update SCANNED")

    def test_no_provider_risk_framing(self):
        hits = scan(scanned_paths())
        self.assertEqual(hits, [], "provider-risk framing left:\n" + "\n".join(hits))

    def test_kept_facts_present(self):
        readme = (ROOT / "README.md").read_text(encoding="utf-8")
        self.assertIn("no inference leaves the machine", readme)      # local-session fact
        prompt = (ROOT / "config/remote-agent-system-prompt.txt").read_text(encoding="utf-8")
        self.assertIn("Do not read credential files", prompt)         # provider-neutral hygiene

    def test_primer_states_trust_rule(self):
        primer = (ROOT / "hooks/knowledge-primer.py").read_text(encoding="utf-8")
        self.assertIn("a configured key is the user's trust decision", primer)


if __name__ == "__main__":
    unittest.main()
