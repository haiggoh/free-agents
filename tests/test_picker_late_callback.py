#!/usr/bin/env python3
"""A background loader that lands while the picker is shutting down must not crash (user report
2026-12-04: Thread-27 _load_in_thread -> _loaded -> _set_policy -> NoMatches '#policy').

Teardown empties the screen stack while the event loop still runs, so call_from_thread still
delivers and the callback's query_one finds nothing. The existing `except RuntimeError` only
covered the later moment when the loop is already closed.
"""
import asyncio
import argparse
import contextlib
import os
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from picker_harness import PilotCase  # noqa: E402


class LateCallback(PilotCase):
    def _run(self, during, after):
        cwd = os.getcwd()
        os.chdir(self.workdir)
        self.addCleanup(os.chdir, cwd)
        out = {}

        async def main():
            args = argparse.Namespace(screen="home", include_trials=False, exclude_trials=False,
                                      local_capable_shown=False)
            app = self.sp.Picker("home", args)
            app.suspend = contextlib.nullcontext
            async with app.run_test(size=(120, 50)) as pilot:
                await pilot.pause(0.5)
                await during(app, out)
            await after(app, out)          # app torn down, event loop still alive
            app.stop_background()

        asyncio.run(main())
        return out

    def test_loader_finishing_after_teardown_is_dropped_not_raised(self):
        async def during(app, out):
            pass

        async def after(app, out):
            out["closing"] = (getattr(app, "_closing", None), app.is_running)
            try:   # the REAL loader, from a worker thread, exactly as the crash ran
                await asyncio.to_thread(app._load_in_thread, "remote")
                out["late"] = "ok"
            except Exception as exc:
                out["late"] = f"{type(exc).__name__}: {exc}"

        out = self._run(during, after)
        self.assertEqual(out["late"], "ok", out)

    def test_live_callbacks_still_run_and_live_errors_still_raise(self):
        async def during(app, out):
            from textual.widgets import Static
            await asyncio.to_thread(app._from_thread, app._set_policy, "LIVE-POLICY-X")
            out["policy"] = str(app.query_one("#policy", Static).render())
            try:
                app._unless_closing(app.query_one, "#no-such-node")
                out["live_error"] = "swallowed"
            except Exception as exc:
                out["live_error"] = type(exc).__name__

        async def after(app, out):
            pass

        out = self._run(during, after)
        self.assertIn("LIVE-POLICY-X", out["policy"])
        self.assertEqual(out["live_error"], "NoMatches", "the guard must not hide bugs while running")


class EveryThreadGoesThroughTheGuard(unittest.TestCase):
    def test_only_the_helper_calls_call_from_thread(self):
        # Barrier: a new background thread that calls call_from_thread directly would bring the
        # shutdown crash back; the helper is the one choke point.
        src = (Path(__file__).resolve().parents[1] / "bin" / "session_picker.py").read_text()
        calls = [ln.strip() for ln in src.splitlines()
                 if "call_from_thread(" in ln and not ln.lstrip().startswith("#")
                 and '"""' not in ln]
        self.assertEqual(calls, ["return self.call_from_thread(self._unless_closing, fn, *args)"], calls)


if __name__ == "__main__":
    unittest.main()
