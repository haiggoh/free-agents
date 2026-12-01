#!/usr/bin/env python3
"""The picker froze for 1-2 s when the remote roster landed (user 2026-11-30, measured 2026-12-01).

Since 0.62.2 the first local-capable verdict reads the device budget, and the estimator's
_canonical_hw() sourced bin/la-hw-detect.sh in a bash child to get it. The roster's verdict
loop ran inside _loaded, i.e. on the UI thread, so hover and clicks went dead for the whole
subprocess. Two fixes, pinned here:
  * the roster verdicts are computed in the loader thread, never on the UI thread;
  * the picker hands its OWN hardware detection (cache first, then the background run) to the
    estimator through the env the estimator already honours, so the duplicate bash child is gone.

Usage: <picker-venv>/bin/python -m pytest tests/test_picker_hw_off_ui.py -v
Environment: none required; stub launchers + temp dirs per picker_harness.
"""
from pathlib import Path
import os
import re
import subprocess
import sys
import tempfile
import threading
import unittest
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "bin"))
sys.path.insert(0, str(Path(__file__).resolve().parent))
from picker_harness import REMOTE_INV, PilotCase, inventory_stub  # noqa: E402

HW_KEYS = ("LA_HARDWARE", "LA_SYSTEM_RAM_GB", "LA_VRAM_GB", "LA_OS")


class RosterVerdictsOffTheUIThread(PilotCase):

    def test_roster_local_capable_verdicts_never_run_on_the_ui_thread(self):
        # Fails if the roster's catalog_local_capable loop runs inside _loaded again.
        Path(self.env["CSL_REMOTE_LAUNCHER"]).write_text(inventory_stub(REMOTE_INV))
        calls = []
        real = self.sp.catalog_local_capable

        def spy(provider, model_id):
            calls.append(threading.current_thread() is threading.main_thread())
            return False
        self.sp.catalog_local_capable = spy
        self.addCleanup(setattr, self.sp, "catalog_local_capable", real)

        async def scenario(app, pilot, h):
            await h.settle()
            self.assertIn("remote", app.cache, "the roster never landed: nothing was exercised")
        self.run_picker(scenario)
        self.assertTrue(calls, "no roster verdict was computed: the test exercised nothing")
        self.assertFalse(any(calls), f"{sum(calls)} of {len(calls)} roster verdicts ran on the UI thread")


class PickerHandsItsDetectionToTheEstimator(unittest.TestCase):

    def setUp(self):
        try:
            import session_picker as sp
        except (ImportError, SystemExit):
            self.skipTest("textual not installed in this interpreter (picker-gate venv only)")
        self.sp = sp
        saved = {k: os.environ.get(k) for k in HW_KEYS}
        for k in HW_KEYS:
            os.environ.pop(k, None)
        self.addCleanup(self._restore, saved)
        self.addCleanup(sp._HW_EXPORTED.clear)
        sp._HW_EXPORTED.clear()

    @staticmethod
    def _restore(saved):
        for k, v in saved.items():
            if v is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = v

    def _hw(self, hardware, ram, vram=""):
        hw = self.sp._HW(("mac", "", hardware, ram, ""))
        hw.vram_gb = vram
        return hw

    def test_exported_detection_answers_the_estimator_without_a_subprocess(self):
        # Fails if _export_hw_env stops exporting: _canonical_hw would source la-hw-detect.sh.
        self.sp._export_hw_env(self._hw("mlx", 128.0))
        fp = self.sp._footprint()
        with mock.patch.object(subprocess, "run", side_effect=AssertionError("subprocess ran")):
            self.assertEqual(fp.budget_from_hardware(fp._canonical_hw()), (128.0, "unified"))

    def test_cuda_detection_carries_vram_to_the_estimator(self):
        # Fails if VRAM is dropped: a CUDA box would be judged by system RAM (the 2026-11-23 bug).
        self.sp._export_hw_env(self._hw("cuda", 64.0, "24"))
        fp = self.sp._footprint()
        with mock.patch.object(subprocess, "run", side_effect=AssertionError("subprocess ran")):
            self.assertEqual(fp.budget_from_hardware(fp._canonical_hw()), (24.0, "vram"))

    def test_a_launcher_exported_hardware_is_never_overwritten(self):
        # Fails if the picker clobbers values its launcher exported (env wins).
        os.environ["LA_HARDWARE"] = "cuda"
        self.sp._export_hw_env(self._hw("mlx", 128.0))
        self.assertEqual(os.environ["LA_HARDWARE"], "cuda")

    def test_fresh_detection_replaces_the_cached_export(self):
        # Fails if the picker's own cache-seeded export blocks the fresh background detection.
        self.sp._export_hw_env(self._hw("mlx", 64.0))
        self.sp._export_hw_env(self._hw("mlx", 128.0))
        self.assertEqual(os.environ["LA_SYSTEM_RAM_GB"], "128.0")

    def test_no_detected_hardware_exports_nothing(self):
        self.sp._export_hw_env(self.sp._HW(("mac", "", None, None, "")))
        self.sp._export_hw_env(None)
        self.assertNotIn("LA_HARDWARE", os.environ)

    def test_cache_roundtrips_vram(self):
        # Fails if hw-detect.env drops LA_VRAM_GB: launch 2+ on CUDA would lose it.
        with tempfile.TemporaryDirectory() as td:
            orig = self.sp._hw_cache_path
            self.sp._hw_cache_path = lambda: Path(td) / "hw-detect.env"
            self.addCleanup(setattr, self.sp, "_hw_cache_path", orig)
            self.sp._write_hw_cache(self._hw("cuda", 64.0, "24"))
            got = self.sp._read_hw_cache()
            self.assertEqual(got, ("mac", "", "cuda", 64.0, ""))     # the pinned 5-tuple holds
            self.assertEqual(got.vram_gb, "24")

    def test_detection_reads_vram_from_the_canonical_script(self):
        # Fails if _detect_hw does not ask la-hw-detect.sh for LA_VRAM_GB.
        # The fake shell answers ONLY the variables the printf asks for, so the test reads what
        # the command requests, not a canned 6-line reply (a canned reply survived mutation).
        env = {"LA_OS": "linux", "LA_DISTRO_PRETTY_NAME": "Ubuntu", "LA_HARDWARE": "cuda",
               "LA_SYSTEM_RAM_GB": "64", "LA_GPU_MODEL": "RTX 4090", "LA_VRAM_GB": "24"}

        def fake_shell(argv, **_kw):
            asked = re.findall(r'"\$(\w+)"', argv[2].split("printf", 1)[1])
            return subprocess.CompletedProcess(argv, 0, stdout="\n".join(env.get(n, "") for n in asked), stderr="")
        with mock.patch.object(subprocess, "run", side_effect=fake_shell):
            hw = self.sp._detect_hw()
        self.assertEqual(hw, ("linux", "Ubuntu", "cuda", 64.0, "RTX 4090"))
        self.assertEqual(hw.vram_gb, "24")


if __name__ == "__main__":
    unittest.main()
