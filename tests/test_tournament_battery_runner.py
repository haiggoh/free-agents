#!/usr/bin/env python3
"""Offline tests for harness/tournament/run_battery.py. Never call real providers.

Usage: python3 tests/test_tournament_battery_runner.py [-v]
"""
import importlib.util
import json
import subprocess
import sys
import tempfile
import unittest
from unittest import mock
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
BIN = ROOT / "bin"
sys.path.insert(0, str(BIN))

RUN_BATTERY = ROOT / "harness/tournament/run_battery.py"
import tournament_suite as ts  # noqa: E402


def _load():
    """Load run_battery.py by path (importlib; SourceFileLoader.load_module is gone on 3.15)."""
    spec = importlib.util.spec_from_file_location("run_battery", RUN_BATTERY)
    assert spec is not None and spec.loader is not None
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)  # FileNotFoundError if missing — let it propagate
    return mod


class TestRunnerExists(unittest.TestCase):
    def test_module_exists(self):
        self.assertTrue(RUN_BATTERY.is_file(), f"missing {RUN_BATTERY}")


class TestHelp(unittest.TestCase):
    """Spawn-seam test: feed the real CLI entry point its real argv."""

    def test_help_runs_via_real_interpreter(self):
        r = subprocess.run([sys.executable, str(RUN_BATTERY), "--help"],
                           capture_output=True, text=True, timeout=30)
        self.assertEqual(r.returncode, 0, f"--help must exit 0, got {r.stderr[:200]}")
        self.assertIn("--api-base", r.stdout)
        self.assertIn("--api-key-file", r.stdout)


class TestLimiterRouting(unittest.TestCase):
    """NVIDIA-bound api_base consumes a limiter slot; others never do."""

    def _run(self, api_base, key_text="k"):
        mod = _load()
        calls = []

        def fake_run(cmd, **_):
            calls.append(list(cmd))
            return subprocess.CompletedProcess(cmd, 0, "", "")

        _, key = tempfile.mkstemp()
        Path(key).write_text(key_text)
        try:
            with mock.patch("subprocess.run", side_effect=fake_run), \
                 mock.patch("tournament_suite._post",
                            return_value={"choices": [{"message": {"content": "ok"}}], "usage": {}}):
                mod.main(["--api-key-file", key, "--api-base", api_base, "--model", "m",
                          "--timeout", "5", "--max-tokens", "8", "--out", tempfile.mkdtemp()])
        finally:
            try:
                Path(key).unlink()
            except OSError:
                pass
        return calls

    def test_nvidia_acquires(self):
        calls = self._run("https://integrate.api.nvidia.com/v1")
        self.assertTrue(any("acquire" in c for c in calls),
                          "NVIDIA api_base must acquire a limiter slot")

    def test_other_base_no_acquire(self):
        calls = self._run("http://127.0.0.1:4135/v1")
        self.assertFalse(any("acquire" in c for c in calls),
                           "non-NVIDIA api_base must not consume limiter slots")

    def test_missing_key_names_path(self):
        mod = _load()
        with self.assertRaises(SystemExit) as cm:
            mod.main(["--api-key-file", "/no/such/key", "--api-base", "http://x/v1", "--model", "m"])
        self.assertIn("/no/such/key", str(cm.exception))


class TestReceipts(unittest.TestCase):
    def test_http_error_continues(self):
        mod = _load()
        with tempfile.TemporaryDirectory() as d:
            out_dir = Path(d)
            out_path = out_dir / "results.json"
            out_path.write_text('{"kept": true}')
            with mock.patch.object(ts, "run_suite",
                                   return_value={"suite_sha": "deadbeef", "tasks": []}):
                mod.main(["--api-key-file", "/dev/null", "--api-base", "http://x/v1", "--model", "m",
                          "--timeout", "5", "--max-tokens", "8", "--out", str(out_dir)])
            self.assertIn("suite_sha", json.loads(out_path.read_text()),
                          "results.json holds the new run envelope")
            suffixed = [p for p in out_dir.iterdir() if p.name.startswith("results-")]
            self.assertEqual(len(suffixed), 1,
                             "re-run writes exactly one timestamped suffixed copy")
            self.assertTrue(json.loads(suffixed[0].read_text())["kept"],
                            "previous receipt preserved in the suffixed copy")


if __name__ == "__main__":
    unittest.main()
