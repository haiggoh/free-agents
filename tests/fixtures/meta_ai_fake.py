"""tests/fixtures/meta_ai_fake.py — a fake meta.ai page for lane tests (Task 2-4).

Records every call so tests can assert behaviour (guard before every fill, no
user profile, cookie banner declined, …) without importing Playwright or
touching the live site (Do-not D5). A test plants state (account cookies,
login-button visibility, input readiness) and the fake answers like the page.

Usage:
    from tests.fixtures.meta_ai_fake import FakePage, make_launch
    page = FakePage()
    launch = make_launch(page)
    session = open_page(launch)          # session.page is the fake page
"""
from __future__ import annotations

from dataclasses import dataclass, field


class FakeLocator:
    """A minimal locator standing in for Playwright's Locator."""
    def __init__(self, page, selector: str):
        self.page = page
        self.selector = selector

    def is_visible(self) -> bool:
        return self.page._visible(self.selector)

    def is_enabled(self) -> bool:
        return self.page._enabled(self.selector)

    def is_focused(self) -> bool:
        return self.page._focused(self.selector)


@dataclass
class FakePage:
    """A fake meta.ai page. Calls are recorded in .calls as (method, selector)."""
    calls: list = field(default_factory=list)
    cookie_banner: bool = True
    login_visible: bool = True
    input_visible: bool = True
    input_enabled: bool = True
    input_focused: bool = False
    account_cookies: dict = field(default_factory=dict)
    submitted: bool = False
    last_prompt: str = ""
    delivery_mode: str = ""
    attach_ok: bool = True          # set False to force the flattened fallback
    challenge: bool = False         # set True to make read_answer raise Unexpected
    answer_text: str = ""
    thinking_text: str = ""

    # --- Playwright-like surface used by meta_ai_lane --------------------

    def locator(self, selector: str) -> FakeLocator:
        self.calls.append(("locator", selector))
        return FakeLocator(self, selector)

    def click(self, selector: str) -> None:
        self.calls.append(("click", selector))
        if selector == "text=Decline optional cookies":
            self.cookie_banner = False

    def fill(self, selector: str, value: str) -> None:
        self.calls.append(("fill", selector, value))
        if selector == 'input[placeholder^="Ask Meta AI"]':
            self.input_value = value
            self.last_prompt = value

    def press(self, selector: str, key: str) -> None:
        self.calls.append(("press", selector, key))

    def attach_file(self, prompt: str) -> bool:
        self.calls.append(("attach_file", prompt))
        return self.attach_ok

    def goto(self, url: str) -> None:
        self.calls.append(("goto", url))

    # --- guard surface ---------------------------------------------------

    def account_cookie_names(self) -> list[str]:
        return [name for name in ("c_user", "xs", "sessionid", "ds_user_id")
                if name in self.account_cookies]

    # --- state the lane reads -------------------------------------------

    def _visible(self, selector):
        if selector == 'input[placeholder^="Ask Meta AI"]':
            return self.input_visible
        if selector == "text=Log in":
            return self.login_visible
        return True

    def _enabled(self, selector):
        if selector == 'input[placeholder^="Ask Meta AI"]':
            return self.input_enabled
        return True

    def _focused(self, selector):
        if selector == 'input[placeholder^="Ask Meta AI"]':
            return self.input_focused
        return True

    def has_account_cookie(self) -> bool:
        return any(name in self.account_cookies for name in
                   ("c_user", "xs", "sessionid", "ds_user_id"))


def make_launch(page: FakePage):
    """Return a launch callable that returns a Session wrapping `page`."""
    class _Browser:
        def close(self):
            page.calls.append(("browser.close",))

    class _Context:
        def close(self):
            page.calls.append(("context.close",))
        def new_page(self):
            return page

    def launch():
        return _Session(_Browser(), _Context(), page)

    return launch


@dataclass
class _Session:
    browser: object
    context: object
    page: object

    def close(self):
        self.context.close()
        self.browser.close()
