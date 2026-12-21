#!/usr/bin/env python3
"""tests/test_loadscale.py — the load->timeout mapping used by the PTY/litellm tests.

Usage: python3 tests/test_loadscale.py [-v]
"""
import os
import subprocess
import sys
import unittest
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent))
import loadscale  # noqa: E402

# Modules whose tests spawn real processes / drive the picker PTY harness and therefore
# flake under extreme shared-box load (the 2026-11-01 pty-litellm-venv flake). They must
# carry pytest.mark.load_sensitive so `-m "not load_sensitive"` can deselect them.
# Marked tests ALSO get the limiter priority knobs by default (conftest
# _limiter_knobs_for_load_sensitive): LA_LIMITER_PRIORITY=1 + LA_LIMITER_RESERVE=0.2 (the
# lane share cap), so their requests queue-jump normal waiters instead of flaking when a
# concurrent session fills the limiter. See LimiterKnobDefaultTests below and rtc-ship.json
# "_comment_limiter_knobs" for manual/live use.
LOAD_SENSITIVE_MODULES = [
    "test_session_picker_pty.py",
    "test_picker_load_race.py",
    "test_new_features.py",
    "test_litellm_contract.py",
    "test_litellm_pipx_report.py",
    "test_litellm_trust_shim.py",
    "test_venv_durability.py",
    "test_venv_health.py",
    "test_venv_claims_bottle_backends.py",
    "test_prefill_measure.py",  # 2026-11-22 gate-load flake: real claude -p via a lane proxy
]


class LoadScaleTests(unittest.TestCase):
    def test_mapping_clamps(self):
        self.assertEqual(loadscale.scale_for(0), 1.0)
        self.assertEqual(loadscale.scale_for(1), 1.0)
        self.assertEqual(loadscale.scale_for(2), 1.0)     # idle-machine numbers stay x1
        self.assertEqual(loadscale.scale_for(8), 4.0)
        self.assertEqual(loadscale.scale_for(16), 8.0)
        self.assertEqual(loadscale.scale_for(100), 8.0)   # clamped

    def test_load_avg1_is_a_float(self):
        la = loadscale.load_avg1()
        self.assertIsInstance(la, float)
        self.assertGreaterEqual(la, 0.0)

    def test_load_avg1_reads_the_kernel_without_a_locale(self):
        # 0.67.11: macOS `sysctl -n vm.loadavg` prints '{ 6,66 … }' under a decimal-comma locale;
        # float('6,66') raised and the 1.0 fallback made EVERY load-scaled wait x1 on such a box.
        # os.getloadavg() is locale-free and spawns no subprocess (the responsiveness guard
        # calls this on the UI thread). Fails if load_avg1 ignores the kernel's own reading.
        from unittest import mock
        with mock.patch.object(loadscale.os, "getloadavg", return_value=(7.5, 3.0, 1.0)), \
                mock.patch.object(loadscale.subprocess, "run",
                                  side_effect=AssertionError("load_avg1 spawned a subprocess")):
            self.assertEqual(loadscale.load_avg1(), 7.5)

    def test_current_scale_sampled_per_call_and_in_range(self):
        s = loadscale.current_scale()
        self.assertGreaterEqual(s, 1.0)
        self.assertLessEqual(s, 8.0)
        self.assertEqual(s, loadscale.scale_for(loadscale.load_avg1()))


class LoadSensitiveMarkerTests(unittest.TestCase):
    """The load-sensitive modules must be marked, so a loaded gate can deselect them.

    RED-first contract (2026-11-01 flake waypoint): `pytest --markers` lists load_sensitive,
    every module in LOAD_SENSITIVE_MODULES collects items under -m load_sensitive and zero
    under -m "not load_sensitive". The "not" run also includes this (unmarked) file as a
    planted positive, proving the expression itself works.
    """

    HERE = Path(__file__).resolve().parent

    def _collect(self, *args):
        r = subprocess.run(
            [sys.executable, "-m", "pytest", "--collect-only", "-q", "-p", "no:cacheprovider", *args],
            capture_output=True, text=True, cwd=self.HERE, timeout=300)
        self.assertEqual(r.returncode, 0, r.stderr[-2000:])
        return r.stdout

    def test_marker_is_registered(self):
        r = subprocess.run([sys.executable, "-m", "pytest", "--markers"],
                           capture_output=True, text=True, cwd=self.HERE, timeout=300)
        self.assertIn("load_sensitive", r.stdout)

    def test_every_load_sensitive_module_carries_the_mark(self):
        out = self._collect("-m", "load_sensitive", *LOAD_SENSITIVE_MODULES)
        collected = {line.split("::")[0].split("/")[-1] for line in out.splitlines() if "::" in line}
        self.assertEqual(collected, set(LOAD_SENSITIVE_MODULES),
                         f"marked-collect mismatch; raw head: {out[:400]}")
        # M1 dispatch: a filename-set match only proves >=1 marked item per module. The mark
        # must cover EVERY item: per-module counts with and without -m must be equal.
        plain = self._collect(*LOAD_SENSITIVE_MODULES)
        def counts(text):
            c = {}
            for line in text.splitlines():
                if "::" in line:
                    m = line.split("::")[0].split("/")[-1]
                    c[m] = c.get(m, 0) + 1
            return c
        self.assertEqual(counts(plain), counts(out),
                         "every item of each LOAD_SENSITIVE_MODULES module must carry the mark")

    def test_not_load_sensitive_deselects_all_of_them(self):
        out = self._collect("-m", "not load_sensitive", *LOAD_SENSITIVE_MODULES, "test_loadscale.py")
        collected = {line.split("::")[0].split("/")[-1] for line in out.splitlines() if "::" in line}
        self.assertNotIn(set(LOAD_SENSITIVE_MODULES) & collected, collected)
        # planted positive: this unmarked module must still collect — otherwise the
        # "not" expression deselected everything and the assertion above is vacuous
        self.assertIn("test_loadscale.py", collected, out[:400])

    def test_the_gate_itself_deselects_load_sensitive(self):
        # waypoint gate-runs-on-a-loaded-shared: the marker only helps if the SHIP GATE
        # runs with -m "not load_sensitive" — rtc-ship.json's test_cmd is that command.
        import json
        cfg = json.loads((self.HERE.parent / "rtc-ship.json").read_text())
        cmd = cfg.get("test_cmd", "")
        self.assertIn("-m", cmd)
        self.assertIn("not load_sensitive", cmd.replace('"', "'"),
                      "rtc-ship.json test_cmd must deselect load_sensitive for a loaded gate")
        self.assertIn("os.getloadavg", cmd,
                      "workers must stay load-derived (0.92.1: 12 -> 6 at loadavg1 >= 10; both "
                      "0.92.1 gates lost subprocess-timing tests and xdist workers to contention)")

    def test_preflight_venv_gates_also_deselect_load_sensitive(self):
        # Same waypoint: the venv gates (litellm/picker) run files that CONTAIN load_sensitive
        # tests; without their own -m filter those marked tests run in the gate and flaked on
        # the loaded shared box (2026-11-12: litellm contract + picker PTY tests failed the
        # pre-flight gates while the main gate deselected them).
        pf = (self.HERE.parent / ".rtc" / "pre-flight.sh").read_text()
        self.assertIn("not load_sensitive", pf.replace('"', "'"),
                      ".rtc/pre-flight.sh must deselect load_sensitive like the main gate")

    def test_memguard_late_restore_flake_is_marked(self):
        # Flaked in a loaded full-suite run 2026-11-03 (passes alone in 1.7s): marked so the
        # gate deselects exactly this test — NOT the whole module, the rest still gates.
        out = self._collect("-m", "load_sensitive", "test_memguard_inject.py")
        names = {line.split("::")[-1].split("[")[0] for line in out.splitlines() if "::" in line}
        self.assertEqual(names, {"test_late_restore_is_waited_for_and_never_restashed",
                                 "test_8_keybindings_remap",
                                 "test_keystroke_in_the_last_moment_aborts_before_any_key"},
                         out[:400])  # 2026-11-22 + 2026-12-21 (0.92.1 gate) flakes added
        out2 = self._collect("-m", "not load_sensitive", "test_memguard_inject.py")
        modules = {line.split("::")[0].split("/")[-1] for line in out2.splitlines() if "::" in line}
        self.assertIn("test_memguard_inject.py", modules, "the rest of the module must still collect")
        names2 = {line.split("::")[-1].split("[")[0] for line in out2.splitlines() if "::" in line}
        self.assertEqual(names2 & {"test_late_restore_is_waited_for_and_never_restashed",
                                   "test_8_keybindings_remap",
                                   "test_keystroke_in_the_last_moment_aborts_before_any_key"},
                         set(), "every marked test must drop from the not-load_sensitive run")

    def test_2026_11_22_gate_load_flakes_are_marked(self):
        # Flaked in the 2026-11-22 loaded gate (waypoint full-suite-load-flakes-seen; each passes
        # alone): individually marked so the gate deselects exactly these, not their modules.
        # Mutation check: unmark one of these -> this test goes RED.
        marked = {
            "test_memguard_inject.py": ["test_8_keybindings_remap"],
            "test_setup_api_keys.py": [
                "test_reject_multiline_commands_quotes_and_bad_account_id",
                "test_multiline_paste_is_rejected_and_trailing_clipboard_newline_is_accepted",
                "test_bracketed_paste_advances_without_enter_and_returns_to_picker",
            ],
            "test_rate_limiter_mixed.py": ["test_old_and_new_processes_share_one_file"],
            # this test spawns a nested pytest over the flaked files — it must itself be
            # deselected by the gate (code-review 0.63.3): never run inside the loaded gate
            "test_loadscale.py": ["test_marked_2026_11_22_flakes_pass_when_run_explicitly"],
        }
        for mod, names in marked.items():
            out = self._collect("-m", "load_sensitive", mod)
            ids = {line.split("::")[-1].split("[")[0] for line in out.splitlines() if "::" in line}
            for n in names:
                self.assertIn(n, ids, f"{mod}::{n} not collected under -m load_sensitive: {out[:300]}")
            out2 = self._collect("-m", "not load_sensitive", mod)
            ids2 = {line.split("::")[-1].split("[")[0] for line in out2.splitlines() if "::" in line}
            mods2 = {line.split("::")[0].split("/")[-1] for line in out2.splitlines() if "::" in line}
            for n in names:
                self.assertNotIn(n, ids2, f"{mod}::{n} still collected under 'not load_sensitive'")
            self.assertIn(mod, mods2, f"the rest of {mod} must still collect under the gate expression")

    @pytest.mark.load_sensitive  # nested pytest over the flaked files — gate must deselect this
    def test_marked_2026_11_22_flakes_pass_when_run_explicitly(self):
        # M1 dispatch: collect-only proves the mark, not the pass. Actually RUN the marked
        # tests under -m load_sensitive (they passed in isolation on 2026-11-22; marked must
        # not mean silently skipped or broken).
        mods = ["test_memguard_inject.py", "test_setup_api_keys.py",
                "test_rate_limiter_mixed.py", "test_prefill_measure.py"]
        r = subprocess.run([sys.executable, "-m", "pytest", "-q", "-m", "load_sensitive",
                            "-p", "no:cacheprovider", *mods],
                           capture_output=True, text=True, cwd=self.HERE, timeout=900)
        self.assertEqual(r.returncode, 0, r.stdout[-2000:] + r.stderr[-2000:])
        self.assertIn("passed", r.stdout.splitlines()[-1])


class LimiterKnobDefaultTests(unittest.TestCase):
    """0.50.4: tests marked `load_sensitive` get the rate-limiter priority knobs BY DEFAULT,
    so they don't flake when a concurrent session hammers the shared limiter.

    The knobs (bin/rate_limiter.py, shipped 0.50.1):
      LA_LIMITER_PRIORITY=1   this process registers its requests in the priority lane
                              (queue-jump over normal waiters under contention).
      LA_LIMITER_RESERVE=0.2  lane SHARE CAP: while normal waiters are queued, priority grants
                              are capped at max(1, round(0.2*limit)) in the rolling window;
                              with no normal waiters the cap does not bind. Default 0.2.
    Manual / live-session use (NOT needed for marked tests — conftest sets it):
      LA_LIMITER_PRIORITY=1 in the env of the priority process, or
      python3 bin/rate_limiter.py set-owner <session-id> --priority [--rpm-scale 0.2]
      python3 bin/rate_limiter.py owners    # who is eating the bucket
      python3 bin/rate_limiter.py probe     # my bucket's external occupancy
    Also documented in rtc-ship.json "_comment_limiter_knobs".
    """

    @pytest.mark.load_sensitive
    def test_marked_test_gets_reserve_and_priority_by_default(self):
        self.assertEqual(os.environ.get("LA_LIMITER_RESERVE"), "0.2")
        self.assertEqual(os.environ.get("LA_LIMITER_PRIORITY"), "1")

    def test_unmarked_test_gets_neither_knob(self):
        self.assertNotIn("LA_LIMITER_RESERVE", os.environ)
        self.assertNotIn("LA_LIMITER_PRIORITY", os.environ)


if __name__ == "__main__":
    unittest.main()
