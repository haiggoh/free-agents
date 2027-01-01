#!/usr/bin/env python3
"""The keyless local-only guard (user hard requirement 2026-12-21, waypoint
keyless-local-only-guard): a machine with NO ~/.api_keys and NO logins never crashes and
never is pestered — every surface degrades gracefully. The per-surface units live in their
own files (test_remote_key_gating: the no-key instruction row; test_session_ladder:
nothing-eligible returns None + reasons; test_free_agent_tool_preferences: sparse setups and
the 'no keys' hard failure). This file pins the END STATE in a real process: the SHIPPED
tool run with a MISSING keys dir — the strict local-only user who never ran the wizard.
"""
import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
TOOL = ROOT / "bin" / "free-agent-tool.py"


class KeylessLocalOnlyGuard(unittest.TestCase):
    def setUp(self):
        self._td = tempfile.TemporaryDirectory(prefix="fa-keyless-guard-")
        self.tmp = Path(self._td.name)
        # LA_API_KEYS_DIR does NOT exist: the strict local-only machine (no wizard ever run);
        # HOME points at the sandbox so no real user state leaks in either.
        self.env = {"LA_API_KEYS_DIR": str(self.tmp / "api_keys"),
                    "HOME": str(self.tmp),
                    "FA_STATE_DIR": str(self.tmp / "state"),
                    "PATH": "/usr/bin:/bin", "PYTHONUTF8": "1"}

    def tearDown(self):
        self._td.cleanup()

    def _run(self, *args, stdin=None):
        return subprocess.run([sys.executable, str(TOOL), *args], input=stdin,
                              capture_output=True, text=True, env=self.env, timeout=120)

    def test_list_with_missing_keys_dir_is_graceful(self):
        r = self._run("--list")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("no key", r.stdout)             # remote lanes say WHY, honestly
        self.assertNotIn("Traceback", r.stderr)

    def test_dispatch_attempt_without_keys_fails_loudly_not_broken(self):
        payload = json.dumps({"prompt": "hi"})
        r = self._run("--out", str(self.tmp / "out.json"), stdin=payload)
        self.assertNotEqual(r.returncode, 0)          # honest failure, never a fake success
        self.assertIn("no keys", r.stderr)
        self.assertNotIn("Traceback", r.stderr)

    def test_api_keys_screen_builds_with_missing_keys_dir(self):
        # the picker surface: an in-process build over a MISSING keys dir renders, no raise
        sys.path.insert(0, str(ROOT / "bin"))
        import session_picker_model as m
        old = os.environ.get("LA_API_KEYS_DIR")
        os.environ["LA_API_KEYS_DIR"] = str(self.tmp / "api_keys")
        try:
            scr = m.APIKeysScreen(m.Settings())
            groups = [g.id for g in scr.groups() if not g.id.startswith("__")]
            self.assertTrue(groups, "the provider list still renders keyless")
        finally:
            if old is None:
                os.environ.pop("LA_API_KEYS_DIR", None)
            else:
                os.environ["LA_API_KEYS_DIR"] = old


if __name__ == "__main__":
    unittest.main()
