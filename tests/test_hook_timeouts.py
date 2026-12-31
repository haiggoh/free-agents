"""Hook-timeout headroom (waypoint fa-door-hook-slowness).

superseded-notice.py is fast when the box is calm (0.10 s direct / 0.14 s via fa-door at
load 8, measured 2026-12-15) but the same call inflated to 8.0 s at load avg 38 — past the
old 5 s UserPromptSubmit timeout, which the user saw as intermittent hook timeouts. The
timeout is asserted as a FLOOR: raising it further stays legal, a revert to the old 5 does
not.

Run: pytest tests/test_hook_timeouts.py -q
"""
import json
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]


def test_superseded_notice_prompt_hook_timeout_absorbs_load():
    cfg = json.loads((REPO / "hooks" / "hooks.json").read_text())
    hits = [h for matcher in cfg["hooks"]["UserPromptSubmit"] for h in matcher["hooks"]
            if "superseded-notice.py" in h["command"]]
    assert len(hits) == 1, hits
    assert hits[0].get("timeout", 0) >= 15, hits[0]
