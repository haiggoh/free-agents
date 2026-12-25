#!/usr/bin/env python3
"""tests/test_vendor_neutral_docs.py — 0.104.0: vendor-neutral docs guard.

free-agents is PUBLIC. The employer gateway's name ("joyia", any case) and its host
("llmgw.joyia.p7s1.io") must not appear in public docs, and this test stops them coming
back. joyia-keyswitch is the user's PRIVATE tool: free-agents may support it, so code
identifiers/commands/env vars (compatibility names such as JOYIA_BIN, joyia-keyswitch-helper
in bin/, joyia agent claude, and anything under tests/) are allowed through an explicit
file:pattern allowlist — but user-visible prose in README.md, docs/**, CHANGELOG.md and
skills/** must be vendor-neutral ("the paid gateway", "the gateway key").

Usage: python3 tests/test_vendor_neutral_docs.py   (also collected by pytest)
"""

import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent

# Vendor brand the public repo must not name in prose.
VENDOR_RE = re.compile(r"(?i)joyia|p7s1")

# file:pattern allowlist for compatibility names (code identifiers / commands / env vars),
# not user-visible prose. Each entry is (relative-path-glob, compiled-regex-of-allowed token).
# If a vendor-brand match falls inside an allowlist token on the same line, it is allowed
# (e.g. "`joyia-keyswitch-helper`)" is a command name, not brand prose).
ALLOWLIST = [
    ("bin/*", re.compile(r"joyia-keyswitch(?:-helper)?")),
    ("bin/*", re.compile(r"JOYIA_BIN")),
    ("bin/*", re.compile(r"joyia agent claude")),
    ("bin/*", re.compile(r"joyia \(0\.")),            # version-drop tool name in prose
    ("bin/*", re.compile(r"joyia keys(?: \w+)?")),
    ("bin/*", re.compile(r"joyia's `--`")),
    ("tests/**", re.compile(r".*")),                  # tests pin real behavior; exempt
    ("*.md", re.compile(r"JOYIA_LOCAL_AUTO_CLASSIFIER")),   # env-var identifier
    ("*.md", re.compile(r"JOYIA_BIN")),                     # compatibility name
    ("*.md", re.compile(r"joyia-keyswitch(?:-helper)?")),
    ("*.md", re.compile(r"joyia agent claude")),
    ("*.md", re.compile(r"joyia keys(?: \w+)?")),
    ("*.md", re.compile(r"joyia's `--`")),
    ("*.md", re.compile(r"joyia \(0\.")),
]


def _allowed(rel_path: str, line: str) -> bool:
    # A vendor match is allowed only when it falls inside an allowlist token on the line.
    for glob, pattern in ALLOWLIST:
        if not Path(rel_path).match(glob):
            continue
        for token_match in pattern.finditer(line):
            token_start, token_end = token_match.span()
            # is any vendor-brand match inside this token?
            for m in VENDOR_RE.finditer(line):
                if token_start <= m.start() and m.end() <= token_end:
                    return True
    return False


def scan() -> list[str]:
    """Return a list of offending 'path:line: text' entries."""
    offenses = []
    prose_globs = ["README.md", "CHANGELOG.md", "docs/**/*.md", "skills/**/*.md"]
    for glob in prose_globs:
        for path in sorted(ROOT.glob(glob)):
            rel = path.relative_to(ROOT).as_posix()
            try:
                text = path.read_text()
            except (OSError, UnicodeDecodeError):
                continue
            for lineno, line in enumerate(text.splitlines(), 1):
                if VENDOR_RE.search(line) and not _allowed(rel, line):
                    offenses.append(f"{rel}:{lineno}: {line.strip()}")
    return offenses


def main() -> int:
    offenses = scan()
    if offenses:
        print("vendor-neutral docs FAIL — vendor brand found in public prose:")
        for o in offenses:
            print(f"  {o}")
        return 1
    print("vendor-neutral docs OK — no vendor brand in public prose")
    return 0


if __name__ == "__main__":
    sys.exit(main())
