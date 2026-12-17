#!/usr/bin/env python3
"""Self-check for docs/broker-seams.md: every bullet must cite file:line evidence.

Usage: python3 scripts/check_seams_doc.py [DOC]

Exits 0 when every "- " bullet in DOC contains a path:NN citation (a binary
bundle is cited by byte offset, the same shape). Exits 1 listing every
uncited bullet, so a prose-only seam claim cannot pass.
"""
import argparse
import re
import sys

CITE = re.compile(r"[A-Za-z0-9_./~@-]+:[0-9]+")


def main() -> int:
    ap = argparse.ArgumentParser(description="Every bullet in the seams doc must carry file:line evidence.")
    ap.add_argument("doc", nargs="?", default="docs/broker-seams.md", help="seams markdown file to check")
    args = ap.parse_args()
    bad = []
    with open(args.doc, encoding="utf-8") as fh:
        for n, line in enumerate(fh, 1):
            stripped = line.strip()
            if stripped.startswith("- ") and not CITE.search(stripped):
                bad.append((n, stripped[:60]))
    for n, text in bad:
        print(f"{args.doc}:{n}: bullet without file:line citation: {text}", file=sys.stderr)
    if bad:
        return 1
    print(f"{args.doc}: all bullets cited")
    return 0


if __name__ == "__main__":
    sys.exit(main())