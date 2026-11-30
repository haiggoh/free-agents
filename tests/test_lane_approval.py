#!/usr/bin/env python3
"""F3 (0.67.1): LA_LIMITER_PRIORITY=1 alone grants nothing.

bin/rate_limiter.py _owner_opts: the env var only counts when the owners map holds an
entry for this owner that was written through the gated CLI with --user-approved —
exactly what the launchers' --priority arm does after LA_SESSION_ID is final
(bin/rl-lane-owner-write.sh -> `rate_limiter set-owner <owner> --priority --user-approved`)
and what the picker's lane-toggle does. An agent that merely exports the env var keeps
class "normal" and zero lane grants.
"""
import importlib.util
import json
import os
import subprocess
import tempfile
import unittest
import unittest.mock
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
BIN = REPO / "bin"
FROZEN = 1_000_000.0

spec = importlib.util.spec_from_file_location("rate_limiter", BIN / "rate_limiter.py")
assert spec is not None and spec.loader is not None
rl = importlib.util.module_from_spec(spec)
spec.loader.exec_module(rl)

SID_FINAL_MARKER = "grep -o '\"session_id\":\"[^\"]*\"'"   # LA_SESSION_ID re-derived from SESSION_IDENTITY


def _clean_env(**extra):
    env = {k: v for k, v in os.environ.items()
           if not k.startswith("LA_NVIDIA_") and not k.startswith("LA_LIMITER_")}
    env.update(extra)
    return env


class EnvPriorityGrantTests(unittest.TestCase):
    """The grant point: _owner_opts + the waiter class + the lane share cap."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.path = os.path.join(self.tmp.name, "state")
        cfg = tempfile.TemporaryDirectory()
        self.addCleanup(cfg.cleanup)
        patcher = unittest.mock.patch.dict(os.environ, _clean_env(
            FREE_AGENTS_CONFIG_DIR=cfg.name, LA_LIMITER_OWNER="sess-A",
            LA_LIMITER_PRIORITY="1"), clear=True)
        patcher.start()
        self.addCleanup(patcher.stop)

    def _state(self):
        with open(self.path) as f:
            return json.load(f)

    def _register_waiter(self, owners_seed):
        with open(self.path, "w") as f:
            json.dump({"stamps": [], "limit": 4, "owners": owners_seed}, f)
        b = rl.SlidingWindowLimiter(self.path, rpm=4, clock=lambda: FROZEN)
        for _ in range(4):
            self.assertEqual(b.try_acquire(), 0.0)          # fill the window
        tok = rl._waiter_token("sess-A")
        self.assertGreater(b.try_acquire(token=tok), 0.0)   # registers the waiter
        b.try_acquire(token=tok)                             # poll -> class refreshed
        return tok

    def test_env_priority_without_an_owners_entry_grants_nothing(self):
        tok = self._register_waiter(owners_seed={"sess-B": {}})   # no entry for sess-A
        w = self._state()["waiters"][tok]
        self.assertEqual(w["class"], "normal",
                         "env alone must not rank the owner priority")
        st = self._state()
        self.assertEqual(rl._prio_grants_sliding(st["stamps"], st.get("owners", {})), 0,
                         "env alone must not count toward the lane share cap")

    def test_env_with_unapproved_entry_grants_nothing(self):
        # planted opposite of the control: an entry exists but was never user-approved
        tok = self._register_waiter(owners_seed={"sess-A": {"priority": False}})
        w = self._state()["waiters"][tok]
        self.assertEqual(w["class"], "normal")
        st = self._state()
        self.assertEqual(rl._prio_grants_sliding(st["stamps"], st.get("owners", {})), 0)

    def test_owners_entry_written_by_set_owner_still_grants(self):
        # control: exactly what `set-owner --priority --user-approved` persists
        tok = self._register_waiter(
            owners_seed={"sess-A": {"priority": True, "approved_by_user": True}})
        w = self._state()["waiters"][tok]
        self.assertEqual(w["class"], "priority")
        st = self._state()
        self.assertEqual(rl._prio_grants_sliding(st["stamps"], st.get("owners", {})), 4)


class LauncherPriorityDeliveryTests(unittest.TestCase):
    """The --priority arm of both launchers leaves a user-approved owners entry."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.path = os.path.join(self.tmp.name, "state")
        cfg = tempfile.TemporaryDirectory()
        self.addCleanup(cfg.cleanup)
        with open(self.path, "w") as f:
            json.dump({"stamps": [], "limit": 40}, f)
        patcher = unittest.mock.patch.dict(os.environ, _clean_env(
            FREE_AGENTS_CONFIG_DIR=cfg.name, LA_NVIDIA_THROTTLE_STATE=self.path,
            LA_LIMITER_OWNER="sess-launch"), clear=True)
        patcher.start()
        self.addCleanup(patcher.stop)

    def test_owner_write_helper_help_and_unknown_flag(self):
        r = subprocess.run(["bash", str(BIN / "rl-lane-owner-write.sh"), "--help"],
                           capture_output=True, text=True)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("set-owner", r.stdout)
        r = subprocess.run(["bash", str(BIN / "rl-lane-owner-write.sh"), "--bogus"],
                           capture_output=True, text=True)
        self.assertNotEqual(r.returncode, 0)
        self.assertIn("unknown flag", r.stderr)

    def test_priority_arm_leaves_the_owners_entry(self):
        # delivery: the exact write the launchers perform after LA_SESSION_ID is final
        r = subprocess.run(["bash", str(BIN / "rl-lane-owner-write.sh")],
                           capture_output=True, text=True)
        self.assertEqual(r.returncode, 0, r.stderr)
        with open(self.path) as f:
            owners = json.load(f)["owners"]
        self.assertEqual(owners["sess-launch"]["priority"], True)
        self.assertEqual(owners["sess-launch"].get("approved_by_user"), True)

    def test_both_launchers_record_the_flag_and_write_after_session_id_is_final(self):
        for name in ("remote-session.sh", "launch-claude-agent.sh"):
            with self.subTest(launcher=name):
                src = (BIN / name).read_text()
                # xtrace of a --help run proves the --priority arm records the request
                r = subprocess.run(["bash", "-x", str(BIN / name), "--priority", "--help"],
                                   capture_output=True, text=True)
                self.assertIn("LA_PRIORITY_REQUESTED=1", r.stderr,
                              f"{name}: --priority arm must record LA_PRIORITY_REQUESTED=1")
                # the owners-entry write must sit AFTER LA_SESSION_ID is finalised from
                # SESSION_IDENTITY (brief F3: the write needs the final session id)
                self.assertIn("rl-lane-owner-write.sh", src)
                self.assertIn(SID_FINAL_MARKER, src)
                self.assertGreater(src.index("rl-lane-owner-write.sh"),
                                   src.index(SID_FINAL_MARKER),
                                   f"{name}: the owners-entry write must come after "
                                   "LA_SESSION_ID is finalised")


if __name__ == "__main__":
    unittest.main(verbosity=2)
