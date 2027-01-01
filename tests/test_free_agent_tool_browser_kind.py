#!/usr/bin/env python3
"""Task 4: the `browser` dispatch kind in bin/free-agent-tool.py.

D5: stub the dispatch program in dispatcher tests. D6: tmp state and settings.
"""
import contextlib
import importlib.machinery
import importlib.util
import io
import json
import os
import shutil
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "bin"))

_loader = importlib.machinery.SourceFileLoader("free_agent_tool_browser", str(ROOT / "bin" / "free-agent-tool.py"))
_spec = importlib.util.spec_from_loader("free_agent_tool_browser", _loader)
assert _spec is not None and _spec.loader is not None
fat = importlib.util.module_from_spec(_spec)
_loader.exec_module(fat)

import meta_ai_policy as policy  # noqa: E402


def _real_entry() -> dict:
    order = json.loads((ROOT / "config" / "dispatch-preferences.json").read_text())["order"]
    hits = [e for e in order if e.get("id") == "meta-ai-guest"]
    assert hits, "meta-ai-guest missing from config/dispatch-preferences.json order"
    return hits[0]


def _tmp_dirs(tmp_path):
    cfg = tmp_path / "cfg"; cfg.mkdir()
    state = tmp_path / "state"; state.mkdir()
    return cfg, state


def _opt_in(cfg):
    policy.set_enabled({"FREE_AGENTS_CONFIG_DIR": str(cfg)}, True)


def _entry(env):
    e = dict(_real_entry())
    e["timeout"] = 5
    return e


class BrowserKindTests(unittest.TestCase):
    def test_availability_reasons(self):
        tmp = Path(tempfile.mkdtemp(prefix="fa-browser-avail-"))
        self.addCleanup(shutil.rmtree, tmp)
        cfg, state = _tmp_dirs(tmp)
        env = {"FREE_AGENTS_CONFIG_DIR": str(cfg), "FA_STATE_DIR": str(state),
               "FA_META_AI_VENV": str(tmp / "no-venv"),
               "FA_DISPATCH_INCLUDE_UNTESTED": "1",  # meta-ai-guest is smoke_tested=false
               "PATH": os.environ.get("PATH", ""), "HOME": str(tmp)}
        # off by default
        self.assertEqual(fat.availability(_entry(env), env),
                         "meta.ai guest lane is off (csl → API Keys)")

        # opted in, venv missing
        _opt_in(cfg)
        self.assertEqual(fat.availability(_entry(env), env),
                         "meta.ai browser venv missing (meta_ai_policy.py install)")

        # opted in, venv present -> rate gate clear (chrome present on this machine)
        venv = tmp / "venv"; (venv / "bin").mkdir(parents=True)
        (venv / "bin" / "python").write_text("#!/bin/sh\necho fake\n", encoding="utf-8")
        env["FA_META_AI_VENV"] = str(venv)
        import meta_ai_lane as lane
        lane._default_state_dir = lambda env=None: state
        self.assertEqual(fat.availability(_entry(env), env), "")

    def test_availability_rate_gate(self):
        tmp = Path(tempfile.mkdtemp(prefix="fa-browser-rate-"))
        self.addCleanup(shutil.rmtree, tmp)
        cfg, state = _tmp_dirs(tmp)
        _opt_in(cfg)
        venv = tmp / "venv"; (venv / "bin").mkdir(parents=True)
        (venv / "bin" / "python").write_text("#!/bin/sh\necho fake\n", encoding="utf-8")
        env = {"FREE_AGENTS_CONFIG_DIR": str(cfg), "FA_STATE_DIR": str(state),
               "FA_META_AI_VENV": str(venv),
               "FA_DISPATCH_INCLUDE_UNTESTED": "1",  # meta-ai-guest is smoke_tested=false
               "PATH": os.environ.get("PATH", ""), "HOME": str(tmp)}
        import meta_ai_lane as lane
        lane._default_state_dir = lambda env=None: state
        lane.block_today(state, "captcha")
        self.assertEqual(fat.availability(_entry(env), env),
                         "meta.ai blocked for today (captcha)")

    def test_entry_is_last_free_lane_above_extensa(self):
        order = json.loads((ROOT / "config" / "dispatch-preferences.json").read_text())["order"]
        ids = [e["id"] for e in order]
        extensa_i = ids.index("extensa-qwen4-35b")
        self.assertEqual(ids[extensa_i - 1], "meta-ai-guest",
                         "meta.ai must sit directly above extensa")
        self.assertEqual(ids[-1], "extensa-qwen4-35b", "extensa must stay last")
        e = _real_entry()
        self.assertEqual(e["kind"], "browser")
        self.assertEqual(e["family"], "meta")
        self.assertEqual(e["paid"], False)
        self.assertEqual(e["experimental"], True)

    def _run_with_stub(self, env, fail_reason):
        calls = []
        def stub(entry, _prompt, _env, **_kw):
            calls.append(entry["id"])
            if entry["id"] == "meta-ai-guest":
                raise fat.DispatchFailed(fail_reason)
            return "from B"
        fat.dispatch_entry = stub
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            rc = fat.run({"prompt": "x"}, env)
        return rc, out.getvalue(), err.getvalue(), calls

    def test_off_by_default_never_dispatched(self):
        """Every other lane fails, opt-in OFF -> meta-ai-guest is never attempted."""
        tmp = Path(tempfile.mkdtemp(prefix="fa-browser-off-"))
        self.addCleanup(shutil.rmtree, tmp)
        cfg, state = _tmp_dirs(tmp)
        keys = tmp / "keys"; keys.mkdir()
        (keys / "p2").write_text("k")
        prefs = {"order": [_entry({}),
                           {"id": "B", "kind": "remote", "provider": "p2", "model": "m2",
                            "display": "B", "smoke_tested": True, "family": "fb",
                            "roles": ["operator"]}],
                 "paid_fallback": {"wall_clock_cap_s": 3600, "attempt_max_s": 900,
                                   "attempt_stall_s": 300, "min_attempt_s": 10,
                                   "min_real_attempts": 3, "min_providers": 2}}
        pf = tmp / "prefs.json"; pf.write_text(json.dumps(prefs))
        env = {"FREE_AGENTS_CONFIG_DIR": str(cfg), "FA_STATE_DIR": str(state),
               "FA_DISPATCH_INCLUDE_UNTESTED": "1",  # meta-ai-guest is smoke_tested=false
               "FA_DISPATCH_PREFS": str(pf), "LA_API_KEYS_DIR": str(keys),
               "PATH": os.environ.get("PATH", ""), "HOME": str(tmp)}
        rc, out, err, calls = self._run_with_stub(env, "meta.ai guest lane is off ...")
        self.assertEqual(rc, 0, out)
        # opted out => availability skips meta-ai-guest, so it is never attempted
        self.assertEqual(calls, ["B"], calls)
        self.assertEqual(json.loads(out)["model_used"], "B")

    def test_on_dispatches_last(self):
        """Opted in -> meta-ai-guest is reached, after every free entry."""
        tmp = Path(tempfile.mkdtemp(prefix="fa-browser-on-"))
        self.addCleanup(shutil.rmtree, tmp)
        cfg, state = _tmp_dirs(tmp)
        keys = tmp / "keys"; keys.mkdir()
        (keys / "p2").write_text("k")
        _opt_in(cfg)
        venv = tmp / "venv"; (venv / "bin").mkdir(parents=True)
        (venv / "bin" / "python").write_text("#!/bin/sh\necho fake\n", encoding="utf-8")
        prefs = {"order": [_entry({}),
                           {"id": "B", "kind": "remote", "provider": "p2", "model": "m2",
                            "display": "B", "smoke_tested": True, "family": "fb",
                            "roles": ["operator"]}],
                 "paid_fallback": {"wall_clock_cap_s": 3600, "attempt_max_s": 900,
                                   "attempt_stall_s": 300, "min_attempt_s": 10,
                                   "min_real_attempts": 3, "min_providers": 2}}
        pf = tmp / "prefs.json"; pf.write_text(json.dumps(prefs))
        env = {"FREE_AGENTS_CONFIG_DIR": str(cfg), "FA_STATE_DIR": str(state),
               "FA_META_AI_VENV": str(venv),
               "FA_DISPATCH_INCLUDE_UNTESTED": "1",  # meta-ai-guest is smoke_tested=false
               "FA_DISPATCH_PREFS": str(pf), "LA_API_KEYS_DIR": str(keys),
               "PATH": os.environ.get("PATH", ""), "HOME": str(tmp)}
        rc, out, err, calls = self._run_with_stub(env, "from meta-ai")
        self.assertEqual(rc, 0, out)
        self.assertEqual(calls, ["meta-ai-guest", "B"], calls)
        self.assertEqual(json.loads(out)["model_used"], "B")


if __name__ == "__main__":
    unittest.main()
