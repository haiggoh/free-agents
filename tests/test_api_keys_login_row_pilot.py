#!/usr/bin/env python3
"""Plan A Task 4 — the "Antigravity (Google sign-in)" row in the csl API Keys menu.

Pilot tests assert the RENDERED text (memory: Textual OptionList traps — never widget
state or markup). agy is stubbed at the agy_client seam; the real `agy login` is never
run (D1) and no live settings or ~/.api_keys file is touched (D5: harness tmp dirs).
"""
import sys
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent))
from picker_harness import PilotCase  # noqa: E402

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "bin"))

import agy_client  # noqa: E402
import session_picker_model as m  # noqa: E402

EC = m.ec  # the emoji constants the labels must reuse


def _status(state, pct=None):
    return agy_client.UsageStatus(state, pct, None, "")


class LoginRowPilot(PilotCase):
    """The agy group: label from the login status, items Sign in / Install, no Add key."""

    async def _open_keys(self, h):
        await h.press("k")
        await h.wait_screen("APIKeysScreen")

    def _rows(self, h):
        return "\n".join(h.labels("rows"))

    def test_ready_label_shows_weekly_pct(self):
        async def s(app, pilot, h):
            with mock.patch.object(agy_client, "usage_cached", return_value=_status("ready", 94)):
                await self._open_keys(h)
            self.assertIn(
                f"Antigravity (Google sign-in): {EC.EMOJI_OK_STR} Ready (94% of the weekly quota left)",
                self._rows(h))
        self.run_picker(s)

    def test_not_signed_in_label(self):
        async def s(app, pilot, h):
            with mock.patch.object(agy_client, "usage_cached", return_value=_status("not_signed_in")):
                await self._open_keys(h)
            self.assertIn(f"Antigravity (Google sign-in): {EC.EMOJI_KEY_STR} Not signed in",
                          self._rows(h))
        self.run_picker(s)

    def test_not_eligible_label(self):
        async def s(app, pilot, h):
            with mock.patch.object(agy_client, "usage_cached", return_value=_status("not_eligible")):
                await self._open_keys(h)
            # ⚠️ is a narrow base + VS16 that draws TWO columns, so the picker's spacing rule
            # (test_narrow_vs16_emoji_get_two_spaces) puts two spaces after it — with one, the
            # terminal paints the gap over and the screen would read "⚠️Not eligible"
            self.assertIn(
                f"Antigravity (Google sign-in): {EC.EMOJI_WARNING_STR}  "
                "Not eligible: verify your Google account in the browser",
                self._rows(h))
        self.run_picker(s)

    def test_not_installed_label_and_install_item(self):
        async def s(app, pilot, h):
            with mock.patch.object(agy_client, "agy_bin", return_value=None):
                await self._open_keys(h)
                await h.open_group("agy")
            rows = self._rows(h)
            self.assertIn("Antigravity (Google sign-in): 📦 Not installed", rows)
            self.assertIn("brew install --cask antigravity-cli", rows)
        self.run_picker(s)

    def test_could_not_check_label(self):
        async def s(app, pilot, h):
            with mock.patch.object(agy_client, "usage_cached", return_value=_status("unreachable")):
                await self._open_keys(h)
            self.assertIn("Antigravity (Google sign-in): ❔ Could not check", self._rows(h))
        self.run_picker(s)

    def test_install_item_only_when_missing(self):
        async def s(app, pilot, h):
            with mock.patch.object(agy_client, "agy_bin", return_value="/usr/local/bin/agy"):
                await self._open_keys(h)
                await h.open_group("agy")
                self.assertNotIn("brew install --cask antigravity-cli", self._rows(h))
            with mock.patch.object(agy_client, "agy_bin", return_value=None):
                app.screen_model._rebuild_groups()
                app.render_model()
                await pilot.pause(0.3)
                await h.open_group("agy")   # the rebuild collapsed it again
            self.assertIn("brew install --cask antigravity-cli", self._rows(h))
        self.run_picker(s)

    def test_sign_in_runs_agy_login_and_refreshes_status(self):
        async def s(app, pilot, h):
            statuses = iter([_status("not_signed_in"), _status("ready", 93)])
            with mock.patch.object(agy_client, "usage_cached",
                                   side_effect=lambda env: next(statuses)):
                await self._open_keys(h)
                await h.open_group("agy")
                self.assertIn("Not signed in", self._rows(h))
                with mock.patch.object(app, "run_child") as child:
                    await h.goto_row("item", "login:agy")
                    await h.press("enter")
                    await pilot.pause(0.4)
            # the agy the status row resolved (conftest's AGY_BIN stub), never a bare PATH agy
            import os
            child.assert_called_once_with((os.environ["AGY_BIN"], "login"))
            # the status was re-read after the sign-in child returned
            self.assertIn(f"{EC.EMOJI_OK_STR} Ready (93% of the weekly quota left)",
                          self._rows(h))
        self.run_picker(s)

    def test_sign_in_runs_the_resolved_agy_and_rereads_the_live_status(self):
        """M2 review F1 + F2: Sign in runs the agy that AGY_BIN resolves (not a bare PATH
        `agy`), and the status after it is read LIVE, not from the 120/600 s cache that the
        pre-login render wrote. Real usage_cached + the fixture stub; only run_child is mocked."""
        import os
        import tempfile
        stub = str(ROOT / "tests" / "fixtures" / "agy-stub.sh")
        td = tempfile.mkdtemp(prefix="fa-m2-")
        env = {"AGY_BIN": stub, "AGY_STUB_LOG": os.path.join(td, "log"),
               "FA_STATE_DIR": os.path.join(td, "state"), "AGY_STUB_USAGE": "not_eligible"}

        async def s(app, pilot, h):
            with mock.patch.dict(os.environ, env):
                await self._open_keys(h)
                await h.open_group("agy")
                self.assertIn("Not eligible", self._rows(h))

                def login(argv, *a, **k):
                    os.environ["AGY_STUB_USAGE"] = "ready"   # the sign-in fixed the account
                with mock.patch.object(app, "run_child", side_effect=login) as child:
                    await h.goto_row("item", "login:agy")
                    await h.press("enter")
                    await pilot.pause(0.4)
                child.assert_called_once()
                self.assertEqual(tuple(child.call_args.args[0]), (stub, "login"))
                self.assertIn(f"{EC.EMOJI_OK_STR} Ready (98% of the weekly quota left)",
                              self._rows(h))
        self.run_picker(s)

    def test_login_row_has_no_add_key_item(self):
        async def s(app, pilot, h):
            with mock.patch.object(agy_client, "usage_cached", return_value=_status("ready", 90)):
                await self._open_keys(h)
            self.assertNotIn("Add Antigravity (Google sign-in) key", self._rows(h))
        self.run_picker(s)

    def test_gemini_key_row_unchanged(self):
        async def s(app, pilot, h):
            with mock.patch.object(agy_client, "usage_cached", return_value=_status("ready", 90)):
                await self._open_keys(h)
                await h.open_group("gemini")
            self.assertIn("Add Google Gemini key", self._rows(h))
        self.run_picker(s)


if __name__ == "__main__":
    unittest.main()
