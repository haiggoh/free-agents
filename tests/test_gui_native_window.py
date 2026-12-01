#!/usr/bin/env python3
"""tests/test_gui_native_window.py — pin the live vibrancy-material behavior (no AppKit).

Regression pinned: 0bd476f4 made the material re-apply live on ANY store save (mtime watch);
a later change narrowed the watch to dark_mode only, so with follow_system_appearance on (the
default) the blur material stuck at its startup value until an app restart — most visible at
0% background opacity, where only the tiles changed light/dark. (user 2026-12-01)

The AppKit-touching apply path is tested with fake view objects; the module imports cleanly
without pyobjc.
"""
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "bin"))
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "bin" / "fa_gui"))
import native_window as nw  # noqa: E402


class FakeVEV:
    def __init__(self, material):
        self._m = material
        self._subs = []

    def subviews(self):
        return self._subs

    def material(self):
        return self._m

    def setMaterial_(self, m):
        self._m = m


class FakeView:
    def __init__(self, subs=()):
        self._subs = list(subs)

    def subviews(self):
        return self._subs


class FakeWindow:
    def __init__(self, cv):
        self._cv = cv

    def contentView(self):
        return self._cv


class FakeNSApp:
    def __init__(self, windows):
        self._w = windows

    def windows(self):
        return self._w


class FakeAppKit:
    NSVisualEffectView = FakeVEV

    def __init__(self, windows):
        self.NSApp = FakeNSApp(windows)


class MaterialMappingTests(unittest.TestCase):
    def test_brightest_for_light_darkest_for_dark(self):
        # user 2026-12-01: the most obvious delta — brightest material in light, darkest in dark
        self.assertEqual(nw.material_name_for(False), "light")
        self.assertEqual(nw.material_name_for(True), "ultraDark")
        self.assertEqual(nw.MATERIAL_BY_NAME["light"], "NSVisualEffectMaterialLight")
        self.assertEqual(nw.MATERIAL_BY_NAME["ultraDark"], "NSVisualEffectMaterialUltraDark")

    def test_resolve_dark_mode_follow_system(self):
        self.assertTrue(nw.resolve_dark_mode({"follow_system_appearance": True, "dark_mode": False}, True))
        self.assertFalse(nw.resolve_dark_mode({"follow_system_appearance": True, "dark_mode": True}, False))
        self.assertTrue(nw.resolve_dark_mode({"follow_system_appearance": False, "dark_mode": True}, False))
        self.assertFalse(nw.resolve_dark_mode({"follow_system_appearance": False, "dark_mode": False}, True))

    def test_explicit_user_flip_beats_follow_system(self):
        # user 2026-12-01: flipping the app's dark switch must move the blur material even with
        # follow-system on and the OS in dark — dark_mode_user_set wins
        doc = {"follow_system_appearance": True, "dark_mode": False, "dark_mode_user_set": True}
        self.assertFalse(nw.resolve_dark_mode(doc, True))
        doc["dark_mode"] = True
        self.assertTrue(nw.resolve_dark_mode(doc, False))

    def test_is_system_dark(self):
        self.assertTrue(nw.is_system_dark("NSAppearanceNameDarkAqua"))
        self.assertFalse(nw.is_system_dark("NSAppearanceNameAqua"))
        self.assertFalse(nw.is_system_dark(None))


class WatchKeyTests(unittest.TestCase):
    def test_any_store_save_retriggers(self):
        doc = {"dark_mode": False, "follow_system_appearance": True}
        k0 = nw.watch_key(doc, 100.0)
        self.assertNotEqual(k0, nw.watch_key(doc, 100.1), "mtime change (any save) must re-apply")
        self.assertNotEqual(k0, nw.watch_key({**doc, "dark_mode": True}, 100.0))
        self.assertNotEqual(k0, nw.watch_key({**doc, "follow_system_appearance": False}, 100.0))
        self.assertEqual(k0, nw.watch_key(doc, 100.0), "no change -> no re-apply")


class ResolvedDarkStateTests(unittest.TestCase):
    def setUp(self):
        nw._state["dark"] = None
        nw._on_change = None

    def tearDown(self):
        nw._state["dark"] = None
        nw._on_change = None

    def test_resolved_dark_and_change_callback(self):
        self.assertIsNone(nw.resolved_dark())
        seen = []
        nw.set_on_change(seen.append)
        nw._set_resolved(True)
        self.assertTrue(nw.resolved_dark())
        self.assertEqual(seen, [True], "callback fires once per change")
        nw._set_resolved(True)
        self.assertEqual(seen, [True], "no refire on same value")
        nw._set_resolved(False)
        self.assertEqual(seen, [True, False])

    def test_app_uses_the_shared_resolved_dark_in_native_mode(self):
        src = (Path(__file__).resolve().parents[1] / "bin/fa_gui/app.py").read_text()
        self.assertIn("nw.resolved_dark()", src,
                      "the web UI must read the poller's resolved dark, not just doc.dark_mode — "
                      "else tiles and blur disagree at 0% opacity (user 2026-12-01)")
        self.assertIn("resolved_dark_from_disk()", src,
                      "the windowless server process must read the sidecar at launch, or the first "
                      "page render and the init material disagree (user 2026-12-01)")
        self.assertIn("_effective_dark", src)

    def test_set_resolved_writes_sidecar(self):
        import os
        import tempfile
        with tempfile.TemporaryDirectory() as d:
            store = Path(d) / "gui-appearance.json"
            store.write_text("{}")
            os.environ["LA_GUI_APPEARANCE_FILE"] = str(store)
            try:
                nw._state["dark"] = None
                nw._set_resolved(True)
                sidecar = store.with_name(store.name + ".resolved-dark")
                self.assertEqual(sidecar.read_text(), "1")
                self.assertIs(nw.resolved_dark_from_disk(), True)
                nw._set_resolved(False)
                self.assertIs(nw.resolved_dark_from_disk(), False)
            finally:
                os.environ.pop("LA_GUI_APPEARANCE_FILE", None)
                nw._state["dark"] = None


class ApplyMaterialTests(unittest.TestCase):
    def test_sets_only_when_different_and_walks_subviews(self):
        dark_vev = FakeVEV("old")
        already = FakeVEV("NSVisualEffectMaterialUltraDark")  # already at target — must be skipped
        plain = FakeView([FakeVEV("old")])                    # nested one level down
        win = FakeWindow(FakeView([dark_vev, already, plain]))
        appkit = FakeAppKit([win])
        changed = nw._apply_material_to_all_windows(appkit, "NSVisualEffectMaterialUltraDark")
        self.assertEqual(changed, 2, "only views whose material differs are touched")
        self.assertEqual(dark_vev.material(), "NSVisualEffectMaterialUltraDark")
        self.assertEqual(already.material(), "NSVisualEffectMaterialUltraDark")
        self.assertEqual(plain._subs[0].material(), "NSVisualEffectMaterialUltraDark")

    def test_window_without_content_view_skipped(self):
        appkit = FakeAppKit([FakeWindow(None)])
        self.assertEqual(nw._apply_material_to_all_windows(appkit, "x"), 0)


if __name__ == "__main__":
    unittest.main()
