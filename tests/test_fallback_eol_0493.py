#!/usr/bin/env python3
"""tests/test_fallback_eol_0493.py — 0.49.7 (H5): end-of-life ids never enter a session's
fallback chain, even via an explicit LA_REMOTE_FALLBACKS override (z-ai/glm-5.3 retired by
NVIDIA, 410 Gone, EOL 2026-10-28T08:00:00Z). The 410+429 LiteLLM blob misled the user because
the chain still contained the EOL id; dropping it is the launch-side fix."""
import importlib.util
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent
spec = importlib.util.spec_from_file_location("session_fallbacks", ROOT / "bin" / "session-fallbacks.py")
sf = importlib.util.module_from_spec(spec)
spec.loader.exec_module(sf)

BROKEN = ROOT / "config" / "broken-nvidia-models.json"


class EolChainTests(unittest.TestCase):
    def test_shipped_chain_leads_with_le_chonk_and_has_no_glm_full(self):
        chain = sf.chain("nvidia", "mistralai/mistral-large-4-1t-a52b")  # own model skipped
        # 2026-12-08 T6-1: nemotron-3-ultra is excluded (user decision 2026-12-07) and no
        # longer in session_fallbacks. 2026-12-18 (0.88.2): qwen/qwen4-35b-a3b appended as
        # the LAST NVIDIA member (user decision 2026-12-18) — the chain is glm + step5 + qwen4.
        # 2026-12-19 (tournament, docs/tournament-nvidia-2026-12.md): nemotron-3.5-super-vl
        # inserted at #2 — the only session-proven candidate (hidden 6/6, 27 turns, 3.2 s
        # median); qwen/qwen4-35b-a3b REMOVED — its per-model capacity refuses streams even in
        # a quiet window (3 tries ≤ 95 s, proxy receipts), so it is session-unusable and moves
        # to the dispatch order only. step-5 stays #3 (production-proven 2026-10-24; the
        # 504-gateway deaths of 2026-12-19 are availability, not capability).
        self.assertEqual(chain, ["nvidia:z-ai/glm-5.3-flash",
                                 "nvidia:nvidia/nemotron-3.5-super-vl-120b-a12b",
                                 "nvidia:stepfun-ai/step-5-preview"])
        self.assertNotIn("nvidia:z-ai/glm-5.3", sf.chain("nvidia", "nvidia:x"))
        # retired 2026-11-18 (NVIDIA 410 EOL 2026-11-16T08:00:00Z, broken-nvidia-models.json)
        self.assertNotIn("nvidia:deepseek-ai/deepseek-v4.1-flash", sf.chain("nvidia", "nvidia:x"))

    def test_eol_id_dropped_even_from_explicit_override(self):
        # step-5-preview is the live keeper now that deepseek-v4.1-flash is broken too
        with mock.patch.dict(os.environ, {
                "LA_REMOTE_FALLBACKS": "nvidia:z-ai/glm-5.3,nvidia:stepfun-ai/step-5-preview",
                "LA_BROKEN_MODELS_FILE": str(BROKEN)}):
            self.assertEqual(sf.chain("nvidia", "nvidia:x"),
                             ["nvidia:stepfun-ai/step-5-preview"],
                             "the retired id must be filtered from the override too")

    def test_missing_broken_file_fails_open(self):
        # planted negative: with no broken-list file the filter must not fire (fail-open),
        # proving the override test above is driven by the file, not a hardcoded id
        with tempfile.TemporaryDirectory() as td:
            missing = Path(td) / "nope.json"
            with mock.patch.dict(os.environ, {
                    "LA_REMOTE_FALLBACKS": "nvidia:z-ai/glm-5.3",
                    "LA_BROKEN_MODELS_FILE": str(missing)}):
                self.assertEqual(sf.chain("nvidia", "nvidia:x"), ["nvidia:z-ai/glm-5.3"])

    def test_help_exits_zero(self):
        import subprocess
        r = subprocess.run([sys.executable, str(ROOT / "bin/session-fallbacks.py"), "--help"],
                           capture_output=True, text=True)
        self.assertEqual(r.returncode, 0)
        self.assertIn("LA_BROKEN_MODELS_FILE", r.stdout, "the new env var must be documented")


if __name__ == "__main__":
    if "--help" in sys.argv or "-h" in sys.argv:
        print(__doc__)
    unittest.main()
