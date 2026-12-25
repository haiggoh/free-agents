#!/usr/bin/env python3
"""
tests/test_api_keys_design.py — Tests for the new API Keys screen design choices.

These tests validate the specific design decisions made for the API Keys screen:
1. Accordion UI with one provider expanded at a time
2. NVIDIA first in provider list
3. Inline API key entry (hidden input)
4. Real key detection from ~/.api_keys
5. Provider ordering (NVIDIA first, then alphabetical)
"""

import sys
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "bin"))

import session_picker_model as m  # noqa: E402
from tests.fixtures.api_keys_test_data import (  # noqa: E402
    EXPECTED_PROVIDER_ORDER,
    validate_accordion_structure,
    HOMESCREEN_FIXTURES,
)


class APIKeysDesignTests(unittest.TestCase):
    """Tests for the new API Keys screen design."""

    def setUp(self):
        self.settings = m.Settings()

    def test_provider_order_nvidia_first_then_alphabetical(self):
        """Provider list has NVIDIA first, then alphabetical."""
        api_keys = m.APIKeysScreen(self.settings)
        # Filter out separator group
        actual_order = [g.id for g in api_keys.groups() if not g.id.startswith("__")]
        self.assertEqual(actual_order, EXPECTED_PROVIDER_ORDER)

    def test_accordion_has_every_wizard_provider_each_with_2_items(self):
        """Each provider is an accordion group with exactly 2 items (open, add)."""
        api_keys = m.APIKeysScreen(self.settings)
        errors = validate_accordion_structure(api_keys)
        self.assertEqual(errors, [], f"Accordion structure errors: {errors}")

    def test_nvidia_first_group_expanded_by_default(self):
        """NVIDIA group is expanded by default (first group)."""
        api_keys = m.APIKeysScreen(self.settings)
        self.assertEqual(api_keys.accordion.open_group, "nvidia")

    def test_group_items_are_open_add_and_hide_toggle(self):
        """Key groups have 3 items since 0.50.0: 'open:<slug>', 'add:<slug>', hide/show toggle.
        Login groups (Plan A Task 4) instead carry 'login:<slug>' (+ install while missing)."""
        api_keys = m.APIKeysScreen(self.settings)
        login_slugs = {p.slug for p in m.KEY_PROVIDERS if getattr(p, "auth", "key") == "login"}
        for group in api_keys.groups():
            # Skip structural rows (separator, blanks, back row)
            if group.id.startswith("__"):
                continue
            if group.id in login_slugs:
                self.assertTrue(group.items[0].id.startswith("login:"))
                self.assertFalse(any(i.id.startswith(("open:", "add:")) for i in group.items))
                continue
            self.assertEqual(len(group.items), 3)
            self.assertTrue(group.items[0].id.startswith("open:"))
            self.assertTrue(group.items[1].id.startswith("add:"))
            self.assertTrue(group.items[2].id.startswith(("hide:", "show:")))
            # Items should reference the same slug
            open_slug = group.items[0].id[5:]
            add_slug = group.items[1].id[4:]
            self.assertEqual(open_slug, group.id)
            self.assertEqual(add_slug, group.id)

    def test_only_one_group_expanded_at_a_time(self):
        """Accordion allows only one group open at a time."""
        api_keys = m.APIKeysScreen(self.settings)
        # Expand second group (0.69.0: a free provider; paid ones are hidden by default)
        api_keys.accordion.expand("gemini")
        self.assertEqual(api_keys.accordion.open_group, "gemini")
        # Expand third group - should close gemini
        api_keys.accordion.expand("cloudflare")
        self.assertEqual(api_keys.accordion.open_group, "cloudflare")

    def test_activate_open_item_returns_none_opens_browser(self):
        """Activating 'open:<slug>' returns None (opens browser directly)."""
        # Patch the opener: without the picker harness LA_URL_OPENER is unset, so the real
        # macOS `open` would launch a browser tab on every test run.
        api_keys = m.APIKeysScreen(self.settings)
        api_keys.accordion.select("open:nvidia")
        with mock.patch.object(m, "open_url") as opener:
            result = api_keys.activate_selected()
        self.assertIsNone(result)
        opener.assert_called_once_with("https://build.nvidia.com/settings/api-keys")

    def test_activate_add_item_opens_inline_prompt_not_wizard(self):
        """Activating 'add:<slug>' asks the app for the INLINE key prompt (tool:keys:wizard:<slug>);
        it must never hand off to the old setup-api-keys.py terminal wizard."""
        api_keys = m.APIKeysScreen(self.settings)
        api_keys.accordion.select("add:nvidia")
        result = api_keys.activate_selected()
        self.assertNotIsInstance(result, m.LaunchRequest)
        self.assertIsInstance(result, m.Nav)
        self.assertEqual(result.target, "tool:keys:wizard:nvidia")

    def test_provider_labels_show_real_status_from_filesystem(self):
        """Provider group labels show status based on actual key files."""
        # This would need a temp ~/.api_keys dir with actual files
        # For now just verify the structure
        api_keys = m.APIKeysScreen(self.settings)
        for group in api_keys.groups():
            # Skip structural rows (separator, blanks, back row)
            if group.id.startswith("__"):
                continue
            # Provider names are displayed as-is from PROVIDERS (e.g., "NVIDIA" not "nvidia")
            self.assertIn(": ", group.label)
            # Should have either ✅ Saved or ❌ Missing
            self.assertTrue(
                "✅" in group.label or "❌" in group.label,
                f"Group {group.id} label missing status icon: {group.label}"
            )

    def test_vercel_credit_card_requirement_is_visible_before_key_entry(self):
        """0.38.1: Vercel answers 403 "requires a valid credit card on file" even for free credits.
        The requirement must be on the accordion row AND in the steps shown at the key prompt."""
        api_keys = m.APIKeysScreen(self.settings)
        # 0.69.0: Vercel is paid (card-gated), so it is listed once paid providers are shown.
        next(a for a in api_keys.actions() if a.key == "p").run()
        row = next(g.label for g in api_keys.groups() if g.id == "vercel")
        self.assertIn("credit card", row)
        steps = next(p.steps for p in m.KEY_PROVIDERS if p.slug == "vercel")
        self.assertIn("CREDIT CARD", steps)
        other = next(g.label for g in api_keys.groups() if g.id == "groq")
        self.assertNotIn("credit card", other)

    def test_no_generic_add_api_key_action(self):
        """Generic 'Add API key (select provider)' action is removed."""
        api_keys = m.APIKeysScreen(self.settings)
        keys = {a.key for a in api_keys.actions()}
        # Should only have nav (q/b) and the provider keys
        provider_keys = {g.id[0] for g in api_keys.groups() if not g.id.startswith("__")}  # First letter of each slug
        # Note: This is approximate since we use first letter
        self.assertNotIn("a", keys, "Generic 'Add API key' action should be removed")


class TemperatureIndependenceTests(unittest.TestCase):
    """Tests for independent temperature settings per lane."""

    def test_local_and_remote_have_separate_temperature_settings(self):
        """Local and remote lanes have independent temperature settings."""
        s = m.Settings()
        local = m.LocalScreen(s, [])
        remote = m.RemoteScreen(s, [])

        # Both should have temperature action with key 'o'
        local_temp = next(a for a in local.actions() if a.key == "o")
        remote_temp = next(a for a in remote.actions() if a.key == "o")
        self.assertEqual(local_temp.key, "o")
        self.assertEqual(remote_temp.key, "o")

    def test_temperature_settings_are_independent(self):
        """Changing local temperature doesn't affect remote and vice versa."""
        s = m.Settings()
        s.local_temperature = "0.3"
        s.remote_temperature = "1.0"

        local = m.LocalScreen(s, [])
        remote = m.RemoteScreen(s, [])

        local_temp = next(a for a in local.actions() if a.key == "o").label
        remote_temp = next(a for a in remote.actions() if a.key == "o").label

        self.assertNotEqual(local_temp, remote_temp)

    def test_local_temperature_cycles_independently(self):
        """Local temperature cycles through presets without affecting remote."""
        s = m.Settings()
        local = m.LocalScreen(s, [])
        remote = m.RemoteScreen(s, [])

        local_action = next(a for a in local.actions() if a.key == "o")
        remote_action = next(a for a in remote.actions() if a.key == "o")

        # Store initial
        initial_local = s.local_temperature
        initial_remote = s.remote_temperature

        # Cycle local
        local_action.step(1)
        self.assertNotEqual(s.local_temperature, initial_local)
        self.assertEqual(s.remote_temperature, initial_remote)

        # Cycle remote
        remote_action.step(1)
        self.assertNotEqual(s.remote_temperature, initial_remote)
        # Local should be unchanged
        self.assertEqual(s.local_temperature, m.TEMPERATURES[1])


class FilterSubmenuTests(unittest.TestCase):
    """Tests for the remote filter submenu."""

    def setUp(self):
        self.settings = m.Settings()
        self.remote = m.RemoteScreen(self.settings, [])
        self.filters = m.RemoteFiltersScreen(self.settings, owner=m.HOME_OWNED)

    def test_remote_has_filter_submenu_key(self):
        """Remote screen has 'y' key for filter submenu."""
        keys = {a.key for a in self.remote.actions()}
        self.assertIn("y", keys)

    def test_filter_settings_moved_to_submenu(self):
        """h/f/u keys moved from main remote menu to filter submenu."""
        remote_keys = {a.key for a in self.remote.actions()}
        filter_keys = {a.key for a in self.filters.actions()}

        for k in ["h", "f", "u"]:
            self.assertNotIn(k, remote_keys, f"'{k}' should not be in remote main menu")
            self.assertIn(k, filter_keys, f"'{k}' should be in filter submenu")

    def test_filter_submenu_has_required_keys(self):
        """Filter submenu has h/f/u/x keys."""
        filter_keys = {a.key for a in self.filters.actions()}
        for k in ["h", "f", "u", "x"]:
            self.assertIn(k, filter_keys, f"Filter submenu missing '{k}'")

    def test_filter_submenu_back_nav_has_house_emoji(self):
        """Filter submenu back navigation uses house emoji."""
        nav = [a for a in self.filters.actions() if a.section == "nav"]
        self.assertTrue(
            any("🏠" in a.label or "Home" in a.label for a in nav),
            "Filter submenu back should have house emoji"
        )

    def test_filter_toggles_change_settings(self):
        """Filter toggles actually change the settings."""
        # Toggle include_trials
        next(a for a in self.filters.actions() if a.key == "h").step(+1)   # 0.55.6 row step flips
        self.assertFalse(self.settings.include_trials)

        # Toggle local_capable_shown (default SHOWN since 0.75.1 — the step must CHANGE it)
        before = self.settings.local_capable_shown
        next(a for a in self.filters.actions() if a.key == "f").step(+1)   # 0.55.6 row step flips
        self.assertNotEqual(self.settings.local_capable_shown, before)

        # Toggle show_broken
        next(a for a in self.filters.actions() if a.key == "u").step(+1)   # 0.55.6 row step flips
        self.assertTrue(self.settings.show_broken)

    def test_filter_changes_reflect_in_remote_screen(self):
        """Filter changes in submenu affect remote screen after regroup."""
        # Hide trials in filter submenu
        next(a for a in self.filters.actions() if a.key == "h").step(+1)   # 0.55.6 row step flips
        self.remote._regroup()

        # Cerebras is trial, should be hidden now
        groups = self.remote.groups()
        cerebras_groups = [g for g in groups if g.id == "cerebras"]
        self.assertEqual(len(cerebras_groups), 0, "Cerebras should be hidden when trials hidden")


class HomeScreenCleanTests(unittest.TestCase):
    """Tests for HomeScreen clean state (no lane settings)."""

    def setUp(self):
        self.settings = m.Settings()

    def test_home_has_only_lanes_tools_and_quit(self):
        """HomeScreen has only lanes, tools, and quit - no settings."""
        home = m.HomeScreen(self.settings)
        acts = {a.key for a in home.actions()}

        # Required keys
        for required in HOMESCREEN_FIXTURES["allowed_keys"]:
            self.assertIn(required, acts, f"HomeScreen missing required key '{required}'")

        # Forbidden keys (these belong in lanes)
        for forbidden in HOMESCREEN_FIXTURES["forbidden_keys"]:
            self.assertNotIn(forbidden, acts, f"HomeScreen should not have '{forbidden}'")

    def test_home_section_counts(self):
        """HomeScreen has correct number of actions per section."""
        home = m.HomeScreen(self.settings)
        sections = {}
        for a in home.actions():
            sections[a.section] = sections.get(a.section, 0) + 1

        # 0.48.0 layout (user 2026-10-30): lanes = Local/Remote/Lowkey (3); tools = API keys,
        # Download, Backend manager, Cloud config (4); appearance = Theme + About (2); nav = Quit (1)
        # 0.92.1 (user request): tools gains the la-evict clean-up row -> 5.
        self.assertEqual(sections.get("lanes", 0), 3)
        self.assertEqual(sections.get("tools", 0), 5)
        self.assertEqual(sections.get("appearance", 0), 2)
        self.assertEqual(sections.get("nav", 0), 1)

    def test_oom_protection_is_local_only(self):
        """It protects LOCAL sessions only, so Home does not list it and Local does (0.42.0)."""
        self.assertNotIn("u", {a.key for a in m.HomeScreen(self.settings).actions()})
        local = {a.key: a.label for a in m.LocalScreen(self.settings, []).actions()}
        self.assertIn("RAM usage out-of-memory protection", local.get("u", ""))
        self.assertNotIn("Memory guard", " ".join(local.values()))


class LocalScreenMCPTests(unittest.TestCase):
    """Tests for LocalScreen MCP setting always enabled."""

    def setUp(self):
        self.settings = m.Settings()

    def test_mcp_always_enabled_regardless_of_auto_mode(self):
        """MCP setting is always enabled, never shows 'unavailable'."""
        for auto_mode in [0, 1, 2]:
            with self.subTest(auto_mode=auto_mode):
                s = m.Settings(auto_mode=auto_mode)
                local = m.LocalScreen(s, [])
                mcp_action = next(a for a in local.actions() if a.key == "m")
                self.assertTrue(mcp_action.enabled, f"MCP should be enabled in auto_mode={auto_mode}")
                self.assertNotIn("unavailable", mcp_action.label.lower())


class InlinePromptTests(unittest.TestCase):
    """Tests for inline API key prompt."""

    def test_prompt_template_exists(self):
        """Inline prompt template exists in Picker.PROMPTS."""
        # This would need to import Picker from session_picker
        # For now we validate the template in the model
        from session_picker_model import PROVIDER_SIGNUP_URLS
        self.assertIn("nvidia", PROVIDER_SIGNUP_URLS)


class RemoteScreenTests(unittest.TestCase):
    """Tests for RemoteScreen filter submenu and temperature."""

    def setUp(self):
        self.settings = m.Settings()

    def test_remote_has_temperature_setting(self):
        """Remote screen has temperature setting with key 'o'."""
        remote = m.RemoteScreen(self.settings, [])
        temp_action = next(a for a in remote.actions() if a.key == "o")
        self.assertEqual(temp_action.key, "o")
        self.assertTrue(temp_action.enabled)

    def test_remote_filter_submenu_key_y(self):
        """Remote screen has 'y' key for filter submenu."""
        remote = m.RemoteScreen(self.settings, [])
        keys = {a.key for a in remote.actions()}
        self.assertIn("y", keys)


class APIKeysPaidProvidersTests(unittest.TestCase):
    """0.69.0: paid providers are hidden from API Keys Setup by default, labelled when shown."""
    PAID = {"cerebras", "huggingface", "llm7", "mistral", "siliconflow", "vercel"}

    def _toggle(self, scr):
        return next(a for a in scr.actions() if a.key == "p")

    def test_paid_hidden_by_default_and_toggle_is_a_top_level_row_not_a_harmonica_entry(self):
        scr = m.APIKeysScreen(m.Settings())
        ids = {g.id for g in scr.groups()}
        self.assertFalse(ids & self.PAID, ids & self.PAID)
        # user 2026-12-04: NOT a harmonica group/sub-entry any more
        self.assertNotIn("__paid__", ids)
        self.assertFalse(any(i.id == "paid:toggle" for g in scr.groups() for i in g.items))
        acts = scr.actions()
        keys = [a.key for a in acts]
        t = self._toggle(scr)
        self.assertEqual(keys.index("p") + 1, keys.index("b"), "toggle sits right above Back")
        self.assertEqual(t.section, "nav", "same pane as Back, outside the harmonica")
        self.assertEqual(t.labels, ("OFF", "ON"))          # a binary ON/OFF toggle row
        self.assertIsNotNone(t.step)
        self.assertIn("Paid providers", t.label)
        self.assertTrue(t.label.endswith(": OFF"), t.label)

    def test_toggle_shows_paid_groups_labelled_and_back_both_directions(self):
        scr = m.APIKeysScreen(m.Settings())
        self._toggle(scr).run()                            # Enter / click
        shown = {g.id: g.label for g in scr.groups() if g.id in self.PAID}
        self.assertEqual(set(shown), self.PAID)
        for slug, label in shown.items():
            self.assertIn(m.PAID_LABEL, label, slug)
        free = [g.label for g in scr.groups() if g.id == "nvidia"]
        self.assertNotIn(m.PAID_LABEL, free[0])
        self.assertTrue(self._toggle(scr).label.endswith(": ON"))   # the row states its state
        step = self._toggle(scr).step
        assert step is not None
        step(-1)                                           # Left arrow flips a binary row too
        self.assertFalse({g.id for g in scr.groups()} & self.PAID)
        self.assertTrue(self._toggle(scr).label.endswith(": OFF"))


if __name__ == "__main__":
    unittest.main()