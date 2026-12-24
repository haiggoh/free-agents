#!/usr/bin/env python3
"""tests/test_picker_pointer_0680.py — pointing-hand pointer over clickables.

User 2026-11-30: "I often don't notice that I can click with the mouse." The picker asks the
terminal for a pointing hand (OSC 22) over every enabled option row and for the normal
pointer elsewhere (separators, disabled rows, blank space); Apple Terminal ignores the
sequence silently, OSC-22 terminals (Ghostty, kitty) show the hand.

Asserts the escapes the App actually WRITES to the driver: finger on live rows, normal
pointer on the rest, one escape per change (never per mouse move), and a reset to the
normal pointer when the app exits WHILE the finger shows. Mutation anchors: dropping the
`option.disabled` check, or the Unmount reset -> red.

Usage: <picker venv>/bin/python -m pytest tests/test_picker_pointer_0680.py -q
"""
import os
import sys
import unittest
import unittest.mock
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "bin"))
sys.path.insert(0, str(ROOT / "tests"))
from picker_harness import PilotCase  # noqa: E402

try:
    import textual  # noqa: F401
except ImportError:
    textual = None


FINGER, NORMAL = "\x1b]22;pointer\x07", "\x1b]22;default\x07"


@unittest.skipUnless(textual is not None, "picker venv missing: run under the picker venv python")
class PickerPointer(PilotCase):
    # load_sensitive: drives the real picker in a pilot process; 0.92.1 gate flaked the family at load ~21-27
    @pytest.mark.load_sensitive
    def test_finger_on_live_rows_normal_elsewhere_reset_on_exit(self):
        sent = []
        result = {}

        async def scenario(app, pilot, h):
            real = app._driver.write

            def write(data):
                if "\x1b]22;" in data:
                    sent.append(data)
                return real(data)
            app._driver.write = write
            ol = app.screen.query_one("#actions")  # home menu; #rows is empty on home
            seen = {True: 0, False: 0}
            live_y = None
            for y in range(ol.size.height):
                await pilot.hover(ol, offset=(4, y))
                await pilot.pause()
                idx = ol._mouse_hovering_over
                live = idx is not None and not ol.get_option_at_index(idx).disabled
                seen[live] += 1
                if live:
                    live_y = y
                want = "pointer" if live else "default"
                self.assertEqual(app.pointer_shape, want, f"line {y} option {idx}")
            self.assertTrue(seen[True] and seen[False], f"home lacks live rows or blank lines: {seen}")
            n = len(sent)
            await pilot.hover(ol, offset=(4, live_y))
            await pilot.pause()
            await pilot.hover(ol, offset=(5, live_y))  # same row, another column
            await pilot.pause()
            self.assertLessEqual(len(sent) - n, 1, "escape re-sent without a shape change")
            self.assertEqual(sent[-1], FINGER)
            result["ok"] = True

        self.run_picker(scenario)
        self.assertTrue(result.get("ok"), "scenario did not finish")
        self.assertIn(FINGER, sent)
        self.assertEqual(sent[-1], NORMAL, f"finger not reset on exit: {sent[-3:]}")

    # load_sensitive: drives the real picker in a pilot process; 0.92.1 gate flaked the family at load ~21-27
    @pytest.mark.load_sensitive
    def test_killswitch_writes_no_escapes(self):
        """LA_PICKER_POINTER=0 suppresses every OSC 22 write (Apple Terminal supports no
        cursor-shape protocol, so nothing should be emitted there at all)."""
        sent = []
        result = {}

        async def scenario(app, pilot, h):
            real = app._driver.write

            def write(data):
                if "\x1b]22;" in data:
                    sent.append(data)
                return real(data)

            app._driver.write = write
            ol = app.screen.query_one("#actions")
            for y in range(min(6, ol.size.height)):
                await pilot.hover(ol, offset=(4, y))
                await pilot.pause()
            result["ok"] = True

        with unittest.mock.patch.dict(os.environ, {"LA_PICKER_POINTER": "0"}):
            self.run_picker(scenario)
        self.assertTrue(result.get("ok"), "scenario did not finish")
        self.assertEqual(sent, [], "LA_PICKER_POINTER=0 must suppress all OSC 22 writes")


if __name__ == "__main__":
    unittest.main()
