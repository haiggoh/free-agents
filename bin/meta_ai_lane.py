#!/usr/bin/env python3
"""meta_ai_lane.py — the meta.ai guest lane driver (Plan B Tasks 2-3).

Pure logic behind a test seam:
  * SELECTORS — the DOM selector table; a site change is a one-line edit.
  * Session / open_page(launch) — an isolated Chrome instance (never the user's
    profile; `launch` is injectable so tests use a fake page).
  * wait_ready(page) — cookie banner dismissed, input present/enabled/focused.
Task 3 adds guard(), rate_gate(), record_send(), block_today(), machine_lock(),
send() and read_answer() to this same module.
"""
from __future__ import annotations

import os
from dataclasses import dataclass, field
from typing import Any

SELECTORS: dict[str, str] = {
    "input": 'input[placeholder^="Ask Meta AI"]',
    "login_button": 'text=Log in',
    "cookie_decline": 'text=Decline optional cookies',
    # answer, thinking_toggle and the attach path are filled in at Task 5 from the
    # live page; leaving them unset here keeps every test deterministic.
    "answer": "",
    "thinking_toggle": "",
    "attach": "",
}

# Cookies that would mean the throwaway context carries a Meta/Instagram identity.
ACCOUNT_COOKIES = {"c_user", "xs", "sessionid", "ds_user_id"}


class Unexpected(Exception):
    """The page is not in a state the lane can send in (challenge, captcha, …)."""


@dataclass
class Session:
    """A browser session: browser + context + page, closed together."""
    browser: Any = field(repr=False)
    context: Any = field(repr=False)
    page: Any

    def close(self) -> None:
        try:
            self.context.close()
        finally:
            self.browser.close()


def open_page(launch=None) -> Session:
    """Open a throwaway Chrome instance and return its Session.

    `launch` is injectable (defaults to Playwright driving installed Chrome with
    no user_data_dir, no persistent context and no CDP to the user's Chrome).
    """
    if launch is not None:
        return launch()
    return _default_launch()


def _default_launch() -> Session:
    # validate the override BEFORE touching Playwright (an invalid override
    # must abort naming the variable, not fail on a missing import).
    headless = not _headed()
    from playwright.sync_api import sync_playwright

    p = sync_playwright().start()
    browser = p.chromium.launch(channel="chrome", headless=headless)
    context = browser.new_context()
    page = context.new_page()
    return Session(browser, context, page)


def _headed(env=None) -> bool:
    env = os.environ if env is None else env
    raw = env.get("FA_META_AI_HEADED")
    if raw is None:
        return False
    if raw == "1":
        return True
    if raw == "0":
        return False
    raise ValueError(f"FA_META_AI_HEADED={raw!r}: must be 0 or 1")


def wait_ready(page, timeout_s: int = 30) -> None:
    """Wait until the page is really ready to type in.

    Handles the cookie banner, then requires the input present, enabled and
    focused. Raises Unexpected otherwise (the caller treats it as a block).
    """
    _dismiss_cookie_banner(page)
    box = page.locator(SELECTORS["input"])
    if not box.is_visible():
        raise Unexpected("page not ready: input not visible")
    if not box.is_enabled():
        raise Unexpected("page not ready: input not enabled")
    if not box.is_focused():
        raise Unexpected("page not ready: input not focused")


def _dismiss_cookie_banner(page) -> None:
    try:
        page.click(SELECTORS["cookie_decline"])
    except Exception:
        pass  # banner already gone or not shown this visit
