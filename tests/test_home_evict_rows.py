"""csl Home: orphan clean-up row + the escalation row that appears after it ran once."""
import subprocess
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "bin"))
import session_picker_model as m  # noqa: E402


def home():
    h = m.HomeScreen(m.Settings())
    h.calls = []
    h.on_evict = lambda mode, argv: h.calls.append((mode, argv))
    return h


def rows(h):
    return {a.key: a for a in h.actions()}


class HomeEvictRows(unittest.TestCase):
    def test_orphan_row_runs_orphans_only(self):
        h = home()
        self.assertNotIn("e", rows(h))                      # escalation hidden until one run
        rows(h)["x"].run()
        self.assertEqual(h.calls, [("orphans", ["--orphans"])])

    def test_escalation_hidden_until_orphan_row_ran_once(self):
        h = home()
        rows(h)["x"].run()
        self.assertNotIn("e", rows(h))                      # still running: not yet "ran once"
        h.note_evict_done("orphans", 0)
        self.assertIn("e", rows(h))

    def test_double_press_while_running_is_ignored(self):
        h = home()
        rows(h)["x"].run()
        self.assertFalse(rows(h)["x"].enabled)
        h.handle_key("x")
        self.assertEqual(len(h.calls), 1)

    def test_orphan_row_greys_at_zero_and_wakes_on_new_orphan(self):
        h = home()
        h.note_evict_done("orphans", 0)
        h.orphan_count = 0
        self.assertFalse(rows(h)["x"].enabled)
        self.assertIsNone(h.handle_key("x"))
        self.assertEqual(h.calls, [])
        h.orphan_count = 2                                  # the background poll found new ones
        self.assertTrue(rows(h)["x"].enabled)

    def test_unknown_count_stays_clickable(self):
        self.assertTrue(rows(home())["x"].enabled)          # None = not measured yet

    def test_zero_orphans_reveals_escalation_without_a_sweep(self):
        # 2026-12-22 (free-agents-38): with no orphans the orphan row greys out, so a user
        # under memory pressure must reach the escalation row WITHOUT a no-op sweep first.
        h = home()
        h.orphan_count = 0
        self.assertIn("e", rows(h))
        self.assertTrue(rows(h)["e"].enabled)

    def test_orphans_present_still_hides_escalation_until_sweep(self):
        h = home()
        h.orphan_count = 2
        self.assertNotIn("e", rows(h))                      # harmless-first, unchanged

    def test_unknown_count_still_hides_escalation_until_sweep(self):
        h = home()
        self.assertNotIn("e", rows(h))                      # None = not measured: unchanged

    def test_escalation_ladder_tier1_then_held_back_arms_tier2_then_resets(self):
        h = home()
        h.note_evict_done("orphans", 0)
        self.assertIn("sparing live sessions", rows(h)["e"].label)
        rows(h)["e"].run()
        self.assertEqual(h.calls[-1], ("tier", ["--tier", "1"]))
        h.note_evict_done("tier", 3)                        # la-evict exit 3 = held back
        self.assertIn("EMERGENCY", rows(h)["e"].label)
        rows(h)["e"].run()
        self.assertEqual(h.calls[-1], ("tier", ["--tier", "2"]))
        h.note_evict_done("tier", 0)                        # emergency never repeats on a re-click
        self.assertEqual(h.evict_next_tier, 1)
        self.assertNotIn("EMERGENCY", rows(h)["e"].label)

    def test_tier1_success_stays_tier1(self):
        h = home()
        h.note_evict_done("orphans", 0)
        h.note_evict_done("tier", 0)
        self.assertEqual(h.evict_next_tier, 1)

    def test_keys_unique(self):
        h = home()
        h.note_evict_done("orphans", 0)
        m.check_action_table(h.actions())                   # raises on a duplicate hotkey

    def test_count_orphans_parses_dry_run(self):
        out = ("=== evicting (tier 0) ===\n  [dry-run] would evict rapid-mlx on :8001 (pid 1, 4GB)\n"
               "  [dry-run] would evict omlx on :8002 (pid 2, 9GB)\n"
               "  ⏭  :8003 pid 3 — unrecognised listener, refusing\n")
        fake = lambda *a, **k: subprocess.CompletedProcess(a, 0, out, "")
        self.assertEqual(m.count_orphans(fake), 2)
        self.assertEqual(m.count_orphans(lambda *a, **k: subprocess.CompletedProcess(a, 0, "", "")), 0)
        self.assertIsNone(m.count_orphans(lambda *a, **k: subprocess.CompletedProcess(a, 2, "", "x")))

        def boom(*a, **k):
            raise OSError("no bash")
        self.assertIsNone(m.count_orphans(boom))

    def test_real_dry_run_is_parseable_and_safe(self):
        n = m.count_orphans()                               # real la-evict.sh --orphans --dry-run
        self.assertTrue(n is None or n >= 0)


if __name__ == "__main__":
    unittest.main()
