#!/usr/bin/env python3
"""Task 7: the SessionStart primer (hooks/knowledge-primer.py PRIMER, AST-read by the nudge)
carries one terse line per dispatch-guard failure shape A-F (2026-12-08)."""
import ast
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
_src = (ROOT / "hooks" / "knowledge-primer.py").read_text()
_tree = ast.parse(_src)
PRIMER = str(next(n.value.value for n in ast.walk(_tree)
                  if isinstance(n, ast.Assign) and getattr(n.targets[0], "id", "") == "PRIMER"
                  and isinstance(n.value, ast.Constant)))

SHAPE_MARKERS = [
    "FA_STATUS: (FAILED|DONE)",    # F: fail-fast terminal verdicts + watch recipe
    "cut at caller cap",           # A: caps flagged, never silently written off
    "verified",                    # B: liveness is not capability (--list column)
    "FA_DISPATCH_ALLOW_UNVETTED",  # C: no silent substitution / pool boundary
    "model loading",               # D: locals load before they are judged
    "exclusions",                  # 6: ladder hygiene (curated exclusions)
]


def test_primer_has_one_line_per_failure_shape():
    for marker in SHAPE_MARKERS:
        assert marker in PRIMER, f"primer missing shape marker: {marker}"
