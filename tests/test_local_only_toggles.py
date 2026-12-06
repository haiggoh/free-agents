"""Two opt-in csl toggles are the ONLY source of local-only behaviour (user, 2026-12-06).

  l  "Local sessions: ONLY local agents + handovers"  (local_registry.agents_local_only)
  c  "Cloud sessions: ONLY local dispatches"           (local_registry.cloud_dispatch_local_only)

Both default OFF. A session's kind comes from ANTHROPIC_BASE_URL: localhost on the LiteLLM proxy
band (4141-4190) is a REMOTE free-API session, other localhost ports a LOCAL model session, anything
else CLOUD. The handover half of `l` is enforced at the session's PreToolUse(Bash) choke point
(hooks/guard-own-endpoint.py), the only step every handover route shares.
"""
import importlib.util
import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "bin"))

import local_only_policy as lop  # noqa: E402
import session_menu_state as sms  # noqa: E402

_spec = importlib.util.spec_from_file_location("fat_toggles", ROOT / "bin/free-agent-tool.py")
fat = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(fat)

LOCAL = "http://127.0.0.1:8000"
REMOTE = "http://127.0.0.1:4145"
CLOUD = "https://llm-gateway.example.invalid"

PREFS = {"order": [
    {"id": "r1", "kind": "remote", "provider": "gemini", "model": "m", "display": "R1"},
    {"id": "l1", "kind": "local", "alias": "a1", "display": "L1"},
]}


class ToggleStore(unittest.TestCase):
    def setUp(self):
        self._td = tempfile.TemporaryDirectory()
        self.cfg = Path(self._td.name)
        self._env = mock.patch.dict(os.environ, {"FREE_AGENTS_CONFIG_DIR": str(self.cfg)})
        self._env.start()

    def tearDown(self):
        self._env.stop()
        self._td.cleanup()

    def set_toggles(self, local=None, cloud=None):
        sms.save_local_registry(self.cfg, {"agents_local_only": local,
                                           "cloud_dispatch_local_only": cloud})


class SessionKindTest(unittest.TestCase):
    def test_kinds(self):
        self.assertEqual(lop.session_kind({"ANTHROPIC_BASE_URL": LOCAL}), "local")
        self.assertEqual(lop.session_kind({"ANTHROPIC_BASE_URL": REMOTE}), "remote")
        self.assertEqual(lop.session_kind({"ANTHROPIC_BASE_URL": CLOUD}), "cloud")
        self.assertEqual(lop.session_kind({}), "cloud")

    def test_band_override(self):
        env = {"ANTHROPIC_BASE_URL": "http://localhost:5001",
               "LA_REMOTE_PROXY_PORT_MIN": "5000", "LA_REMOTE_PROXY_PORT_MAX": "5010"}
        self.assertEqual(lop.session_kind(env), "remote")


class PolicyTest(ToggleStore):
    def test_defaults_off(self):
        for url in (LOCAL, REMOTE, CLOUD):
            env = {"ANTHROPIC_BASE_URL": url}
            self.assertFalse(lop.dispatch_local_only(env), url)
            self.assertFalse(lop.handover_local_only(env), url)

    def test_local_toggle(self):
        self.set_toggles(local=True)
        self.assertTrue(lop.dispatch_local_only({"ANTHROPIC_BASE_URL": LOCAL}))
        self.assertTrue(lop.handover_local_only({"ANTHROPIC_BASE_URL": LOCAL}))
        # a remote free-API session is not a local session (was misread before 0.73)
        self.assertFalse(lop.dispatch_local_only({"ANTHROPIC_BASE_URL": REMOTE}))
        self.assertFalse(lop.dispatch_local_only({"ANTHROPIC_BASE_URL": CLOUD}))

    def test_cloud_toggle(self):
        self.set_toggles(cloud=True)
        self.assertTrue(lop.dispatch_local_only({"ANTHROPIC_BASE_URL": CLOUD}))
        self.assertFalse(lop.handover_local_only({"ANTHROPIC_BASE_URL": CLOUD}))   # dispatches only
        self.assertFalse(lop.dispatch_local_only({"ANTHROPIC_BASE_URL": LOCAL}))
        self.assertFalse(lop.dispatch_local_only({"ANTHROPIC_BASE_URL": REMOTE}))


class CandidatesTest(ToggleStore):
    def ids(self, url):
        with mock.patch.object(fat, "availability", return_value=""):
            return [e["id"] for e in fat.candidates(PREFS, {"ANTHROPIC_BASE_URL": url})]

    def test_cloud_toggle_filters_remote(self):
        self.set_toggles(cloud=True)
        self.assertEqual(self.ids(CLOUD), ["l1"])

    def test_cloud_toggle_off_keeps_remote(self):
        self.assertEqual(self.ids(CLOUD), ["r1", "l1"])

    def test_local_toggle_filters_in_local_session_only(self):
        self.set_toggles(local=True)
        self.assertEqual(self.ids(LOCAL), ["l1"])
        self.assertEqual(self.ids(REMOTE), ["r1", "l1"])


class MenuRowsTest(unittest.TestCase):
    """Drives the real CloudConfigScreen action table: label, default, and the saved value."""

    def screen(self):
        import session_picker_model as spm
        saved = []
        s = spm.Settings()
        s.on_local_registry_saved = saved.append
        return spm.CloudConfigScreen(s), s, saved

    def test_rows_default_off(self):
        scr, _, _ = self.screen()
        rows = {a.key: a.label for a in scr.actions()}
        self.assertIn("Local sessions: ONLY local agents + handovers", rows["l"])
        self.assertIn("Cloud sessions: ONLY local dispatches", rows["c"])
        self.assertTrue(rows["l"].endswith("OFF") and rows["c"].endswith("OFF"), rows)

    def test_cloud_row_toggles_and_persists(self):
        scr, s, saved = self.screen()
        row = {a.key: a for a in scr.actions()}["c"]
        row.run()
        self.assertIs(s.local_registry.get("cloud_dispatch_local_only"), True)
        self.assertEqual(saved[-1], {"cloud_dispatch_local_only": True})
        self.assertTrue({a.key: a.label for a in scr.actions()}["c"].endswith("ON"))

    def test_lifecycle_row_default_on_toggles_and_persists(self):
        """csl switch `k` (local_registry.server_lifecycle): default ON, read by server_holders."""
        scr, s, saved = self.screen()
        rows = {a.key: a.label for a in scr.actions()}
        self.assertIn("Stop local servers when their purpose ends", rows["k"])
        self.assertTrue(rows["k"].endswith("ON"), rows)          # default ON
        row = {a.key: a for a in scr.actions()}["k"]
        row.run()                                                  # ON -> OFF
        self.assertIs(s.local_registry.get("server_lifecycle"), False)
        self.assertEqual(saved[-1], {"server_lifecycle": False})
        self.assertTrue({a.key: a.label for a in scr.actions()}["k"].endswith("OFF"))
        row.run()                                                  # OFF -> ON
        self.assertIs(s.local_registry.get("server_lifecycle"), True)


class HandoverGuardTest(ToggleStore):
    HOOK = ROOT / "hooks/guard-own-endpoint.py"

    def run_hook(self, url, command):
        env = {k: v for k, v in os.environ.items() if k != "LA_GUARD_DISABLE"}
        roster = self.cfg / "remote-agents.sh"
        roster.write_text('  "gemini-3.8-flash|gemini|m|G|renewing_free|n"\n'
                          '  "glm-5.3|nvidia|m|G|renewing_free|n"\n', encoding="utf-8")
        env.update({"ANTHROPIC_BASE_URL": url, "FREE_AGENTS_CONFIG_DIR": str(self.cfg),
                    "LA_GUARD_ROSTER": str(roster)})
        payload = {"tool_name": "Bash", "tool_input": {"command": command}}
        p = subprocess.run([sys.executable, str(self.HOOK)], input=json.dumps(payload),
                           capture_output=True, text=True, env=env, timeout=30)
        return p

    def denied(self, p):
        return p.returncode == 2 or '"deny"' in p.stdout

    LAUNCH = "remote-session.sh gemini-3.8-flash --prompt-file /tmp/handoff.md"

    def test_local_toggle_on_denies_remote_handover(self):
        self.set_toggles(local=True)
        p = self.run_hook(LOCAL, self.LAUNCH)
        self.assertTrue(self.denied(p), p.stdout + p.stderr)
        self.assertIn("Local sessions: ONLY local agents + handovers", p.stdout + p.stderr)

    def test_local_toggle_on_denies_cloud_window(self):
        self.set_toggles(local=True)
        p = self.run_hook(LOCAL, "launch-claude-session --prompt-file /tmp/h.md")
        self.assertTrue(self.denied(p), p.stdout + p.stderr)

    def test_toggle_off_allows(self):
        p = self.run_hook(LOCAL, self.LAUNCH)
        self.assertFalse(self.denied(p), p.stdout + p.stderr)

    def test_cloud_session_allows(self):
        self.set_toggles(local=True, cloud=True)
        p = self.run_hook(CLOUD, self.LAUNCH)
        self.assertFalse(self.denied(p), p.stdout + p.stderr)

    def test_readonly_subcommands_allowed(self):
        self.set_toggles(local=True)
        for cmd in ("remote-session.sh --inventory", "remote-session.sh --verify glm-5.3",
                    "git show HEAD:bin/remote-session.sh", "csl"):
            p = self.run_hook(LOCAL, cmd)
            self.assertFalse(self.denied(p), cmd + p.stdout + p.stderr)


class TakeoverRouteTest(unittest.TestCase):
    """The out-of-session handover route (budget-wall takeover → takeover_watch) cannot start
    from a LOCAL session: the capture ignores loopback endpoints. That premise is why the `l`
    guard lives only at the PreToolUse(Bash) choke point — pin it (M1 QC finding, rebutted)."""

    def test_capture_ignores_local_session_endpoint(self):
        spec = importlib.util.spec_from_file_location("bwc", ROOT / "bin/budget-wall-capture.py")
        bwc = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(bwc)
        self.assertTrue(bwc._is_loopback(LOCAL))
        self.assertFalse(bwc._is_loopback(CLOUD))


if __name__ == "__main__":
    unittest.main()
