#!/usr/bin/env python3
"""Plan A Task 7: the paid-fallback opt-in row and its consent screen in the real picker.

Delivery-level: drives the Textual app with the pilot (picker venv) and reads what is ON SCREEN.
Every run uses the harness's tmp FREE_AGENTS_CONFIG_DIR (Do-not D5): the live settings file is
never read or written. Turning ON asks first and saves only on "Yes"; Escape and "No" keep it
OFF; turning OFF needs no consent; the display switch above it never enables paid fallback.
"""
import json
import os
import sys
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent))
sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "bin"))
from picker_harness import PilotCase  # noqa: E402

ROW = "💳 Allow paid models as fallback when free lanes are blocked:"


def _enabled():
    import paid_lane_policy
    return paid_lane_policy.paid_fallback_enabled()


async def _activate(app, h, needle):
    """Reach a nav-pane row the way the arrows do (the provider search owns typed letters)."""
    from textual.widgets import OptionList
    pane = app.query_one("#actions", OptionList)
    pane.focus()
    pane.highlighted = next(i for i, a in enumerate(h.labels("actions")) if needle in a)
    await h.press("enter")


class PaidFallbackOptIn(PilotCase):
    def test_row_directly_above_paid_providers_row(self):
        """Beside the display switch, above it: that switch keeps its 0.70.0 place right above
        Back (user 2026-12-04), and the two paid rows stay together (spec: one place)."""
        seen = {}

        async def scenario(app, pilot, h):
            seen["acts"] = h.labels("actions")

        self.run_picker(scenario, start="api_keys")
        acts = seen["acts"]
        i_paid = next(i for i, a in enumerate(acts) if "Paid providers" in a)
        self.assertIn(ROW, acts[i_paid - 1], acts)
        self.assertTrue(acts[i_paid - 1].rstrip().endswith("OFF"), acts[i_paid - 1])
        self.assertIn("Back", acts[i_paid + 1], acts)

    def test_turning_on_shows_consent_first(self):
        seen = {}

        async def scenario(app, pilot, h):
            await _activate(app, h, ROW)
            await h.wait_panel("Allow paid models as fallback?")
            seen["panel"] = h.panel_text()
            seen["saved_while_open"] = _enabled()
            await h.press("escape")

        self.run_picker(scenario, start="api_keys")
        self.assertFalse(seen["saved_while_open"], "nothing is saved before the answer")
        p = seen["panel"]
        for line in ("When every free lane is blocked, free-agents may send the dispatch to:",
                     "Meta Muse Ember 1.1 — $0.07 in / $0.35 out per million tokens "
                     "(about $0.002 for a typical QC dispatch)",
                     "These requests bill YOUR own account with that provider "
                     "(Meta Model API, pay-as-you-go).",
                     "Free lanes are always tried first. Turn this off any time with the same row.",
                     "No", "Yes, allow paid fallback"):
            self.assertIn(line, p, p)
        choices = p.splitlines()[-2:]
        self.assertEqual(choices[0].strip(), "No", "Enter answers the first choice: the safe one")

    def test_escape_and_no_keep_it_off(self):
        seen = {}

        async def scenario(app, pilot, h):
            await _activate(app, h, ROW)
            await h.wait_panel("Allow paid models as fallback?")
            await h.press("escape")
            seen["after_escape"] = (_enabled(), h.labels("actions"))
            await _activate(app, h, ROW)
            await h.wait_panel("Allow paid models as fallback?")
            await h.press("enter")                       # the highlighted first choice: No
            seen["after_no"] = (_enabled(), h.labels("actions"))

        self.run_picker(scenario, start="api_keys")
        for key in ("after_escape", "after_no"):
            on, acts = seen[key]
            self.assertFalse(on, key)
            self.assertTrue(any(ROW in a and a.rstrip().endswith("OFF") for a in acts), (key, acts))

    def test_yes_saves_on(self):
        seen = {}

        async def scenario(app, pilot, h):
            await _activate(app, h, ROW)
            await h.wait_panel("Allow paid models as fallback?")
            await h.press("down", "enter")                # the second choice: Yes
            seen["acts"] = h.labels("actions")

        self.run_picker(scenario, start="api_keys")
        self.assertTrue(_enabled(), "saved through the real settings file (tmp config dir)")
        doc = json.loads((Path(self.cfg) / "session-menu.local.json").read_text())
        self.assertIs(doc["local_registry"]["paid_fallback_models"], True, doc)
        self.assertTrue(any(ROW in a and a.rstrip().endswith("ON") for a in seen["acts"]), seen["acts"])

    def test_turning_off_needs_no_consent(self):
        import session_menu_state as sms
        self.assertIsNone(sms.save_local_registry(self.cfg, {"paid_fallback_models": True}))
        seen = {}

        async def scenario(app, pilot, h):
            seen["before"] = h.labels("actions")
            await _activate(app, h, ROW)
            await h.settle(0.5)
            seen["panel"] = h.panel()
            seen["after"] = h.labels("actions")

        self.run_picker(scenario, start="api_keys")
        self.assertTrue(any(ROW in a and a.rstrip().endswith("ON") for a in seen["before"]))
        self.assertIsNone(seen["panel"], "turning OFF asks nothing")
        self.assertFalse(_enabled())
        self.assertTrue(any(ROW in a and a.rstrip().endswith("OFF") for a in seen["after"]))

    def test_consent_lists_every_paid_entry(self):
        roster = json.loads((Path(__file__).resolve().parent.parent / "config"
                             / "dispatch-preferences.json").read_text())
        roster["order"].append({"id": "fake-paid-two", "kind": "remote", "provider": "fakep",
                                "model": "fp2", "display": "Fake Paid Two (paid)", "paid": True,
                                "price_per_mtok": {"in": 0.5, "out": 1.0}})
        prefs = Path(self.cfg) / "prefs-two-paid.json"
        prefs.write_text(json.dumps(roster))
        seen = {}

        async def scenario(app, pilot, h):
            await _activate(app, h, ROW)
            await h.wait_panel("Allow paid models as fallback?")
            seen["panel"] = h.panel_text()
            await h.press("escape")

        with mock.patch.dict(os.environ, {"FA_DISPATCH_PREFS": str(prefs)}):
            self.run_picker(scenario, start="api_keys")
        self.assertIn("Meta Muse Ember 1.1", seen["panel"])
        self.assertIn("Fake Paid Two — $0.50 in / $1.00 out", seen["panel"])

    def test_display_switch_leaves_the_opt_in_off(self):
        """Review Focus 4 at the UI: showing paid providers is not consent to pay."""
        seen = {}

        async def scenario(app, pilot, h):
            await _activate(app, h, "Paid providers")
            seen["acts"] = h.labels("actions")

        self.run_picker(scenario, start="api_keys")
        self.assertTrue(any("Paid providers" in a and "ON" in a for a in seen["acts"]), seen["acts"])
        self.assertFalse(_enabled())
        self.assertTrue(any(ROW in a and a.rstrip().endswith("OFF") for a in seen["acts"]), seen["acts"])


if __name__ == "__main__":
    unittest.main()
