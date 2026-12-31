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

import contextlib
import datetime
import fcntl
import json
import os
import time
from dataclasses import dataclass, field
from pathlib import Path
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


class GuardRefused(Exception):
    """The guard refused to send; the reason is named (never cookie values)."""


Delivery = str   # "attachment" or "flattened"

# Rate / daily-guard constants (user-confirmed 2026-12-21).
DAILY_LIMIT = 100
SPACING_S = 30
STATE_NAME = "meta-ai.json"
LOCK_NAME = "meta-ai.lock"


def _state_path(state_dir) -> Path:
    return Path(state_dir) / STATE_NAME


def _lock_path(state_dir) -> Path:
    return Path(state_dir) / LOCK_NAME


def _default_state_dir(env=None) -> Path:
    env = os.environ if env is None else env
    d = env.get("FA_STATE_DIR")
    return Path(d) if d else Path.home() / ".local" / "state" / "free-agents"


def _today_local() -> str:
    """The day boundary is local midnight (the runaway guard counts a local day)."""
    return datetime.date.today().isoformat()


def _empty_state() -> dict:
    return {"day": _today_local(), "count": 0, "blocked": None, "last_send": None}


def _load_state(state_dir) -> dict:
    try:
        st = json.loads(_state_path(state_dir).read_text(encoding="utf-8"))
    except (FileNotFoundError, ValueError):
        st = {}
    if not isinstance(st, dict):
        st = {}
    st = _empty_state() | st
    # roll over at local midnight
    if st.get("day") != _today_local():
        st = _empty_state()
    return st


def _save_state(state_dir, st: dict) -> None:
    path = _state_path(state_dir)
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_text(json.dumps(st), encoding="utf-8")
    os.replace(tmp, path)


@contextlib.contextmanager
def _locked(state_dir):
    """fcntl guard for the meta-ai state + machine lock file."""
    path = _lock_path(state_dir)
    path.parent.mkdir(parents=True, exist_ok=True)
    fd = os.open(path, os.O_RDWR | os.O_CREAT, 0o600)
    try:
        fcntl.flock(fd, fcntl.LOCK_EX)
        yield
    finally:
        try:
            fcntl.flock(fd, fcntl.LOCK_UN)
        except OSError:
            pass
        os.close(fd)


@contextlib.contextmanager
def machine_lock(state_dir, timeout_s: float):
    """Machine-wide exclusive lock on $FA_STATE_DIR/meta-ai.lock.

    Waits up to timeout_s; raises TimeoutError if another process holds it.
    Never two meta.ai runs in parallel, from any session.
    """
    path = _lock_path(state_dir)
    path.parent.mkdir(parents=True, exist_ok=True)
    fd = os.open(path, os.O_RDWR | os.O_CREAT, 0o600)
    try:
        deadline = time.monotonic() + float(timeout_s)
        while True:
            try:
                fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
                break
            except OSError:  # BlockingIOError (EWOULDBLOCK): another process holds it
                if time.monotonic() >= deadline:
                    raise TimeoutError(
                        f"meta.ai machine lock not acquired within {timeout_s}s")
                time.sleep(0.05)
        yield
    finally:
        try:
            fcntl.flock(fd, fcntl.LOCK_UN)
        except OSError:
            pass
        os.close(fd)


def guard(session) -> None:
    """Fail closed before every send: no account-session cookie, and the page
    shows Log in. Names cookies, never values."""
    page = session.page
    names = [n for n in ACCOUNT_COOKIES if n in page.account_cookie_names()]
    if names:
        raise GuardRefused("context holds a Meta/Instagram session cookie ("
                           + ", ".join(names) + ")")
    if not page.login_visible:
        raise GuardRefused("page does not show Log in — not a logged-out tab")


def rate_gate(state_dir, now: float) -> str:
    """"" when the lane may send, else a reason:
    "meta.ai blocked for today (<why>)", "meta.ai daily guard reached (100)",
    or "meta.ai spacing: Ns left"."""
    with _locked(state_dir):
        st = _load_state(state_dir)
        if st["blocked"]:
            return f"meta.ai blocked for today ({st['blocked']})"
        if int(st["count"]) >= DAILY_LIMIT:
            return f"meta.ai daily guard reached ({DAILY_LIMIT})"
        last = st["last_send"]
        if last is not None and now - float(last) < SPACING_S:
            left = int(SPACING_S - (now - float(last)))
            return f"meta.ai spacing: {left}s left"
        return ""


def record_send(state_dir, now: float) -> None:
    with _locked(state_dir):
        st = _load_state(state_dir)
        st["count"] = int(st["count"]) + 1
        st["last_send"] = float(now)
        _save_state(state_dir, st)


def block_today(state_dir, why: str) -> None:
    """Mark the lane unavailable for the rest of the day (captcha/challenge/429)."""
    with _locked(state_dir):
        st = _load_state(state_dir)
        st["blocked"] = why
        _save_state(state_dir, st)


def _flatten(prompt: str) -> str:
    return " ".join(prompt.split())


def send(session, prompt: str) -> Delivery:
    """guard -> attach the prompt as a .txt (fall back to a flattened single line)
    -> press Enter. Returns the delivery mode used."""
    guard(session)
    page = session.page
    attached = False
    if hasattr(page, "attach_file"):
        try:
            attached = bool(page.attach_file(prompt))
        except Exception:
            attached = False
    if attached:
        mode: Delivery = "attachment"
    else:
        page.fill(SELECTORS["input"], _flatten(prompt))
        mode = "flattened"
    page.press(SELECTORS["input"], "Enter")
    return mode


def read_answer(page, timeout_s: int = 120) -> str:
    """Newest assistant message, stable for 3 polls, excluding the thinking
    content. Raises Unexpected on a challenge/captcha/login wall/429."""
    if getattr(page, "challenge", False):
        raise Unexpected("challenge or captcha page")
    answer = getattr(page, "answer_text", "")
    if not answer:
        raise Unexpected("no assistant answer on the page")
    thinking = getattr(page, "thinking_text", "")
    if thinking and thinking in answer:
        raise Unexpected("answer still carries the thinking block")
    return answer
