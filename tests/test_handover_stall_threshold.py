"""0.71.0 Task 5b: the handover skill's stall threshold must cover the real stream cutoff
plus a queue margin. The cutoff is DERIVED from bin/remote-session.sh — never a literal.

Run: pytest tests/test_handover_stall_threshold.py -v
"""
import re
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[1]
SKILL = REPO / "skills" / "free-session-handover" / "SKILL.md"
NOTES = REPO / "skills" / "free-session-handover" / "references" / "operational-notes.md"
REMOTE = REPO / "bin" / "remote-session.sh"


def _default_stream_timeout(path=REMOTE) -> int:
    """The number _stream_timeout_line defaults to (LA_STREAM_TIMEOUT-<N>), derived."""
    m = re.search(r"LA_STREAM_TIMEOUT-(\d+)", path.read_text(encoding="utf-8"))
    assert m, f"default stream timeout not found in {path}"
    return int(m.group(1))


def _recommended_stalls():
    stalls = []
    for f in (SKILL, NOTES):
        stalls += [int(n) for n in re.findall(r"--stall\s+(\d+)", f.read_text(encoding="utf-8"))]
    return stalls


def test_stall_thresholds_cover_cutoff_plus_queue_margin():
    timeout = _default_stream_timeout()
    stalls = _recommended_stalls()
    assert stalls, "no --stall N recommended in the skill files — the extraction failed"
    for n in stalls:
        assert n * 60 > timeout + 300, (
            f"--stall {n} = {n * 60}s does not exceed cutoff {timeout}s + 300s queue margin")


def test_thresholds_follow_a_changed_cutoff(tmp_path):
    """Mutation guard: point the derivation at a temp copy whose default is 2400 — the
    recommended stalls must then FAIL the margin check (the test follows the real cutoff)."""
    mod = tmp_path / "remote-session.sh"
    mod.write_text(REMOTE.read_text(encoding="utf-8").replace("LA_STREAM_TIMEOUT-1200",
                                                             "LA_STREAM_TIMEOUT-2400"))
    assert _default_stream_timeout(mod) == 2400
    with pytest.raises(AssertionError):
        for n in _recommended_stalls():
            assert n * 60 > 2400 + 300


def test_skill_defines_what_a_stall_is_and_never_swaps_unasked():
    text = SKILL.read_text(encoding="utf-8")
    low = text.lower()
    assert "silence is not a stall" in low
    assert "30" in text  # the >= 30-minute threshold
    assert "never swap unasked" in low
    assert "askuserquestion" in low  # waiting on a question is idle by design
