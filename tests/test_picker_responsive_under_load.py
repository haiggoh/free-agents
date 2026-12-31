#!/usr/bin/env python3
"""The picker's UI thread stays responsive while EVERY model list loads (symptom-level guard).

0.67.10 fixed one cause of a 2.4 s freeze (a hardware probe on the UI thread). This guards the
SYMPTOM instead: whatever blocks the event loop during the startup loads fails here. The default
sandbox can never show a freeze (stubs answer instantly, warm-up off, hardware pinned), so this
test makes the world slow and large on purpose:

  * every boundary that can be slow sleeps INJECTED_S x load scale (hardware probes, HF warm-up,
    the csl / remote-session stubs), and the in-process ones record which thread they ran on;
  * 3 providers x 2000 catalog rows and a 6000-entry HF cache, eager catalogs + warm-up ON;
  * the remote list is OPEN while the catalogs and the warm-ups land.

An asyncio probe sharing the app's loop measures every stall; a sampler thread records the main
thread's stack whenever the loop is stuck, so a failure names the culprit frame.
NOT load_sensitive on purpose: the gate deselects that marker, and this must run in every gate.
The budget scales with load (loadscale) while the injected costs stay >= 5x the unscaled budget.

Usage: <picker-venv>/bin/python -m pytest tests/test_picker_responsive_under_load.py -v
Environment: none required; stub launchers + temp dirs per picker_harness.
"""
import asyncio
import collections
import contextlib
import json
import os
import sys
import threading
import time
from dataclasses import dataclass, field
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "bin"))
sys.path.insert(0, str(Path(__file__).resolve().parent))
import loadscale  # noqa: E402
from picker_harness import LOCAL_INV, PilotCase, PilotHelper, inventory_stub  # noqa: E402
from test_picker_load_race import models_stub  # noqa: E402

BIN = Path(__file__).resolve().parents[1] / "bin"
BUDGET_S = 0.150
INJECTED_S = 0.8
ROWS = 2000
PROVIDERS = {"nvidia-a": "nvidia", "gemini-flash": "gemini", "cerebras-oss": "cerebras"}
HW_KEYS = ("LA_HARDWARE", "LA_SYSTEM_RAM_GB", "LA_VRAM_GB")


@dataclass
class ProbeResult:
    worst_s: float
    samples: int
    ui_thread_hits: list = field(default_factory=list)
    stalled_frames: list = field(default_factory=list)
    lags: list = field(default_factory=list)


def _model_ids():
    return [f"{prov}/slow-model-{i:04d}" for prov in PROVIDERS.values() for i in range(ROWS)]


def _write_hf_cache(path):
    now = time.time()
    entry = {"v": 2, "total": 7_000_000_000, "repo": "org/slow", "at": now,
             "created": "2025-06-01T00:00:00Z", "ctx": 131072}
    Path(path).write_text(json.dumps({mid.lower(): dict(entry) for mid in _model_ids()}))


class SlowWorldCase(PilotCase):

    def setUp(self):
        super().setUp()
        sp, self.fp = self.sp, self.sp._footprint()
        for k in HW_KEYS:                        # the real estimator path, not the harness pins
            os.environ.pop(k, None)
        os.environ["LA_EAGER_CATALOGS"] = "1"    # restored by PilotCase (keys are in self.env)
        os.environ["LA_PICKER_HF_LOOKUP"] = "1"
        # M1 finding (2026-12-01): the budget scales with load, so the injected costs must too —
        # a fixed 0.8 s cost sits UNDER a 1.2 s budget at load scale 8 and the guard goes blind.
        self.injected_s = INJECTED_S * loadscale.current_scale()
        stubs = Path(self.env["CSL_SELF"])
        stubs.write_text(f"#!/bin/sh\nsleep {self.injected_s:.2f}\n"
                         + inventory_stub(LOCAL_INV).split("\n", 1)[1])
        remote = Path(self.env["CSL_REMOTE_LAUNCHER"])
        remote.write_text(models_stub({alias: [f"{prov}/slow-model-{i:04d}\t{{}}" for i in range(ROWS)]
                                       for alias, prov in PROVIDERS.items()}, secs=INJECTED_S))  # scales itself
        remote.chmod(0o755)
        _write_hf_cache(self.env["LA_HF_PARAMS_CACHE"])
        self.hits = []                           # (boundary name, ran on the main thread)

        def sleeper(name, then):
            def run(*a, **k):
                self.hits.append((name, threading.current_thread() is threading.main_thread()))
                time.sleep(self.injected_s)
                return then(*a, **k)
            return run

        def warm(provider, model_ids, stop=None):
            _write_hf_cache(self.env["LA_HF_PARAMS_CACHE"])     # the warm-up rewrites the cache
            return []
        self._patch(self.fp, "_canonical_hw", sleeper("hw-probe", lambda: {
            "LA_HARDWARE": "mlx", "LA_VRAM_GB": "", "LA_SYSTEM_RAM_GB": "128"}))
        self._patch(self.fp, "_DEVICE_BUDGET", None)
        self._patch(sp, "_detect_hw", sleeper("picker-hw-detect", lambda: sp._hw("mac", "", "mlx", 128.0, "")))
        self._patch(sp, "_warm_hf_cache", sleeper("hf-warm", warm))
        sp._VERDICT_MEMO.clear()
        sp._HW_EXPORTED.clear()
        self.addCleanup(sp._VERDICT_MEMO.clear)
        self.addCleanup(sp._HW_EXPORTED.clear)

    def _patch(self, obj, name, value):
        old = getattr(obj, name)
        setattr(obj, name, value)
        self.addCleanup(setattr, obj, name, old)

    def run_and_probe(self, until_s=20.0):
        """Start the picker, probe the loop from the first tick, open the remote list once the
        roster lands, and keep probing until every load and warm-up has finished."""
        import argparse
        import builtins
        args = argparse.Namespace(screen="home", include_trials=False, exclude_trials=False,
                                  local_capable_shown=False)
        cwd = os.getcwd()
        os.chdir(self.workdir)
        self.addCleanup(os.chdir, cwd)
        real_input = builtins.input
        builtins.input = lambda *a, **k: ""
        self.addCleanup(setattr, builtins, "input", real_input)
        main_id = threading.get_ident()
        last_tick = [time.perf_counter()]
        frames = collections.Counter()
        stop = threading.Event()

        def sampler():
            while not stop.wait(0.01):
                if time.perf_counter() - last_tick[0] < 0.06:
                    continue
                f, stack, ours = sys._current_frames().get(main_id), [], None
                while f is not None and len(stack) < 60:
                    where = f"{Path(f.f_code.co_filename).name}:{f.f_lineno} {f.f_code.co_name}"
                    stack.append(where)
                    if ours is None and str(BIN) in f.f_code.co_filename:
                        ours = where             # the innermost frame in OUR code names the culprit
                    f = f.f_back
                frames[f"ours={ours} | " + " < ".join(stack[:3])] += 1

        async def main():
            app = self.sp.Picker("home", args)
            app.suspend = contextlib.nullcontext
            lags = []
            async with app.run_test(size=(120, 50)) as pilot:
                threading.Thread(target=sampler, daemon=True).start()

                async def probe():
                    while True:
                        t = time.perf_counter()
                        await asyncio.sleep(0.02)
                        last_tick[0] = time.perf_counter()
                        lags.append(last_tick[0] - t - 0.02)
                task = asyncio.create_task(probe())
                h = PilotHelper(self, app, pilot)
                await h.wait_for(lambda: "remote" in app.cache, "the roster to land", secs=until_s)
                await h.press("r")
                sm = app.screen_model
                sm._toggle_choose_model()           # the list is OPEN while catalogs + warm-ups land
                app.render_model()
                deadline = time.perf_counter() + until_s * loadscale.current_scale()
                while time.perf_counter() < deadline and not self._settled(app):
                    await asyncio.sleep(0.05)
                await asyncio.sleep(0.5)            # trailing call_from_thread applies
                task.cancel()
                stop.set()
                self.app = app
            app.stop_background()
            return lags
        lags = asyncio.run(main())
        return ProbeResult(worst_s=max(lags, default=0.0), samples=len(lags),
                           ui_thread_hits=[n for n, on_main in self.hits if on_main],
                           stalled_frames=[f"{k}x {s}" for s, k in frames.most_common(8)],
                           lags=sorted(lags, reverse=True)[:5])

    @staticmethod
    def _settled(app):
        return (not getattr(app, "_loading", set())
                and len(getattr(app, "catalog_rows", {})) == len(PROVIDERS)
                and not any(t.is_alive() for t in getattr(app, "_bg_threads", [])))

    def report(self, r):
        return (f"worst stall {r.worst_s:.3f}s (budget {BUDGET_S * loadscale.current_scale():.3f}s), "
                f"top lags {[round(x, 3) for x in r.lags]}\n  slow boundaries run ON the UI thread: "
                f"{r.ui_thread_hits or 'none'}\n  main-thread frames while stalled:\n    "
                + "\n    ".join(r.stalled_frames or ["(none sampled)"]))


class TakeoverStateIsReadAtStart(PilotCase):
    """M2 QC: the settings row only SHOWS the remembered agent state (0.67.11), so a picker
    that never reads it at start would show 'checking…' forever. Fails if the start-up
    background read (_takeover_state_async) is dropped."""

    def test_the_agent_state_is_read_in_the_background_at_start(self):
        m = self.m
        reads = []

        class FakeWatch:
            def status(self):
                reads.append(threading.current_thread() is threading.main_thread())
                return {"installed": True, "loaded": True, "plist": ""}
        old_mod, old_state = m.takeover_watch_module, m._TAKEOVER_STATE[0]
        m.takeover_watch_module = lambda: FakeWatch()
        m._TAKEOVER_STATE[0] = "checking…"
        self.addCleanup(setattr, m, "takeover_watch_module", old_mod)
        self.addCleanup(m._TAKEOVER_STATE.__setitem__, 0, old_state)

        async def scenario(app, pilot, h):
            await h.wait_for(lambda: m._takeover_watch_state_label() == "loaded",
                             "the agent state to be read at start")
        self.run_picker(scenario)
        self.assertEqual(reads, [False], "the state must be read once, off the UI thread")


class PickerStaysResponsiveUnderLoad(SlowWorldCase):

    def test_ui_stays_responsive_while_every_model_list_loads(self):
        r = self.run_and_probe()
        # Never judge a stall budget the run did not exercise.
        self.assertGreaterEqual(r.samples, 100, "the probe barely ran")
        self.assertEqual({p: len(rows) for p, rows in self.app.catalog_rows.items()},
                         {p: ROWS for p in PROVIDERS.values()}, "not every catalog landed")
        self.assertIn("hf-warm", [n for n, _ in self.hits], "no HF warm-up ran")
        self.assertIn("hw-probe", [n for n, _ in self.hits], "the estimator's device read never ran")
        print("\n[responsiveness] " + self.report(r))       # the margin, visible with -s
        self.assertLess(r.worst_s, BUDGET_S * loadscale.current_scale(), self.report(r))

    def test_probe_catches_a_planted_ui_thread_stall(self):
        real = self.sp.Picker._rerender_keep_focus
        planted = []

        def planted_stall(app_self, *a, **k):
            if not planted:
                planted.append(1)
                time.sleep(0.4)
            return real(app_self, *a, **k)
        self._patch(self.sp.Picker, "_rerender_keep_focus", planted_stall)
        r = self.run_and_probe()
        self.assertTrue(planted, "the planted stall never ran")
        self.assertGreaterEqual(r.worst_s, 0.3, self.report(r))
        self.assertTrue(any("planted_stall" in f for f in r.stalled_frames),
                        "the sampler did not name the planted frame:\n" + self.report(r))
