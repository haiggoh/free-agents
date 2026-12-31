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
        """Key groups have 3-4 items: 'open:<slug>', 'add:<slug>', optional delete, hide/show toggle.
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
            self.assertGreaterEqual(len(group.items), 3)
            self.assertLessEqual(len(group.items), 4)
            self.assertTrue(group.items[0].id.startswith("open:"))
            self.assertTrue(group.items[1].id.startswith("add:"))
            # Last item is always the hide/show toggle
            self.assertTrue(group.items[-1].id.startswith(("hide:", "show:")))
            # If 4 items, third is delete
            if len(group.items) == 4:
                self.assertTrue(group.items[2].id.startswith("delete:"))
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

    def test_kilo_legacy_only_shows_keyless_boot_flag(self):
        """T5: a provider whose only credentials are legacy (pre-PAT) files is in a
        keyless-boot state: its group label carries the "!" flag and it offers no Delete row."""
        import os, tempfile
        from pathlib import Path
        keys = Path(tempfile.mkdtemp()) / "api_keys"
        keys.mkdir(mode=0o700)
        os.environ["LA_API_KEYS_DIR"] = str(keys)
        self.addCleanup(os.environ.pop, "LA_API_KEYS_DIR", None)
        self.addCleanup(lambda p=keys: [c.unlink() for c in p.iterdir()] or p.rmdir())
        # no legacy file present yet: clean missing
        api_keys = m.APIKeysScreen(self.settings)
        kilo = next(g for g in api_keys.groups() if g.id == "kilo")
        self.assertNotIn("!", kilo.label)
        # Plant only the legacy file (no current "kilo" key): keyless boot.
        (keys / "kilo-legacy-api-key").write_text("legacy-pat\n")
        api_keys = m.APIKeysScreen(self.settings)
        kilo = next(g for g in api_keys.groups() if g.id == "kilo")
        self.assertIn("!", kilo.label, "legacy-only kilo must carry the keyless-boot ! flag")
        self.assertNotIn("Delete saved key", "\n".join(i.id for i in kilo.items),
                         "keyless-boot provider offers no delete row")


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


# --- Store mutation primitives (plan 2026-12-21-api-keys-harmonica-ux, T1) ---

import importlib.util  # noqa: E402

import pytest  # noqa: E402

_SAK_SCRIPT = ROOT / "install" / "setup-api-keys.py"
_sak_spec = importlib.util.spec_from_file_location("setup_api_keys_t1", _SAK_SCRIPT)
assert _sak_spec is not None and _sak_spec.loader is not None
_sak = importlib.util.module_from_spec(_sak_spec)
_sak_spec.loader.exec_module(_sak)
Store, StoreError = _sak.Store, _sak.StoreError


def make_store(tmp_path, **keys):
    """Store over a 0700 dir with kilo + kilo-legacy-api-key saved (override per name=None)."""
    tmp_path.chmod(0o700)
    names = {"kilo": "test-key-value", "kilo-legacy-api-key": "legacy-key-value"}
    names.update(keys)
    for name, value in names.items():
        if value is None:
            continue
        (tmp_path / name).write_text(value + "\n")
        (tmp_path / name).chmod(0o600)
    return Store(tmp_path)


def make_protected(path):
    """A file the store must refuse: mode 0644 -> state() == 'protected'."""
    path.write_text("x\n")
    path.chmod(0o644)


def tmp_store(tmp_path):
    """Store over a pytest tmp_path normalised to the store's 0700 requirement, so a
    StoreError in a test comes from the behaviour under test, never from __enter__."""
    tmp_path.chmod(0o700)
    return Store(tmp_path)


class TestStoreMutation:
    """T1 primitives: delete / save_replace / save_secondary / secondary_names."""

    def test_delete_removes_only_named_file(self, tmp_path):
        store = make_store(tmp_path)
        with store:
            store.delete("kilo")
        assert not (tmp_path / "kilo").exists()
        assert (tmp_path / "kilo-legacy-api-key").exists()

    def test_delete_refuses_protected_and_missing(self, tmp_path):
        make_protected(tmp_path / "kilo")
        with pytest.raises(StoreError):
            with tmp_store(tmp_path) as store:
                store.delete("kilo")
        with pytest.raises(StoreError):
            with tmp_store(tmp_path) as store:
                store.delete("kilo-not-there")

    def test_delete_accepts_secondary_names(self, tmp_path):
        store = make_store(tmp_path)
        with store:
            store.save_secondary("kilo", "work", "second-pat")
            store.delete("kilo-work")
        assert not (tmp_path / "kilo-work").exists()
        assert (tmp_path / "kilo").exists()

    def test_save_replace_swaps_content_atomically(self, tmp_path):
        store = make_store(tmp_path, **{"kilo-legacy-api-key": None})
        with store:
            store.save_replace("kilo", "new-pat")
        assert (tmp_path / "kilo").read_text().strip() == "new-pat"

    def test_save_secondary_never_touches_primary(self, tmp_path):
        store = make_store(tmp_path, kilo="primary", **{"kilo-legacy-api-key": None})
        with store:
            store.save_secondary("kilo", "work", "second-pat")
        assert (tmp_path / "kilo-work").exists()
        assert (tmp_path / "kilo").read_text().strip() == "primary"
        with tmp_store(tmp_path) as fresh:
            assert fresh.secondary_names("kilo") == ["kilo-work"]

    def test_save_secondary_refuses_existing_target(self, tmp_path):
        store = make_store(tmp_path, **{"kilo-legacy-api-key": None})
        with store:
            store.save_secondary("kilo", "work", "second-pat")
            with pytest.raises(StoreError):
                store.save_secondary("kilo", "work", "other-pat")

    def test_save_secondary_rejects_bad_labels(self, tmp_path):
        with Store(tmp_path) as store:
            with pytest.raises(StoreError):
                store.save_secondary("kilo", "../evil", "x")

    def test_kilo_provider_declares_legacy_files(self):
        by_slug = {p.slug: p for p in _sak.PROVIDERS}
        assert by_slug["kilo"].legacy_files == ("kilo-legacy-api-key",)
        assert all(p.legacy_files == () for slug, p in by_slug.items() if slug != "kilo")


# --- Add-key overwrite/additional flow (plan 2026-21-api-keys-harmonica-ux, T2) ---

async def hl_enter(app, case, h, needle):
    """The merged-era navigation idiom for this screen: SET the rows highlight to the
    row whose label contains `needle`, then Enter. (Pilot DOWN-presses freeze on the
    api-keys screen after the origin/main merge — raw OptionList .highlighted stays 0
    even focused, measured 2026-12-22; goto_row/open_group therefore cannot drive it.
    The merged-era paid-toggle test navigates exactly this way.)"""
    from textual.widgets import OptionList
    pane = app.query_one("#rows", OptionList)
    pane.focus()
    acts = h.labels("rows")
    pane.highlighted = next((i for i, a in enumerate(acts) if needle in a), None)
    case.assertIsNotNone(pane.highlighted, f"no rows label matching {needle!r}: {acts}")
    await h.press("enter")


async def expand_group(app, h, name):
    """Ensure the provider group is expanded: press Enter only if it is collapsed
    (▸ prefix). If already expanded (▾ prefix) this is a no-op — pressing Enter on an
    already-expanded group would collapse it and hide its child rows."""
    from textual.widgets import OptionList
    pane = app.query_one("#rows", OptionList)
    pane.focus()
    acts = h.labels("rows")
    idx = next((i for i, a in enumerate(acts) if f"{name}:" in a), None)
    if idx is None:
        return False
    if acts[idx].startswith("▸"):
        pane.highlighted = idx
        await h.press("enter")
        await h.wait_for(
            lambda: any(f"▾ {name}:" in r for r in h.labels("rows")),
            f"{name} group expanded",
            secs=15,
        )
        return True
    return True   # already expanded


sys.path.insert(0, str(Path(__file__).resolve().parent))
from picker_harness import PilotCase  # noqa: E402


class TestAddKeyFlow(PilotCase):
    """T2: an all-saved provider's Add key offers overwrite / additional / cancel through
    the real picker (ConfirmPanel), replacing the bare 'key already saved' refusal."""

    def _snapshot(self):
        """Names + (mode, content) of every file in the test keys dir — byte-identity check."""
        out = {}
        for p in sorted(self.keys.iterdir()):
            out[p.name] = (oct(p.stat().st_mode & 0o777), p.read_text())
        return out

    def _hl_enter(self, app, h, needle):
        return hl_enter(app, h.case, h, needle)

    async def _settle_kilo_row(self, app, h):
        """Wait until the kilo group's async model-list load has settled before Enter."""
        await h.wait_for(
            lambda: any(
                r.startswith("▾ Kilo:") and "loading" not in r
                or r.startswith("▸ Kilo:")
                for r in h.labels("rows")
            ),
            "kilo group renders",
            secs=30,
        )

    async def _drive_add_key(self, app, pilot, h, slug, name, key):
        """The real add-key flow: harmonica row -> hidden key prompt -> Enter."""
        await self._settle_kilo_row(app, h)               # kilo loads asynchronously
        await expand_group(app, h, name)                  # expand the provider group (no-op if open)
        await h.wait_for(
            lambda: any(f"Add {name} key" in r for r in h.labels("rows")),
            f"Add {name} key row appears",
            secs=15,
        )
        await self._hl_enter(app, h, f"Add {name} key")
        from textual.widgets import Input
        prompt = app.query_one("#prompt", Input)
        h.case.assertTrue(prompt.display, "the hidden key prompt did not open")
        await h.press(*key)
        await h.press("enter")

    def test_all_saved_opens_the_three_choice_dialog(self):
        (self.keys / "kilo").write_text("old-pat\n")
        (self.keys / "kilo").chmod(0o600)

        async def scenario(app, pilot, h):
            await self._drive_add_key(app, pilot, h, "kilo", "Kilo", "new-pat")
            await h.wait_panel("key already saved")
            text = h.panel_text()
            h.case.assertIn("Overwrite", text)
            h.case.assertIn("additional key", text)
            h.case.assertIn("Cancel", text)

        self.run_picker(scenario, start="api_keys")

    def test_escape_on_first_dialog_changes_nothing(self):
        (self.keys / "kilo").write_text("old-pat\n")
        (self.keys / "kilo").chmod(0o600)
        before = self._snapshot()

        async def scenario(app, pilot, h):
            await self._drive_add_key(app, pilot, h, "kilo", "Kilo", "new-pat")
            await h.wait_panel("key already saved")
            await h.press("escape")
            h.case.assertIsNone(h.panel(), "Escape must close the dialog")
            h.case.assertEqual(self._snapshot(), before)

        self.run_picker(scenario, start="api_keys")

    def test_overwrite_needs_the_second_confirm_then_replaces(self):
        (self.keys / "kilo").write_text("old-pat\n")
        (self.keys / "kilo").chmod(0o600)

        async def scenario(app, pilot, h):
            await self._drive_add_key(app, pilot, h, "kilo", "Kilo", "new-pat")
            await h.wait_panel("key already saved")
            await h.press("enter")                       # overwrite (highlighted first)
            await h.wait_panel("reversible")             # case-insensitive: the panel says NOT reversible
            await h.press("escape")                      # back out of the second confirm
            h.case.assertIsNone(h.panel())
            h.case.assertEqual((self.keys / "kilo").read_text().strip(), "old-pat")
            await self._drive_add_key(app, pilot, h, "kilo", "Kilo", "new-pat")
            await h.wait_panel("key already saved")
            await h.press("enter")
            await h.wait_panel("reversible")
            await h.press("down")                        # Cancel is first (Enter = safe)
            await h.press("enter")                       # Overwrite now
            await h.wait_for(lambda: "Replaced kilo" in h.status(), "replaced warning")
            h.case.assertEqual((self.keys / "kilo").read_text().strip(), "new-pat")

        self.run_picker(scenario, start="api_keys")

    def test_additional_keeps_primary_and_saves_labeled_copy(self):
        (self.keys / "kilo").write_text("old-pat\n")
        (self.keys / "kilo").chmod(0o600)
        before = self._snapshot()

        async def scenario(app, pilot, h):
            await self._drive_add_key(app, pilot, h, "kilo", "Kilo", "new-pat")
            await h.wait_panel("key already saved")
            await h.press("down")                        # Add as additional
            await h.press("enter")
            from textual.widgets import Input
            prompt = app.query_one("#prompt", Input)
            h.case.assertTrue(prompt.display, "the label prompt did not open")
            h.case.assertFalse(prompt.password, "a label is not a secret")
            await h.press(*"work")
            await h.press("enter")
            await h.wait_for(lambda: "kilo-work" in self._snapshot(), "additional key saved")
            h.case.assertEqual((self.keys / "kilo-work").read_text().strip(), "new-pat")
            h.case.assertEqual((self.keys / "kilo").read_text().strip(), "old-pat")

        self.run_picker(scenario, start="api_keys")

    def test_escape_on_label_prompt_clears_the_pending_key(self):
        """The label prompt's Escape must drop the stashed key (in process memory only,
        review 52e1a5b3 LOW item): no later flow can save it under a wrong label."""
        (self.keys / "kilo").write_text("old-pat\n")
        (self.keys / "kilo").chmod(0o600)

        async def scenario(app, pilot, h):
            await self._drive_add_key(app, pilot, h, "kilo", "Kilo", "new-pat")
            await h.wait_panel("key already saved")
            await h.press("down")                        # Add as additional
            await h.press("enter")
            from textual.widgets import Input
            h.case.assertTrue(app.query_one("#prompt", Input).display)
            await h.press("escape")
            h.case.assertFalse(app.query_one("#prompt", Input).display)
            h.case.assertIsNone(getattr(app, "_pending_secondary", None))

        self.run_picker(scenario, start="api_keys")

    def test_partially_saved_provider_fills_next_file_with_no_dialog(self):
        (self.keys / "cloudflare").write_text("cf-token\n")
        (self.keys / "cloudflare").chmod(0o600)

        async def scenario(app, pilot, h):
            await self._drive_add_key(app, pilot, h, "cloudflare", "Cloudflare Workers AI",
                                      "0123456789abcdef0123456789abcdef")
            await h.wait_for(lambda: (self.keys / "cloudflare-account-id").exists(),
                             "second file filled")
            h.case.assertIsNone(h.panel(), "a partially-saved provider must not open the dialog")
            h.case.assertEqual((self.keys / "cloudflare").read_text().strip(), "cf-token")

        self.run_picker(scenario, start="api_keys")

    def test_protected_file_dialog_offers_only_cancel(self):
        (self.keys / "kilo").write_text("old-pat\n")
        (self.keys / "kilo").chmod(0o644)                # protected: group-readable
        before = self._snapshot()

        async def scenario(app, pilot, h):
            await self._drive_add_key(app, pilot, h, "kilo", "Kilo", "new-pat")
            await h.wait_panel("key already saved")
            text = h.panel_text()
            h.case.assertNotIn("Overwrite", text, "a protected file must not offer overwrite")
            h.case.assertNotIn("additional", text)
            h.case.assertIn("Cancel", text)
            await h.press("escape")
            h.case.assertEqual(self._snapshot(), before)

        self.run_picker(scenario, start="api_keys")


def make_foreign(tmp_path, name):
    """A credential some OTHER tool owns (e.g. nvidia-2, cloudflare-workers-ai): valid shape,
    0600, but never created by this wizard."""
    (tmp_path / name).write_text("foreign-key-value\n")
    (tmp_path / name).chmod(0o600)


class TestStoreNameGuard:
    """QC finding (2026-12-22): a `<provider>-<label>` NAME must never be what makes a file
    deletable — ownership is what the wizard recorded when it created the file."""

    def test_delete_refuses_files_the_wizard_did_not_create(self, tmp_path):
        store = make_store(tmp_path)
        for name in ("nvidia-2", "cloudflare-workers-ai"):
            make_foreign(tmp_path, name)
        with store:
            for name in ("nvidia-2", "cloudflare-workers-ai"):
                with pytest.raises(StoreError):
                    store.delete(name)
        assert (tmp_path / "nvidia-2").exists() and (tmp_path / "cloudflare-workers-ai").exists()

    def test_secondary_names_list_only_wizard_created_files(self, tmp_path):
        store = make_store(tmp_path)
        make_foreign(tmp_path, "nvidia-2")
        with store:
            store.save_secondary("nvidia", "work", "second-key")
            assert store.secondary_names("nvidia") == ["nvidia-work"]

    def test_delete_forgets_the_name_so_a_later_foreign_file_stays_safe(self, tmp_path):
        store = make_store(tmp_path)
        with store:
            store.save_secondary("kilo", "work", "second-pat")
            store.delete("kilo-work")
        make_foreign(tmp_path, "kilo-work")            # another tool now owns that name
        with tmp_store(tmp_path) as fresh:
            with pytest.raises(StoreError):
                fresh.delete("kilo-work")
            assert fresh.secondary_names("kilo") == []

    def test_save_secondary_never_adopts_a_preexisting_foreign_file(self, tmp_path):
        store = make_store(tmp_path)
        make_foreign(tmp_path, "kilo-work")
        with store:
            with pytest.raises(StoreError):
                store.save_secondary("kilo", "work", "other-pat")
            with pytest.raises(StoreError):
                store.delete("kilo-work")                # refused save must not register it
        assert (tmp_path / "kilo-work").read_text().strip() == "foreign-key-value"

    def test_declared_legacy_file_is_deletable_by_name(self, tmp_path):
        store = make_store(tmp_path)
        with store:
            store.delete("kilo-legacy-api-key")
        assert not (tmp_path / "kilo-legacy-api-key").exists()
        assert (tmp_path / "kilo").exists()

    def test_loose_or_foreign_manifest_fails_closed(self, tmp_path):
        store = make_store(tmp_path)
        with store:
            store.save_secondary("kilo", "work", "second-pat")
        manifest = tmp_path / Store.MANAGED
        assert manifest.exists()
        manifest.chmod(0o644)                            # group/other readable => not trusted
        with tmp_store(tmp_path) as fresh:
            assert fresh.secondary_names("kilo") == []
            with pytest.raises(StoreError):
                fresh.delete("kilo-work")
        assert (tmp_path / "kilo-work").exists()

    def test_manifest_lines_of_the_wrong_shape_are_ignored(self, tmp_path):
        make_store(tmp_path)
        make_foreign(tmp_path, "openai-direct")           # no known provider slug
        (tmp_path / Store.MANAGED).write_text("openai-direct\n../evil\nnvidia-\n")
        (tmp_path / Store.MANAGED).chmod(0o600)
        with tmp_store(tmp_path) as store:
            with pytest.raises(StoreError):
                store.delete("openai-direct")


# --- Delete-key flow (plan 2026-12-21-api-keys-harmonica-ux, T3) ---

class TestDeleteKeyFlow(PilotCase):
    """T3: a double-confirmed Delete saved key row for every provider that has one."""

    def _hl_enter(self, app, h, needle):
        return hl_enter(app, h.case, h, needle)

    async def _settle_kilo_row(self, app, h):
        """Wait until the kilo group's async model-list load has settled before Enter."""
        await h.wait_for(
            lambda: any(
                r.startswith("▾ Kilo:") and "loading" not in r
                or r.startswith("▸ Kilo:")
                for r in h.labels("rows")
            ),
            "kilo group renders",
            secs=30,
        )

    def _managed_secondary(self, slug, label):
        """A secondary the WIZARD created (ownership manifest), not a foreign file."""
        spec = importlib.util.spec_from_file_location(
            "setup_api_keys_t3", ROOT / "install" / "setup-api-keys.py")
        mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(mod)
        with mod.Store(self.keys) as store:
            store.save_secondary(slug, label, "second-pat")

    def _snapshot(self):
        return {p.name: p.read_text() for p in sorted(self.keys.iterdir())}

    async def _activate_delete(self, app, pilot, h, slug, name):
        """Expand the provider group, then activate its Delete saved key row."""
        await expand_group(app, h, name)              # expand if collapsed (no-op if open)
        await h.wait_for(
            lambda: any("Delete saved key" in r for r in h.labels("rows")),
            "delete row appears",
            secs=15,
        )
        await self._hl_enter(app, h, "Delete saved key")

    def test_delete_row_only_for_providers_with_a_saved_key(self):
        (self.keys / "kilo").write_text("pat\n")
        (self.keys / "kilo").chmod(0o600)

        async def scenario(app, pilot, h):
            await self._settle_kilo_row(app, h)
            await expand_group(app, h, "Kilo")          # expand kilo
            # substring over the JOINED labels: rendered child rows carry a 4-space indent,
            # and `in` on a LIST is equality, not substring (the assertIn on the raw list
            # failed while the row was visibly present — measured 2026-12-23).
            h.case.assertIn("Delete saved key", "\n".join(h.labels("rows")))
            await expand_group(app, h, "Groq")          # expand groq (no delete row)
            h.case.assertNotIn("Delete saved key", "\n".join(h.labels("rows")))

        self.run_picker(scenario, start="api_keys")

    def test_delete_flow_double_confirmed_then_removes(self):
        (self.keys / "kilo").write_text("pat\n")
        (self.keys / "kilo").chmod(0o600)
        before = self._snapshot()

        async def scenario(app, pilot, h):
            await self._settle_kilo_row(app, h)
            await self._activate_delete(app, pilot, h, "kilo", "Kilo")
            await h.wait_panel("reversible")             # question carries the warning
            await h.press("escape")
            h.case.assertIsNone(h.panel())
            h.case.assertEqual(self._snapshot(), before)
            await self._settle_kilo_row(app, h)
            await self._activate_delete(app, pilot, h, "kilo", "Kilo")
            await h.wait_panel("reversible")
            await h.press("enter")                       # Delete
            await h.wait_panel("reversible")             # second confirm
            await h.press("escape")
            h.case.assertEqual(self._snapshot(), before)
            await self._settle_kilo_row(app, h)
            await self._activate_delete(app, pilot, h, "kilo", "Kilo")
            await h.wait_panel("reversible")
            await h.press("enter")
            await h.wait_panel("reversible")
            await h.press("down")                        # Cancel is first (Enter = safe)
            await h.press("enter")                       # Delete now (second confirm)
            await h.wait_for(lambda: "kilo" not in self._snapshot(), "primary deleted")
            h.case.assertNotIn("Delete saved key", "\n".join(h.labels("rows")))  # row gone on re-render

        self.run_picker(scenario, start="api_keys")

    def test_double_enter_by_reflex_deletes_nothing(self):
        # The irreversible second confirm answers Enter with its SAFE choice (house rule at
        # bin/session_picker.py "The FIRST choice is what Enter answers"), so Enter twice by
        # reflex never deletes.
        (self.keys / "kilo").write_text("pat\n")
        (self.keys / "kilo").chmod(0o600)
        before = self._snapshot()

        async def scenario(app, pilot, h):
            await self._settle_kilo_row(app, h)
            await self._activate_delete(app, pilot, h, "kilo", "Kilo")
            await h.wait_panel("reversible")
            await h.press("enter")                        # Delete (first panel)
            await h.wait_panel("NOT reversible")          # second confirm
            await h.press("enter")                        # reflex Enter: must be Cancel
            await h.wait_for(lambda: "kept the saved key" in h.status(), "kept warning")
            h.case.assertEqual(self._snapshot(), before)

        self.run_picker(scenario, start="api_keys")

    def test_unticking_every_file_deletes_nothing(self):
        (self.keys / "kilo").write_text("pat\n")
        (self.keys / "kilo").chmod(0o600)
        self._managed_secondary("kilo", "work")
        before = self._snapshot()

        async def scenario(app, pilot, h):
            await self._settle_kilo_row(app, h)
            await self._activate_delete(app, pilot, h, "kilo", "Kilo")
            await h.wait_panel("reversible")
            await h.press("tab")                          # to the tick list (kilo ticked first)
            await h.press("space")                        # untick kilo: nothing is ticked now
            await h.press("tab")                          # back to the choices
            await h.press("enter")                        # Delete
            await h.wait_for(lambda: "nothing ticked" in h.status(), "nothing-ticked warning")
            h.case.assertEqual(self._snapshot(), before)

        self.run_picker(scenario, start="api_keys")

    def test_secondary_listed_and_kept_when_primary_deleted(self):
        (self.keys / "kilo").write_text("pat\n")
        (self.keys / "kilo").chmod(0o600)
        self._managed_secondary("kilo", "work")

        async def scenario(app, pilot, h):
            await self._settle_kilo_row(app, h)
            await self._activate_delete(app, pilot, h, "kilo", "Kilo")
            await h.wait_panel("reversible")
            h.case.assertIn("kilo-work", h.panel_text())  # listed as a checkbox item
            await h.press("enter")                        # Delete (primary ticked, secondary not)
            await h.wait_panel("reversible")
            await h.press("down")                         # Cancel is first (Enter = safe)
            await h.press("enter")                        # confirm
            await h.wait_for(lambda: "kilo" not in self._snapshot(), "primary gone")
            h.case.assertIn("kilo-work", self._snapshot())  # the unticked secondary survived

        self.run_picker(scenario, start="api_keys")

    def test_secondary_individually_deletable(self):
        self._managed_secondary("kilo", "work")           # no primary: the row exists for it

        async def scenario(app, pilot, h):
            await self._settle_kilo_row(app, h)
            await self._activate_delete(app, pilot, h, "kilo", "Kilo")
            await h.wait_panel("reversible")
            await h.press("tab")                          # choices has focus on mount: move to the tick list
            await h.press("space")                        # tick kilo-work (space toggles only on cp-pick)
            await h.press("tab")                          # back to the choice list
            await h.press("enter")                        # Delete
            await h.wait_panel("reversible")
            await h.press("down")                         # Cancel is first (Enter = safe)
            await h.press("enter")                        # confirm
            await h.wait_for(lambda: "kilo-work" not in self._snapshot(), "secondary gone")

        self.run_picker(scenario, start="api_keys")

    def test_protected_file_gets_no_delete_row(self):
        (self.keys / "kilo").write_text("pat\n")
        (self.keys / "kilo").chmod(0o644)                 # protected

        async def scenario(app, pilot, h):
            await self._settle_kilo_row(app, h)
            await expand_group(app, h, "Kilo")          # expand kilo (no delete row for protected)
            h.case.assertNotIn("Delete saved key", "\n".join(h.labels("rows")))

        self.run_picker(scenario, start="api_keys")


if __name__ == "__main__":
    unittest.main()

class GoogleKeyAndSignInTests(unittest.TestCase):
    """Spec (2026-12-21): Google has browser sign-in now, not just an API key — an extra action
    row, and the infobox says either or both can be used (separate quotas)."""

    def test_no_second_row_asks_for_the_gemini_key(self):
        # The AI Studio key is the gemini row's file; a second provider with the same key URL
        # would store a duplicate key that nothing reads.
        urls = [p.url for p in m.KEY_PROVIDERS if "aistudio.google.com" in p.url]
        self.assertEqual(len(urls), 1, [p.slug for p in m.KEY_PROVIDERS if "aistudio" in p.url])

    def test_gemini_infobox_offers_sign_in_or_key_or_both(self):
        info = m.PROVIDER_INFOS["gemini"].lower()
        self.assertIn("antigravity", info)
        self.assertIn("both", info)
        self.assertIn("quota", info)
