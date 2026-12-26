#!/usr/bin/env python3
"""tests/test_vendor_neutral_docs.py — vendor-neutral docs guard (2026-12-25).

free-agents is PUBLIC. The employer gateway's name ("joyia", any case) must not appear in
public prose (README.md, CHANGELOG.md, docs/**, skills/**), and its gateway host must not
appear ANYWHERE in the repo — tests included. joyia-keyswitch is the user's PRIVATE tool:
free-agents may support it, so compatibility identifiers (env vars, binary paths, command
names) survive in bin/ and tests/ code and as QUOTED DEFAULTS of configurable options in
prose — via the explicit file:pattern allowlist below. Everything else in prose must be
vendor-neutral ("keyswitch (the optional key-rotation helper)", "the paid gateway",
"the gateway key", "the helper's config dir").

Usage: python3 tests/test_vendor_neutral_docs.py   (also collected by pytest)
"""

import fnmatch
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent

# Vendor brand the public repo must not name in prose.
VENDOR_RE = re.compile(r"(?i)joyia|p7s1")

# The gateway host — built from parts so this test file never contains the literal
# (a whole-tree host scan that carried the literal would trip on itself).
HOST = "llmgw." + "joyia" + ".p7s1" + ".io"

# Compatibility names allowed as code in bin/ and tests/ (switch plan S1 owns renames).
COMPAT_TOKENS = re.compile(
    r"joyia-keyswitch(?:-helper)?|JOYIA_BIN|joyia agent claude|joyia keys(?: \w+)?"
    r"|joyia \(0\.|joyia's `--`|JOYIA_LOCAL_AUTO_CLASSIFIER"
)

# file:pattern allowlist. In bin/ and tests/ the compatibility names are code. In prose
# an exact name survives ONLY as a quoted default/command — each entry says which.
ALLOWLIST = [
    ("bin/*", COMPAT_TOKENS),
    ("tests/**", re.compile(r".*")),  # tests pin real behavior; exempt
    # Quoted DEFAULT of FA_BROKER_HELPER (binary-path contract, docs/broker-seams.md §3).
    ("docs/broker-seams.md", re.compile(r"joyia-keyswitch-helper")),
    # Quoted DEFAULT of FA_TAKEOVER_LAUNCHER (the real launcher command).
    ("skills/**/*.md", re.compile(r"joyia agent claude")),
    ("CHANGELOG.md", re.compile(r"joyia agent claude")),  # quoted command, 0.79.1 notes
    ("CHANGELOG.md", re.compile(r"JOYIA_BIN")),           # compat env name, 0.79.2 notes
]


def _allowed(rel_path: str, line: str) -> bool:
    """A vendor match is allowed only when it falls inside an allowlist token on the line."""
    for glob, pattern in ALLOWLIST:
        if not fnmatch.fnmatch(rel_path, glob):
            continue
        for token_match in pattern.finditer(line):
            t0, t1 = token_match.span()
            for m in VENDOR_RE.finditer(line):
                if t0 <= m.start() and m.end() <= t1:
                    return True
    return False


def scan() -> list[str]:
    """Return offending 'path:line: text' entries (prose brand + whole-tree host)."""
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
    # The host: anywhere in the repo (skip .git and __pycache__), tests included.
    for path in sorted(ROOT.rglob("*")):
        rel = path.relative_to(ROOT).as_posix()
        if not path.is_file() or rel.startswith((".git/",)) or "__pycache__" in rel:
            continue
        try:
            text = path.read_text(errors="replace")
        except OSError:
            continue
        if HOST in text:
            for lineno, line in enumerate(text.splitlines(), 1):
                if HOST in line:
                    offenses.append(f"HOST {rel}:{lineno}: {line.strip()}")
    return offenses


def main() -> int:
    offenses = scan()
    if offenses:
        print("vendor-neutral docs FAIL — vendor brand/host found:")
        for o in offenses:
            print(f"  {o}")
        return 1
    print("vendor-neutral docs OK — no vendor brand in public prose, no gateway host in the repo")
    return 0


def test_no_vendor_brand_in_public_prose_and_no_gateway_host_in_repo():
    # Without this function pytest collected nothing here, so the guard never ran in the gate.
    offenses = scan()
    assert offenses == [], "vendor brand/host found:\n" + "\n".join(offenses)


if __name__ == "__main__":
    sys.exit(main())
