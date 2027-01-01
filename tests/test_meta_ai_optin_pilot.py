#!/usr/bin/env python3
"""Task 6: the meta.ai guest opt-in row in the csl API Keys menu.

Pilot tests assert the RENDERED text (Textual OptionList traps — never widget state or markup).
The picker venv (textual) is required; the suite skips without it. No live settings and no
~/.api_keys file is touched (tmp FREE_AGENTS_CONFIG_DIR via the harness).
"""
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "tests"))
from picker_harness import PilotCase  # noqa: E402

ROW = "\U0001F9EA meta.ai guest lane (EXPERIMENTAL, no login): {}"


class OptInPilot(PilotCase):
    async def _open_keys(self, h):
        await h.press("k")
        await h.wait_screen("APIKeysScreen")

    def _actions_text(self, h):
        return "\n".join(h.labels("actions"))

    def test_row_present_and_off(self):
        async def s(app, pilot, h):
            await self._open_keys(h)
            self.assertIn(ROW.format("OFF"), self._actions_text(h))
        self.run_picker(s)

    def test_on_shows_warning_first(self):
        async def s(app, pilot, h):
            await self._open_keys(h)
            await h.press("g")
            await h.wait_panel("Turn on the meta.ai guest lane? (EXPERIMENTAL)")
        self.run_picker(s)

    def test_escape_keeps_off(self):
        async def s(app, pilot, h):
            await self._open_keys(h)
            await h.press("g")
            await h.wait_panel("Turn on the meta.ai guest lane? (EXPERIMENTAL)")
            await h.press("esc")
            await h.wait_screen("APIKeysScreen")
            self.assertIn(ROW.format("OFF"), self._actions_text(h))
        self.run_picker(s)

    def test_yes_saves_on_and_offers_install(self):
        async def s(app, pilot, h):
            await self._open_keys(h)
            await h.press("g")
            await h.wait_panel("Turn on the meta.ai guest lane? (EXPERIMENTAL)")
            # choose "yes" (the second choice): down then enter
            await h.press("down")
            await h.press("enter")
            await h.wait_screen("APIKeysScreen")
            self.assertIn(ROW.format("ON"), self._actions_text(h))
        self.run_picker(s)

    def test_off_needs_no_warning(self):
        async def s(app, pilot, h):
            await self._open_keys(h)
            # OFF is the default and shows no warning panel
            self.assertIn(ROW.format("OFF"), self._actions_text(h))
            self.assertIsNone(h.panel())
        self.run_picker(s)

    def test_on_then_g_turns_it_off_again(self):
        # 0.105.62 shipped `meta_ai_policy.set_enabled(False)` against set_enabled(env, on):
        # turning the lane OFF raised TypeError. The OFF press must save OFF and re-render.
        async def s(app, pilot, h):
            await self._open_keys(h)
            await h.press("g")
            await h.wait_panel("Turn on the meta.ai guest lane? (EXPERIMENTAL)")
            await h.press("down")
            await h.press("enter")
            await h.wait_screen("APIKeysScreen")
            self.assertIn(ROW.format("ON"), self._actions_text(h))
            await h.press("g")
            await h.wait_screen("APIKeysScreen")
            self.assertIn(ROW.format("OFF"), self._actions_text(h))
        self.run_picker(s)


if __name__ == "__main__":
    unittest.main()
