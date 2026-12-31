#!/usr/bin/env python3
"""bin/fa_paid_grant.py CLI through a real subprocess (plan 2026-12-12 Task 3): parses before acting,
writes a grant only after provenance, buffers estimated caps, supports the plan route. All state in
temp dirs; HOME points at an empty temp dir so the real ~/.claude is unreachable."""
import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parent.parent
CLI = ROOT / "bin" / "fa_paid_grant.py"
Q = "go ahead and use sonnet agents for the review"


class Cli(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        t = Path(self.tmp.name)
        self.home = t / "home"
        self.home.mkdir()
        self.marks = t / "marks"
        self.proj = t / "projects" / "-p"
        self.proj.mkdir(parents=True)

    def transcript(self, sid, *texts):
        (self.proj / f"{sid}.jsonl").write_text("".join(
            json.dumps({"type": "user", "message": {"role": "user", "content": x}}) + "\n" for x in texts))

    def run_cli(self, *args, sid: "str | None" = "cur", **extra):
        env = {"PATH": os.environ.get("PATH", ""), "HOME": str(self.home),
               "FA_FALLBACK_MARK_DIR": str(self.marks),
               "FA_TRANSCRIPTS_DIR": str(self.proj.parent), "PYTHONDONTWRITEBYTECODE": "1"}
        if sid is not None:
            env["CLAUDE_CODE_SESSION_ID"] = sid
        env.update(extra)
        return subprocess.run([sys.executable, str(CLI), *args], env=env, capture_output=True,
                              text=True, timeout=30)

    def grant(self, sid="cur") -> Any:
        p = self.marks / f"{sid}.grant.json"
        return json.loads(p.read_text()) if p.exists() else None

    def test_help_exits_0_no_side_effect(self):
        r = self.run_cli("--help")
        self.assertEqual(r.returncode, 0)
        for word in ("--quote", "--plan", "--calls", "--calls-exact", "--model", "--idle-hours",
                     "--show", "--revoke", "CLAUDE_CODE_SESSION_ID", "FA_TRANSCRIPTS_DIR"):
            self.assertIn(word, r.stdout)
        self.assertFalse(self.marks.exists())

    def test_unknown_flag_exit_2_no_grant(self):
        self.transcript("cur", Q)
        r = self.run_cli("--quote", Q, "--bogus")
        self.assertEqual(r.returncode, 2)
        self.assertIsNone(self.grant())

    def test_chat_grant_written_with_buffer(self):
        self.transcript("cur", Q)
        r = self.run_cli("--quote", Q, "--model", "sonnet", "--calls", "3")
        self.assertEqual(r.returncode, 0, r.stderr)
        g = self.grant()
        self.assertEqual(g["models"], {"sonnet": 7})
        self.assertEqual(g["estimate"], {"sonnet": 3})
        self.assertEqual(g["source"], "chat")
        self.assertIn("estimate 3 → cap 7", r.stdout)

    def test_uncapped_default(self):
        self.transcript("cur", Q)
        r = self.run_cli("--quote", Q)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIsNone(self.grant()["models"])
        self.assertEqual(self.grant()["idle_s"], 4 * 3600)

    def test_calls_exact_unbuffered_and_per_model(self):
        self.transcript("cur", Q)
        r = self.run_cli("--quote", Q, "--model", "sonnet", "--calls-exact", "2",
                         "--model", "opus", "--calls-exact", "1", "--idle-hours", "1.5")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(self.grant()["models"], {"sonnet": 2, "opus": 1})
        self.assertEqual(self.grant()["idle_s"], 5400)

    def test_bad_values_exit_2(self):
        self.transcript("cur", Q)
        for args in (["--model", "gpt"], ["--calls", "3"], ["--model", "sonnet", "--calls", "0"],
                     ["--model", "sonnet", "--calls", "2", "--calls-exact", "2"],
                     ["--idle-hours", "0"], ["--idle-hours", "0.0001"],
                     ["--model", "opus", "--calls", "1", "--calls", "2"]):
            r = self.run_cli("--quote", Q, *args)
            self.assertEqual(r.returncode, 2, args)
        self.assertIsNone(self.grant())

    def test_refused_quote_exit_1_no_grant(self):
        self.transcript("cur", "just review it")
        r = self.run_cli("--quote", Q)
        self.assertEqual(r.returncode, 1)
        self.assertIn("not found", r.stderr)
        self.assertIsNone(self.grant())

    def test_missing_session_env_exit_2(self):
        r = self.run_cli("--quote", Q, sid=None)
        self.assertEqual(r.returncode, 2)

    def test_transcripts_dir_set_but_missing_exit_2(self):
        r = self.run_cli("--quote", Q, FA_TRANSCRIPTS_DIR=str(Path(self.tmp.name) / "gone"))
        self.assertEqual(r.returncode, 2)
        self.assertIn("FA_TRANSCRIPTS_DIR", r.stderr)

    def plan(self, row):
        p = Path(self.tmp.name) / "plan.md"
        p.write_text(f"# Plan\n\n| Op | Status | Gate |\n|---|---|---|\n{row}\n")
        return p

    def test_plan_route_executing_session_gets_grant(self):
        self.transcript("writer", Q)
        p = self.plan(f'| Paid | paid-subagents: allowed model: sonnet calls: 2 — source-session: writer — "{Q}" |')
        r = self.run_cli("--plan", str(p), sid="runner")
        self.assertEqual(r.returncode, 0, r.stderr)
        g = self.grant("runner")
        self.assertEqual(g["models"], {"sonnet": 6})
        self.assertTrue(g["source"].startswith("plan:"))
        self.assertIsNone(self.grant("writer"))

    def test_plan_route_forged_quote_refused(self):
        self.transcript("writer", "write the plan please")
        p = self.plan(f'| Paid | paid-subagents: allowed — source-session: writer — "{Q}" |')
        r = self.run_cli("--plan", str(p), sid="runner")
        self.assertEqual(r.returncode, 1)
        self.assertIsNone(self.grant("runner"))

    def test_plan_without_row_exit_2(self):
        r = self.run_cli("--plan", str(self.plan("| nothing | here | |")))
        self.assertEqual(r.returncode, 2)

    def test_show_and_revoke(self):
        self.transcript("cur", Q)
        self.run_cli("--quote", Q)
        r = self.run_cli("--show")
        self.assertEqual(r.returncode, 0)
        self.assertIn("chat", r.stdout)
        self.assertEqual(self.run_cli("--revoke").returncode, 0)
        self.assertIsNone(self.grant())
        self.assertEqual(self.run_cli("--show").returncode, 1)

    def test_rearm_after_cap_resets_with_same_quote(self):
        self.transcript("cur", Q)
        self.run_cli("--quote", Q, "--model", "sonnet", "--calls-exact", "1")
        g = self.grant()
        g["models"]["sonnet"] = 0
        (self.marks / "cur.grant.json").write_text(json.dumps(g))
        r = self.run_cli("--quote", Q, "--model", "sonnet", "--calls-exact", "1")
        self.assertEqual(r.returncode, 0)
        self.assertEqual(self.grant()["models"], {"sonnet": 1})
        self.assertIn("rearm", (self.marks / "grants.log").read_text())

    def test_quote_must_be_in_own_session_transcript(self):
        # QC gap 8: the chat route proves the quote in CLAUDE_CODE_SESSION_ID's OWN transcript only
        self.transcript("other", Q)          # the quote exists in another session's jsonl only
        r = self.run_cli("--quote", Q, sid="cur")
        self.assertEqual(r.returncode, 1)
        self.assertIsNone(self.grant())

    def test_per_model_buffered_caps_pair_in_order(self):
        # QC gap 9: --calls values pair with --model values in order, each buffered on its own
        self.transcript("cur", Q)
        r = self.run_cli("--quote", Q, "--model", "sonnet", "--calls", "3",
                         "--model", "opus", "--calls", "1")
        self.assertEqual(r.returncode, 0, r.stderr)
        g = self.grant()
        self.assertEqual(g["models"], {"sonnet": 7, "opus": 5})
        self.assertEqual(g["estimate"], {"sonnet": 3, "opus": 1})

    def test_no_hard_cap_maximum(self):
        # QC gap 10: no ceiling — an estimate of 1000 stores 2000
        self.transcript("cur", Q)
        r = self.run_cli("--quote", Q, "--model", "sonnet", "--calls", "1000")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(self.grant()["models"], {"sonnet": 2000})

    def test_plan_row_unknown_model_exit_2(self):
        # QC gap 11: a plan row naming an unknown model aborts; no grant is written
        self.transcript("writer", Q)
        p = self.plan(f'| Paid | paid-subagents: allowed model: gpt-5 — source-session: writer — "{Q}" |')
        r = self.run_cli("--plan", str(p), sid="runner")
        self.assertEqual(r.returncode, 2)
        self.assertIsNone(self.grant("runner"))

    def test_plan_row_calls_without_model_exit_2(self):
        # QC gap 11: calls: with no model: aborts; it must not silently write an UNCAPPED grant
        self.transcript("writer", Q)
        p = self.plan(f'| Paid | paid-subagents: allowed calls: 3 — source-session: writer — "{Q}" |')
        r = self.run_cli("--plan", str(p), sid="runner")
        self.assertEqual(r.returncode, 2)
        self.assertIsNone(self.grant("runner"))

    def test_session_env_required_for_show_and_revoke(self):
        # QC gap 12: CLAUDE_CODE_SESSION_ID is required for EVERY action, --show/--revoke included
        for flag in ("--show", "--revoke"):
            self.assertEqual(self.run_cli(flag, sid=None).returncode, 2, flag)

    def test_quote_and_plan_are_mutually_exclusive(self):
        # QC gap 14: --quote and --plan are two distinct arming routes; both at once is a usage error
        self.transcript("cur", Q)
        p = self.plan(f'| Paid | paid-subagents: allowed — source-session: cur — "{Q}" |')
        r = self.run_cli("--quote", Q, "--plan", str(p))
        self.assertEqual(r.returncode, 2)
        self.assertIsNone(self.grant())

    def test_grant_file_stores_quote_verbatim(self):
        self.transcript("cur", Q)
        self.run_cli("--quote", Q)
        self.assertEqual(self.grant()["quote"], Q)

    def test_show_describes_the_grant(self):
        self.transcript("cur", Q)
        self.run_cli("--quote", Q, "--model", "sonnet", "--calls", "3")
        r = self.run_cli("--show")
        self.assertEqual(r.returncode, 0)
        self.assertIn("sonnet", r.stdout)
        self.assertIn("cap 7", r.stdout)

    def test_rearm_cannot_raise_or_remove_cap(self):
        # a re-arm continues the checkpoint; the stored bounds stand (the cap values are
        # model-passed, so they must not be raisable by re-arming)
        self.transcript("cur", Q)
        self.run_cli("--quote", Q, "--model", "sonnet", "--calls-exact", "2")
        r = self.run_cli("--quote", Q, "--model", "sonnet", "--calls-exact", "5000")
        self.assertEqual(r.returncode, 2)
        self.assertEqual(self.grant()["models"], {"sonnet": 2})
        r = self.run_cli("--quote", Q)          # capped -> uncapped removes the bound
        self.assertEqual(r.returncode, 2)
        self.assertEqual(self.grant()["models"], {"sonnet": 2})
        r = self.run_cli("--quote", Q, "--model", "sonnet", "--calls-exact", "2")
        self.assertEqual(r.returncode, 0, r.stderr)   # same bounds: allowed, logged as rearm


if __name__ == "__main__":
    unittest.main()
