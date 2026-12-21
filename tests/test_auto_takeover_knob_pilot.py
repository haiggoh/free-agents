#!/usr/bin/env python3
"""REPRO (2026-12-15): the auto-launch row's knob must match the label's ON/OFF state
after a toggle. The label is rebuilt fresh every render, so the knob — drawn from the
same render — must never disagree with it (user screenshot: label ON, knob at OFF).

Delivery-level: drives the real picker with the pilot, reads what is ON SCREEN.
Run: picker-venv python -m pytest tests/test_auto_takeover_knob_pilot.py -q
"""
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from picker_harness import PilotCase  # noqa: E402


def _row(labels):
    for a in labels:
        if "Auto-launch a free successor" in a:
            return a
    raise AssertionError(f"auto-launch row not rendered; labels: {labels!r}")


class AutoTakeoverKnob(PilotCase):
    def test_knob_matches_label_after_toggles(self):
        seen = {}

        async def scenario(app, pilot, h):
            sm = app.screen_model
            sm.settings_collapsed = False       # expand "Advanced" so the row renders (as in the screenshot)
            app.render_model()
            await h.settle()
            seen["before"] = _row(h.labels("actions"))      # default ON
            await h.press("i")
            seen["after_off"] = _row(h.labels("actions"))
            await h.press("i")
            seen["after_on"] = _row(h.labels("actions"))

        self.run_picker(scenario, start="remote")
        b, off, on = seen["before"], seen["after_off"], seen["after_on"]
        self.assertIn("ON", b, b)
        self.assertIn("●", b, f"knob must be ON when the label says ON: {b!r}")
        self.assertNotIn("○", b, f"off-position knob with an ON label: {b!r}")
        self.assertIn("OFF", off, off)
        self.assertIn("○", off, f"knob must be OFF when the label says OFF: {off!r}")
        self.assertIn("ON", on, on)
        self.assertIn("●", on, f"knob must flip back ON with the label: {on!r}")
        self.assertNotIn("○", on, f"stale off-position knob after re-enabling: {on!r}")


if __name__ == "__main__":
    unittest.main()
