#!/usr/bin/env python3
"""Task 3: guard, rate state, machine lock, send and answer (the core contract).

D3: no retry after a block. D4: guard before every fill. D5: fake page only.
All state lives in a tmp FA_STATE_DIR — never the real state dir (Do-not D6).
"""
import subprocess
import sys
import time
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "bin"))
sys.path.insert(0, str(ROOT / "tests"))

import meta_ai_lane as m  # noqa: E402
from fixtures.meta_ai_fake import FakePage, make_launch  # noqa: E402


def state_dir():
    import tempfile
    d = Path(tempfile.mkdtemp(prefix="fa-meta-state-"))
    return d


class GuardTests(unittest.TestCase):
    def test_guard_refuses_account_cookie(self):
        for name in ("c_user", "xs", "sessionid", "ds_user_id"):
            page = FakePage(login_visible=True)
            page.account_cookies[name] = "v"
            session = m.open_page(make_launch(page))
            with self.assertRaises(m.GuardRefused) as exc:
                m.guard(session)
            msg = str(exc.exception)
            self.assertIn(name, msg, msg)
            self.assertNotIn("v", msg, msg)   # never the cookie value

    def test_guard_refuses_without_login_button(self):
        page = FakePage(login_visible=False)
        session = m.open_page(make_launch(page))
        with self.assertRaises(m.GuardRefused) as exc:
            m.guard(session)
        self.assertIn("Log in", str(exc.exception))

    def test_guard_passes_clean_logged_out_tab(self):
        page = FakePage(login_visible=True)
        session = m.open_page(make_launch(page))
        m.guard(session)  # does not raise

    def test_guard_runs_before_every_fill(self):
        page = FakePage(login_visible=True, attach_ok=False)
        page.account_cookies["c_user"] = "secret"
        session = m.open_page(make_launch(page))
        with self.assertRaises(m.GuardRefused):
            m.send(session, "hello\nworld")
        # guard refused, so nothing was filled or pressed
        self.assertNotIn("fill", [c[0] for c in page.calls], page.calls)
        self.assertNotIn("press", [c[0] for c in page.calls], page.calls)


class RateTests(unittest.TestCase):
    def test_rate_spacing_30s(self):
        d = state_dir()
        now = 1000.0
        self.assertEqual(m.rate_gate(d, now), "")
        m.record_send(d, now)
        # 29 s later -> still spacing
        reason = m.rate_gate(d, now + 29)
        self.assertTrue(reason.startswith("meta.ai spacing:"), reason)
        self.assertIn("1s left", reason)
        # 30 s later -> clear
        self.assertEqual(m.rate_gate(d, now + 30), "")

    def test_daily_guard_100(self):
        d = state_dir()
        base = 1000.0
        for i in range(100):
            m.record_send(d, base + i)
        self.assertEqual(m.rate_gate(d, base + 100),
                         f"meta.ai daily guard reached ({m.DAILY_LIMIT})")

    def test_day_rollover_resets(self):
        d = state_dir()
        m.record_send(d, 1000.0)
        self.assertEqual(m.rate_gate(d, 2000.0), "")  # new local day => reset

    def test_unexpected_page_blocks_for_today(self):
        d = state_dir()
        m.block_today(d, "captcha")
        self.assertEqual(m.rate_gate(d, 1000.0),
                         "meta.ai blocked for today (captcha)")
        # a second dispatch is refused by rate_gate (no retry around the block)
        self.assertEqual(m.rate_gate(d, 1000.0),
                         "meta.ai blocked for today (captcha)")


class LockTests(unittest.TestCase):
    def test_machine_lock_two_processes(self):
        d = state_dir()
        marker = d / "holder.locked"
        code = ("import sys, time\n"
                "sys.path.insert(0, %r)\n"
                "import meta_ai_lane as m\n"
                "with m.machine_lock(%r, 30):\n"
                "    open(%r, 'w').close(); time.sleep(3)"
                % (str(ROOT / "bin"), str(d), str(marker)))
        proc = subprocess.Popen([sys.executable, "-c", code],
                                stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        try:
            # wait until the holder has the lock
            t0 = time.monotonic()
            while not marker.exists() and time.monotonic() - t0 < 20:
                time.sleep(0.05)
            self.assertTrue(marker.exists(), "holder never took the lock")
            t0 = time.monotonic()
            with self.assertRaises(TimeoutError):
                with m.machine_lock(d, 1.5):
                    pass
            self.assertLess(time.monotonic() - t0, 5, "must time out fast, not wait 30 s")
        finally:
            proc.terminate()
            proc.wait(timeout=10)


class SendTests(unittest.TestCase):
    def test_prompt_delivery_records_mode(self):
        page = FakePage(login_visible=True, attach_ok=True)
        session = m.open_page(make_launch(page))
        mode = m.send(session, "line one\nline two")
        self.assertEqual(mode, "attachment")
        self.assertIn(("attach_file", "line one\nline two"), page.calls)
        self.assertIn(("press", 'input[placeholder^="Ask Meta AI"]', "Enter"), page.calls)
        self.assertNotIn("fill", [c[0] for c in page.calls])

    def test_flattened_fallback_records_mode(self):
        page = FakePage(login_visible=True, attach_ok=False)
        session = m.open_page(make_launch(page))
        mode = m.send(session, "line one\nline two")
        self.assertEqual(mode, "flattened")
        # attach_file was attempted, refused, then the flattened fill + press ran
        calls = [c[0] for c in page.calls]
        self.assertEqual(calls, ["attach_file", "fill", "press"], page.calls)
        self.assertIn(("fill", 'input[placeholder^="Ask Meta AI"]', "line one line two"),
                      page.calls)

    def test_no_cookie_values_in_messages(self):
        page = FakePage(login_visible=True)
        page.account_cookies["xs"] = "SUPER-SECRET"
        session = m.open_page(make_launch(page))
        try:
            m.guard(session)
        except m.GuardRefused as exc:
            msg = str(exc)
        else:
            raise AssertionError("expected GuardRefused")
        self.assertNotIn("SUPER-SECRET", msg)


class AnswerTests(unittest.TestCase):
    def test_answer_excludes_thinking(self):
        page = FakePage(login_visible=True)
        page.answer_text = "the answer is 42"
        page.thinking_text = "thinking block content"
        self.assertEqual(m.read_answer(page), "the answer is 42")
        self.assertNotIn("thinking block", m.read_answer(page))

    def test_read_answer_raises_on_challenge(self):
        page = FakePage(login_visible=True, challenge=True)
        page.answer_text = "something"
        with self.assertRaises(m.Unexpected):
            m.read_answer(page)


if __name__ == "__main__":
    unittest.main()
