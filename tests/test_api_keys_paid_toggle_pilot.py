#!/usr/bin/env python3
"""API Keys Setup: the paid-providers toggle is a top-level ON/OFF row, rendered in the real
picker (user 2026-12-04) — beside Back, below the provider harmonica, not one of its entries.

Delivery-level: drives the Textual app with the pilot (picker venv), reads what is ON SCREEN.
"""
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from picker_harness import PilotCase  # noqa: E402


class PaidToggleOnScreen(PilotCase):
    def test_toggle_row_renders_below_the_harmonica_and_flips_the_list(self):
        seen = {}

        async def scenario(app, pilot, h):
            layout = app.query_one("#layout")
            order = [c.id for c in layout.children]
            seen["pane_below_rows"] = order.index("actions") > order.index("rows")
            acts = h.labels("actions")
            seen["acts_before"] = acts
            seen["rows_before"] = h.labels("rows")
            # The provider search owns typed letters on this screen, so a user reaches the row
            # the way the arrows do: focus the nav pane, highlight the toggle, then Enter / ←.
            from textual.widgets import OptionList
            pane = app.query_one("#actions", OptionList)
            pane.focus()
            pane.highlighted = next(i for i, a in enumerate(acts) if "Paid providers" in a)
            await h.press("enter")
            seen["acts_after"] = h.labels("actions")
            seen["rows_after"] = h.labels("rows")
            await h.press("left")
            seen["rows_again"] = h.labels("rows")

        self.run_picker(scenario, start="api_keys")
        toggle = [a for a in seen["acts_before"] if "Paid providers" in a]
        self.assertEqual(len(toggle), 1, seen["acts_before"])
        self.assertIn("OFF", toggle[0])
        self.assertIn("○", toggle[0], "binary toggle knob drawn in its OFF position")
        i_t = seen["acts_before"].index(toggle[0])
        # Plan A Task 7: the paid-fallback opt-in row sits directly ABOVE this toggle, which
        # stays right above Back (0.70.0, user 2026-12-04)
        self.assertIn("Allow paid models as fallback", seen["acts_before"][i_t - 1])
        self.assertIn("Back", seen["acts_before"][i_t + 1], "the toggle sits right above Back")
        self.assertTrue(seen["pane_below_rows"], "nav pane (toggle + Back) is below the harmonica")
        self.assertFalse(any("Paid providers" in r for r in seen["rows_before"]),
                         "no harmonica entry for the toggle")
        self.assertFalse(any("Mistral" in r for r in seen["rows_before"]), "paid hidden by default")
        self.assertTrue(any("ON" in a and "●" in a and "Paid providers" in a for a in seen["acts_after"]),
                        seen["acts_after"])
        self.assertTrue(any("Mistral" in r for r in seen["rows_after"]), seen["rows_after"])
        self.assertFalse(any("Mistral" in r for r in seen["rows_again"]))


if __name__ == "__main__":
    unittest.main()
