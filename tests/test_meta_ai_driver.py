#!/usr/bin/env python3
"""Task 2: the browser driver behind a test seam.

D1: no user profile, ever — open_page() launches (not launch_persistent_context /
connect_over_cdp) with no user_data_dir. D2: no imitation. D5: the fake page only,
never Playwright or the live site.
"""
import os
import sys
import types
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "bin"))
sys.path.insert(0, str(ROOT / "tests"))

import meta_ai_lane as m  # noqa: E402
from fixtures.meta_ai_fake import FakePage, make_launch  # noqa: E402


class _FakePlaywright:
    """Stands in for playwright.sync_api so the default launch path is exercised
    without Playwright installed. Records the launch kwargs."""
    def __init__(self):
        self.launch_kwargs = None
        self.started = False

    def start(self):
        self.started = True
        return self

    class _Chromium:
        def __init__(self, outer):
            self.outer = outer
        def launch(self, **kwargs):
            self.outer.launch_kwargs = kwargs
            return _FakeBrowser()

    @property
    def chromium(self):
        return self._Chromium(self)


class _FakeBrowser:
    def new_context(self):
        return _FakeContext()


class _FakeContext:
    def new_page(self):
        return _FakePage()


class _FakePage:
    def locator(self, selector):
        return _FakeLocator()


class _FakeLocator:
    def is_visible(self): return True
    def is_enabled(self): return True
    def is_focused(self): return True
    def click(self, selector): pass


def _install_fake_playwright():
    """Put a fake playwright.sync_api into sys.modules; return (fake, real_parent, real_sub)."""
    fake = _FakePlaywright()
    mod = types.ModuleType("playwright.sync_api")
    mod.sync_playwright = lambda: fake
    parent = types.ModuleType("playwright")
    parent.sync_api = mod
    real_parent = sys.modules.pop("playwright", None)
    real_sub = sys.modules.pop("playwright.sync_api", None)
    sys.modules["playwright"] = parent
    sys.modules["playwright.sync_api"] = mod
    return fake, real_parent, real_sub


def _restore(real_parent, real_sub):
    if real_parent is None:
        sys.modules.pop("playwright", None)
    else:
        sys.modules["playwright"] = real_parent
    if real_sub is None:
        sys.modules.pop("playwright.sync_api", None)
    else:
        sys.modules["playwright.sync_api"] = real_sub


class DriverTests(unittest.TestCase):
    def test_launch_never_uses_user_profile(self):
        fake, rp, rs = _install_fake_playwright()
        try:
            m.open_page()
        finally:
            _restore(rp, rs)
        self.assertTrue(fake.started, "default launch started playwright")
        kw = fake.launch_kwargs
        self.assertEqual(kw.get("channel"), "chrome")
        self.assertIs(kw.get("headless"), True)
        self.assertNotIn("user_data_dir", kw)

    def test_default_is_headless(self):
        fake, rp, rs = _install_fake_playwright()
        try:
            m.open_page()
        finally:
            _restore(rp, rs)
        self.assertIs(fake.launch_kwargs.get("headless"), True)

    def test_headed_override_invalid_aborts(self):
        old = os.environ.pop("FA_META_AI_HEADED", None)
        try:
            os.environ["FA_META_AI_HEADED"] = "yes"
            with self.assertRaises(ValueError) as exc:
                m.open_page()
            self.assertIn("FA_META_AI_HEADED", str(exc.exception))
        finally:
            if old is None:
                os.environ.pop("FA_META_AI_HEADED", None)
            else:
                os.environ["FA_META_AI_HEADED"] = old

    def test_open_page_returns_what_injected_launch_returns(self):
        page = FakePage()
        session = m.open_page(make_launch(page))
        self.assertIs(session.page, page)

    def test_close_always_runs_on_exception(self):
        page = FakePage()
        session = m.open_page(make_launch(page))
        try:
            try:
                raise RuntimeError("boom")
            finally:
                session.close()
        except RuntimeError:
            pass
        self.assertIn(("context.close",), page.calls)
        self.assertIn(("browser.close",), page.calls)

    def test_cookie_banner_declined_once(self):
        page = FakePage(input_focused=True)
        m.wait_ready(page)
        self.assertIn(("click", "text=Decline optional cookies"), page.calls)

    def test_not_ready_raises_unexpected(self):
        page = FakePage(input_focused=False, input_enabled=False)
        with self.assertRaises(m.Unexpected):
            m.wait_ready(page)


if __name__ == "__main__":
    unittest.main()
