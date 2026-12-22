#!/usr/bin/env python3
"""tests/test_fallback_eol_0493.py — 0.49.7 (H5): end-of-life ids never enter a session's
fallback chain, even via an explicit LA_REMOTE_FALLBACKS override (z-ai/glm-5.3 retired by
NVIDIA, 410 Gone, EOL 2026-10-28T08:00:00Z). The 410+429 LiteLLM blob misled the user because
the chain still contained the EOL id; dropping it is the launch-side fix."""
import importlib.util
import json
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
        # the LAST NVIDIA member (user decision 2026-12-18).
        # 2026-12-21 (user, verified c84ce18f L3153+L3260-3265): qwen4 and the Inklings are OUT
        # of the session chain until proven otherwise.
        # 2026-12-21 16:49 (user rule, direct): with the Ultra gate unmeasurable (HTTP 400),
        # nemotron-3.5-super-vl is tested against the INCUMBENTS strictly — and held up
        # (battery + suite + session vs GLM/step-5, docs/tournament-nvidia-2026-12.md
        # §Strict battery): it joins at #2. 0.93.0's local tail (config/local-fallback.json)
        # still ends every nvidia chain — it structurally replaces the qwen4 tail role.
        self.assertEqual(chain, ["nvidia:z-ai/glm-5.3-flash",
                                 "nvidia:nvidia/nemotron-3.5-super-vl-120b-a12b",
                                 "nvidia:stepfun-ai/step-5-preview",
                                 "local:Qwen4-35B-A3B-oQ4e-mtp"])
        self.assertNotIn("nvidia:z-ai/glm-5.3", sf.chain("nvidia", "nvidia:x"))
        # retired 2026-11-18 (NVIDIA 410 EOL 2026-11-16T08:00:00Z, broken-nvidia-models.json)
        self.assertNotIn("nvidia:deepseek-ai/deepseek-v4.1-flash", sf.chain("nvidia", "nvidia:x"))

    def test_eol_id_dropped_even_from_explicit_override(self):
        # step-5-preview is the live keeper now that deepseek-v4.1-flash is broken too
        with mock.patch.dict(os.environ, {
                "LA_REMOTE_FALLBACKS": "nvidia:z-ai/glm-5.3,nvidia:stepfun-ai/step-5-preview",
                "LA_BROKEN_MODELS_FILE": str(BROKEN)}):
            self.assertEqual(sf.chain("nvidia", "nvidia:x"),
                             ["nvidia:stepfun-ai/step-5-preview",
                              "local:Qwen4-35B-A3B-oQ4e-mtp"],
                             "the retired id must be filtered from the override too; "
                             "0.93.0: the local tail ends the chain")

    def test_missing_broken_file_fails_open(self):
        # planted negative: with no broken-list file the filter must not fire (fail-open),
        # proving the override test above is driven by the file, not a hardcoded id
        with tempfile.TemporaryDirectory() as td:
            missing = Path(td) / "nope.json"
            with mock.patch.dict(os.environ, {
                    "LA_REMOTE_FALLBACKS": "nvidia:z-ai/glm-5.3",
                    "LA_BROKEN_MODELS_FILE": str(missing)}):
                self.assertEqual(sf.chain("nvidia", "nvidia:x"),
                                 ["nvidia:z-ai/glm-5.3", "local:Qwen4-35B-A3B-oQ4e-mtp"])

    def test_help_exits_zero(self):
        import subprocess
        r = subprocess.run([sys.executable, str(ROOT / "bin/session-fallbacks.py"), "--help"],
                           capture_output=True, text=True)
        self.assertEqual(r.returncode, 0)
        self.assertIn("LA_BROKEN_MODELS_FILE", r.stdout, "the new env var must be documented")


LOCAL_CFG = {  # mirrors config/local-fallback.json (0.93.0)
    "member": "local:Qwen4-35B-A3B-oQ4e-mtp",
    "model_id": "Qwen4-35B-A3B-oQ4e-mtp",
    "provider": "local",
    "server": {"host": "127.0.0.1", "port": 8060, "base_url": "http://127.0.0.1:8060/v1"},
    "state_dir": "~/.local/state/free-agents/local-fallback",
    "up_script": "bin/la-local-fallback-up.sh",
}


class LocalTailTests(unittest.TestCase):
    """0.93.0: the local Qwen4 tail — nvidia sessions only, fail-open, off-honouring."""

    def _cfg(self, td, payload=None):
        p = Path(td) / "local-fallback.json"
        p.write_text(json.dumps(payload if payload is not None else LOCAL_CFG))
        return str(p)

    def test_nvidia_chain_ends_with_local_member(self):
        with tempfile.TemporaryDirectory() as td:
            with mock.patch.dict(os.environ, {"LA_LOCAL_FALLBACK_CONFIG": self._cfg(td)}):
                self.assertEqual(sf.chain("nvidia", "some/model")[-1],
                                 "local:Qwen4-35B-A3B-oQ4e-mtp")

    def test_non_nvidia_chain_gets_no_local_member(self):
        # 0.88.2 lesson (the removed Gemini tail): a cross-provider tail attached itself to
        # EVERY provider's chain once; the local tail must stay nvidia-only.
        with tempfile.TemporaryDirectory() as td:
            with mock.patch.dict(os.environ, {"LA_LOCAL_FALLBACK_CONFIG": self._cfg(td)}):
                self.assertNotIn("local:Qwen4-35B-A3B-oQ4e-mtp", sf.chain("google", "x"))

    def test_corrupt_local_config_fails_open(self):
        with tempfile.TemporaryDirectory() as td:
            p = Path(td) / "bad.json"
            p.write_text("{not json")
            with mock.patch.dict(os.environ, {"LA_LOCAL_FALLBACK_CONFIG": str(p)}):
                self.assertNotIn("local:Qwen4-35B-A3B-oQ4e-mtp", sf.chain("nvidia", "x"))

    def test_missing_local_config_fails_open(self):
        with tempfile.TemporaryDirectory() as td:
            with mock.patch.dict(os.environ,
                                 {"LA_LOCAL_FALLBACK_CONFIG": str(Path(td) / "nope.json")}):
                self.assertNotIn("local:Qwen4-35B-A3B-oQ4e-mtp", sf.chain("nvidia", "x"))

    def test_off_disables_everything(self):
        with tempfile.TemporaryDirectory() as td:
            with mock.patch.dict(os.environ, {"LA_LOCAL_FALLBACK_CONFIG": self._cfg(td),
                                              "LA_REMOTE_FALLBACKS": "off"}):
                self.assertEqual(sf.chain("nvidia", "x"), [])


if __name__ == "__main__":
    if "--help" in sys.argv or "-h" in sys.argv:
        print(__doc__)
    unittest.main()
