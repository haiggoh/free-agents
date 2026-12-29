"""The `cli` dispatch kind: the agy login lane in free-agent-tool.py (Plan A Task 3).

Availability comes from agy_client.usage_cached (file cache in FA_STATE_DIR, negative TTL so a
hung check does not re-probe); dispatch goes through bin/agy-dispatch.py. All tests use the
agy stub (D1); FA_STATE_DIR points at a tmp dir (D5).
"""
import importlib.util
import json
import sys
import tempfile
import time
import unittest
from unittest import mock
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "bin"))

_spec = importlib.util.spec_from_file_location("fat_cli_kind", ROOT / "bin/free-agent-tool.py")
fat = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(fat)

STUB = ROOT / "tests" / "fixtures" / "agy-stub.sh"
ENTRY = {"id": "google-agy-hydrogen", "kind": "cli", "provider": "agy",
         "model": "gemini-4-hydrogen-high", "display": "Google Gemini 4 Hydrogen (agy sign-in)",
         "family": "google", "roles": ["operator", "reasoner", "validator"],
         "smoke_tested": True, "timeout": 300}


class Base(unittest.TestCase):
    def setUp(self):
        self._td = tempfile.TemporaryDirectory(prefix="fa-cli-kind-")
        self.tmp = Path(self._td.name)
        self.state = self.tmp / "state"          # FA_STATE_DIR
        self.log = self.tmp / "stub.log"
        self.base_env = {"AGY_BIN": str(STUB), "AGY_STUB_LOG": str(self.log),
                         "FA_STATE_DIR": str(self.state), "PATH": "/usr/bin:/bin",
                         "HOME": str(self.tmp), "PYTHONUTF8": "1",
                         "TMPDIR": tempfile.gettempdir()}

    def tearDown(self):
        self._td.cleanup()


class Availability(Base):
    def test_cli_entry_available_when_ready(self):
        self.assertEqual(fat.availability(ENTRY, self.base_env), "")

    def test_quota_floor_and_reset(self):
        env = dict(self.base_env, AGY_STUB_PCT="9")
        reason = fat.availability(ENTRY, env)
        self.assertIn("below 10%", reason)
        self.assertIn("9% left", reason)
        # advance the cache past its ttl and stub 100% -> available again (Review Focus 3)
        cache = self.state / "agy-usage.json"
        st = json.loads(cache.read_text())
        st["cached_at"] = float(st["cached_at"]) - 700.0
        cache.write_text(json.dumps(st))
        env2 = dict(self.base_env, AGY_STUB_PCT="100")
        self.assertEqual(fat.availability(ENTRY, env2), "")

    def test_hung_usage_times_out_and_skips(self):
        env = dict(self.base_env, AGY_STUB_USAGE="hang")
        t0 = time.monotonic()
        reason = fat.availability(ENTRY, env)
        self.assertLess(time.monotonic() - t0, 25.0)
        self.assertEqual(reason, "agy unreachable")
        # within the negative ttl the stub is not run again (no new log lines)
        lines_before = len(self.log.read_text().splitlines())
        self.assertEqual(fat.availability(ENTRY, env), "agy unreachable")
        self.assertEqual(len(self.log.read_text().splitlines()), lines_before)

    def test_unknown_kind_still_skipped(self):
        self.assertEqual(fat.availability({"kind": "widget"}, self.base_env),
                         "unknown kind 'widget'")

    def test_route_of_cli(self):
        self.assertIn("agy", fat.route_of(ENTRY))


class Dispatch(Base):
    def test_dispatch_entry_cli_runs_agy_dispatch(self):
        text = fat.dispatch_entry(ENTRY, "Say OK to the operator.", self.base_env)
        self.assertEqual(text, "stub ok answer")

    def test_dispatch_entry_failure_raises_redacted(self):
        env = dict(self.base_env, AGY_STUB_USAGE="not_eligible")
        with self.assertRaises(fat.DispatchFailed) as cm:
            fat.dispatch_entry(ENTRY, "prompt", env)
        msg = str(cm.exception)
        self.assertIn("not eligible", msg)
        self.assertNotIn("accounts.google.com", msg)
        self.assertNotIn("SECRET123", msg)


    def test_dispatch_entry_cli_leaves_no_scratch_dir(self):
        """M4 F2: the cli branch's scratch dir holds the PROMPT text; it is removed after both a
        success and a failure, never left behind in $TMPDIR."""
        scratch = self.tmp / "scratch"
        scratch.mkdir()
        with mock.patch.object(tempfile, "tempdir", str(scratch)):
            fat.dispatch_entry(ENTRY, "Say OK to the operator.", self.base_env)
            with self.assertRaises(fat.DispatchFailed):
                fat.dispatch_entry(ENTRY, "prompt", dict(self.base_env, AGY_STUB_USAGE="not_eligible"))
        self.assertEqual(sorted(p.name for p in scratch.iterdir()), [])


class Ladder(Base):
    def test_ladder_position(self):
        prefs = json.loads((ROOT / "config" / "dispatch-preferences.json").read_text())
        ids = [e["id"] for e in prefs["order"]]
        self.assertIn("google-agy-hydrogen", ids)
        self.assertEqual(ids.index("google-agy-hydrogen") + 1,
                         ids.index("gemini-3.8-flash"))

    def test_unpinned_attempts(self):
        import agy_client
        import contextlib
        import io

        login, key = ENTRY["id"], "gemini-3.8-flash"
        # Exercise the real shipped order, limiter-independent and offline.
        prefs = json.loads((ROOT / "config/dispatch-preferences.json").read_text())
        prefs["order"] = [e for e in prefs["order"] if e["id"] in (login, key)]
        prefs["order"].insert(0, dict(prefs["order"][1], id="paid-sentinel", paid=True))
        env = self.base_env
        original = fat.dispatch_entry
        for role, state, pct, fail, expected in [
            (None, "ready", 10, False, [login]),
            ("reasoner", "ready", 11, False, [login]),
            ("operator", "ready", 11, False, [login]),
            ("utility", "ready", 99, False, [key]),
            ("validator", "ready", None, False, [key]),
            ("validator", "ready", 9, False, [key]),
            ("validator", "not_signed_in", None, False, [key]),
            ("validator", "unreachable", None, False, [key]),
            ("validator", "ready", 80, True, [login, key]),
        ]:
            tried = []

            def send(entry, prompt, env, *args, **kwargs):
                tried.append(entry["id"])
                self.assertFalse(entry.get("paid"))
                if entry["id"] == key:
                    return "fake API"
                if fail:
                    raise fat.DispatchFailed("synthetic login failure")
                return original(entry, prompt, env, *args, **kwargs)

            out = io.StringIO()
            with self.subTest(role=role, state=state, pct=pct), contextlib.ExitStack() as stack:
                for obj, name, value in [
                    (fat, "load_preferences", prefs), (fat, "_has_key", True),
                    (fat, "local_fallback_entries", []), (fat, "_dispatch_local_only", False),
                    (agy_client, "usage_cached", agy_client.UsageStatus(state, pct, None, "")),
                ]:
                    stack.enter_context(mock.patch.object(obj, name, return_value=value))
                stack.enter_context(mock.patch.object(fat, "dispatch_entry", send))
                stack.enter_context(contextlib.redirect_stdout(out))
                payload = {"prompt": "Synthetic request"}
                if role:
                    payload["role"] = role
                self.assertEqual(fat.run(payload, env), 0)
                self.assertEqual(tried, expected)
                result = json.loads(out.getvalue())
                self.assertFalse(result["paid"])
                self.assertEqual(result["model_used"], expected[-1])



class ReviewM1(Base):
    """M1 review (run after release, 2026-12-26): the floor boundary, every reason string,
    an unknown state, and the --model argv the dispatcher hands agy-dispatch."""

    def test_ten_percent_is_still_available(self):
        env = dict(self.base_env, AGY_STUB_PCT="10")
        self.assertEqual(fat.availability(ENTRY, env), "")

    def test_every_reason_string_is_exact(self):
        import agy_client
        want = {"not_installed": "agy not installed (brew install --cask antigravity-cli)",
                "not_signed_in": "agy not signed in (csl → API Keys → Antigravity)",
                "not_eligible": "agy account not eligible (verify it in the browser)",
                "unreachable": "agy unreachable"}
        for state, reason in want.items():
            with self.subTest(state=state), mock.patch.object(
                    agy_client, "usage_cached",
                    return_value=agy_client.UsageStatus(state, None, None, "")):
                self.assertEqual(fat.availability(ENTRY, self.base_env), reason)

    def test_unknown_state_skips_without_crashing(self):
        import agy_client
        with mock.patch.object(agy_client, "usage_cached",
                               return_value=agy_client.UsageStatus("rate_limited", None, None, "")):
            reason = fat.availability(ENTRY, self.base_env)
        self.assertTrue(reason and "agy" in reason, reason)

    def test_dispatch_passes_the_entry_model_to_agy(self):
        entry = dict(ENTRY, model="gemini-4-hydrogen-zz")
        fat.dispatch_entry(entry, "Say OK.", self.base_env)
        args = [ln[4:] for ln in self.log.read_text().splitlines() if ln.startswith("arg:")]
        self.assertIn("gemini-4-hydrogen-zz", args, args)

if __name__ == "__main__":
    unittest.main()
