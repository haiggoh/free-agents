#!/usr/bin/env python3
"""tests/test_midstream_nudge.py — the mid-stream-cut Stop hook must CONTINUE the session.

WHAT THIS PROTECTS. When a provider cuts a response mid-stream, the proxy ends the stream
validly (stop_reason end_turn) and leaves a sidecar note. A Stop hook that only PRINTS that
note (exit 0, plain stdout) is displayed and nothing more: Claude Code ends the turn and the
session sits until the user types (measured 2026-12-02, fa 0.68.0). Only a
`{"decision": "block", "reason": ...}` payload makes the session carry on by itself.

METHOD. The hook runs as a real subprocess with a controlled env + stdin payload, asserted by
OUTCOME: the JSON it prints. A capped run must NOT block (no endless resume loop when the same
oversized call is cut again and again).

Usage: python3 tests/test_midstream_nudge.py [--help]
"""
import json
import os
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
HOOK = ROOT / "hooks" / "midstream-nudge.py"
PORT = "4199"


class MidstreamNudgeTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.rundir = Path(self.tmp.name)

    def _note(self, age_s: float = 0.0):
        (self.rundir / f"proxy-{PORT}.midstream.json").write_text(json.dumps({
            "at": time.time() - age_s, "reason": "Timeout", "secs": 601, "split": False,
            "agent": "[free-agents] mid-stream cut (Timeout, 601 s of silence): Write large "
                     "files in parts."}))

    def _run(self, session="s1", base_url=f"http://127.0.0.1:{PORT}"):
        env = {k: v for k, v in os.environ.items() if k != "ANTHROPIC_BASE_URL"}
        env["LA_REMOTE_RUNDIR"] = str(self.rundir)
        if base_url:
            env["ANTHROPIC_BASE_URL"] = base_url
        payload = json.dumps({"session_id": session, "hook_event_name": "Stop",
                              "stop_hook_active": False})
        r = subprocess.run([sys.executable, str(HOOK)], input=payload, env=env,
                           capture_output=True, text=True, timeout=20)
        self.assertEqual(r.returncode, 0, r.stderr)
        return r.stdout

    def test_fresh_note_blocks_the_stop_so_the_session_continues(self):
        self._note()
        out = json.loads(self._run())
        self.assertEqual(out.get("decision"), "block", out)
        self.assertIn("Write large files in parts", out["reason"])
        self.assertNotIn('reply "continue"', out["reason"].lower())
        self.assertIn("[free-agents]", out.get("systemMessage", ""))
        # 0.97.1: the recovery reason carries the clock (cut time + now) and the budget-first
        # instruction — without it the model resumes at the old plan's pace (measured 2026-12-21).
        self.assertIn("re-derive the remaining budget", out["reason"])
        self.assertRegex(out["reason"], r"stream died at \d{4}-\d{2}-\d{2} \d{2}:\d{2}:\d{2} UTC")
        self.assertRegex(out["reason"], r"it is now \d{4}-\d{2}-\d{2} \d{2}:\d{2}:\d{2} UTC")

    def test_malformed_at_is_dropped_quietly_never_crashes(self):
        # Review F2 (glm/O-5b-midstream): a note whose "at" is null or non-numeric must be
        # dropped quietly (old stale-note semantics), never raise — a raised hook prints no
        # block JSON and the auto-resume never happens.
        for bad in (None, "2026-12-21T10:00:00Z", "not-a-number"):
            (self.rundir / f"proxy-{PORT}.midstream.json").write_text(json.dumps(
                {"at": bad, "reason": "Timeout", "secs": 601, "agent": "[free-agents] cut."}))
            env = {k: v for k, v in os.environ.items() if k != "ANTHROPIC_BASE_URL"}
            env["LA_REMOTE_RUNDIR"] = str(self.rundir)
            env["ANTHROPIC_BASE_URL"] = f"http://127.0.0.1:{PORT}"
            r = subprocess.run([sys.executable, str(HOOK)], input=json.dumps(
                {"session_id": "s-bad", "hook_event_name": "Stop", "stop_hook_active": False}),
                env=env, capture_output=True, text=True, timeout=20)
            self.assertEqual(r.returncode, 0, f"at={bad!r}: {r.stderr}")
            self.assertEqual(r.stdout, "", f"at={bad!r}: {r.stdout}")
        self.assertFalse((self.rundir / f"proxy-{PORT}.midstream.json").exists(),
                         "the note is consumed once")

    def test_no_note_is_silent(self):
        self.assertEqual(self._run(), "")

    def test_stale_note_is_silent(self):
        self._note(age_s=3600)
        self.assertEqual(self._run(), "")

    def test_non_proxy_session_is_silent(self):
        self._note()
        self.assertEqual(self._run(base_url=""), "")

    def test_third_cut_in_a_row_stops_auto_resuming(self):
        for _ in range(2):
            self._note()
            self.assertEqual(json.loads(self._run())["decision"], "block")
        self._note()
        out = json.loads(self._run())
        self.assertNotEqual(out.get("decision"), "block", "cap: no endless resume loop")
        self.assertIn("continue", out.get("systemMessage", "").lower(),
                      "after the cap the user is told to resume by hand")

    def test_cap_is_per_session(self):
        for _ in range(2):
            self._note()
            self._run(session="s1")
        self._note()
        self.assertEqual(json.loads(self._run(session="s2"))["decision"], "block")


if __name__ == "__main__":
    if sys.argv[1:] in (["-h"], ["--help"]):
        print(__doc__)
        sys.exit(0)
    unittest.main()
