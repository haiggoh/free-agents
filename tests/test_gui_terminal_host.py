#!/usr/bin/env python3
"""tests/test_gui_terminal_host.py — Task 10 launch hand-off: the terminal_host contract.

Runs with FA_GUI_TERMINAL_STUB=<file>: every open_in_terminal records the request as JSON
instead of opening a terminal, so the tests are safe on any host.
"""
import json
import os
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "bin"))
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "bin" / "fa_gui"))
import terminal_host as th  # noqa: E402


class TerminalHostTests(unittest.TestCase):
    def setUp(self):
        self.stub = Path(os.environ.get("TEST_TMP") or "/tmp") / "fa-gui-th-stub.json"
        if self.stub.exists():
            self.stub.unlink()
        os.environ["FA_GUI_TERMINAL_STUB"] = str(self.stub)
        th._recent.clear()

    def tearDown(self):
        os.environ.pop("FA_GUI_TERMINAL_STUB", None)
        if self.stub.exists():
            self.stub.unlink()

    def _record(self):
        return json.loads(self.stub.read_text())

    def test_stub_records_cmd_env_cwd(self):
        r = th.open_in_terminal(["/x/csl", "--picker-launch", "a", "high"],
                                {"LA_FREE_AGENTS_VERSION": "0.67.5"}, Path("/x"))
        self.assertTrue(r.accepted, r.detail)
        rec = self._record()
        self.assertEqual(rec["cmd"], ["/x/csl", "--picker-launch", "a", "high"])
        self.assertEqual(rec["env"]["LA_FREE_AGENTS_VERSION"], "0.67.5")
        self.assertEqual(rec["cwd"], "/x")

    def test_duplicate_within_window_refused(self):
        cmd = ["/x/csl", "--picker-launch", "a"]
        self.assertTrue(th.open_in_terminal(cmd, {}, Path("/x")).accepted)
        r2 = th.open_in_terminal(cmd, {}, Path("/x"))
        self.assertFalse(r2.accepted)
        self.assertIn("duplicate", r2.detail)

    def test_empty_command_rejected(self):
        r = th.open_in_terminal([], {}, Path("/x"))
        self.assertFalse(r.accepted)

    def test_script_is_0700_and_self_deleting(self):
        # write the script directly and inspect it
        p = th._write_script(["/bin/echo", "hi"], {"A": "b c"}, Path("/tmp"))
        try:
            self.assertEqual(oct(p.stat().st_mode & 0o777), "0o700")
            body = p.read_text()
            self.assertIn("export A='b c'", body)  # shlex.quote single-quotes values with spaces
            self.assertIn("rm -f -- ", body.split("exec")[0])  # self-delete precedes exec
            self.assertTrue(body.rstrip().endswith('exec /bin/echo hi'))
        finally:
            p.unlink(missing_ok=True)


if __name__ == "__main__":
    unittest.main()
