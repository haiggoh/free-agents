"""bin/agy-dispatch.py: one dispatch through the agy CLI (Plan A Task 2).

Every test runs the real script with AGY_BIN pointed at tests/fixtures/agy-stub.sh
(D1: tests never run the real agy; the only live calls are the plan's Step 1 probe
and Step 5 smoke). The stub records argv, cwd and dir contents to AGY_STUB_LOG.
"""
import os
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
SCRIPT = ROOT / "bin" / "agy-dispatch.py"
STUB = ROOT / "tests" / "fixtures" / "agy-stub.sh"
MODEL = "gemini-4-hydrogen-high"


def blocks(log_text):
    """Split the stub log into per-run blocks (a block starts at a cwd= line)."""
    out, cur = [], None
    for line in log_text.splitlines():
        if line.startswith("cwd="):
            cur = {"cwd": line[4:], "args": [], "files": []}
            out.append(cur)
        elif cur is not None and line.startswith("arg:"):
            cur["args"].append(line[4:])
        elif cur is not None and line.startswith("file:"):
            cur["files"].append(line[5:])
    return out


def dispatch_block(log_text):
    hits = [b for b in blocks(log_text)
            if any(a.startswith("--print=") for a in b["args"])]
    return hits[-1] if hits else None


class Base(unittest.TestCase):
    def setUp(self):
        self._td = tempfile.TemporaryDirectory(prefix="agy-dispatch-test-")
        self.tmp = Path(self._td.name)
        self.outdir = self.tmp / "out"
        self.log = self.tmp / "stub.log"
        # PYTHONUTF8: a minimal env has no locale, and the round-trip prompt is non-ASCII.
        self.env = {"AGY_BIN": str(STUB), "AGY_STUB_LOG": str(self.log),
                    "PATH": "/usr/bin:/bin", "HOME": str(self.tmp), "PYTHONUTF8": "1",
                    "TMPDIR": tempfile.gettempdir()}
        self.prompt_file = self.tmp / "prompt.txt"

    def tearDown(self):
        self._td.cleanup()

    def run_dispatch(self, extra_env=None, timeout_arg=None, test_timeout=30):
        env = dict(self.env)
        env.update(extra_env or {})
        cmd = [sys.executable, str(SCRIPT), "--model", MODEL,
               "--prompt-file", str(self.prompt_file), "--outdir", str(self.outdir)]
        if timeout_arg is not None:
            cmd += ["--timeout", str(timeout_arg)]
        return subprocess.run(cmd, env=env, capture_output=True, text=True,
                              timeout=test_timeout)


class Tests(Base):
    def setUp(self):
        super().setUp()
        self.prompt_file.write_text("Review this snippet for bugs. Keep it short.")

    def test_runs_in_fresh_empty_dir_with_sandbox(self):
        r = self.run_dispatch()
        self.assertEqual(r.returncode, 0, r.stderr)
        b = dispatch_block(self.log.read_text())
        self.assertIsNotNone(b, "the stub never saw a --print= run")
        self.assertIn("--sandbox", b["args"])
        i = b["args"].index("--output-format")
        self.assertEqual(b["args"][i + 1], "json")
        self.assertIn(MODEL, b["args"])
        self.assertTrue(b["cwd"].startswith(os.path.realpath(tempfile.gettempdir())),
                        f"agy ran in {b['cwd']}, not a fresh temp dir")
        self.assertNotIn(str(ROOT), b["cwd"])
        self.assertEqual(b["files"], [], "the dispatch cwd was not empty")

    def test_answer_written_to_output_txt(self):
        r = self.run_dispatch()
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual((self.outdir / "output.txt").read_text(encoding="utf-8"),
                         "stub ok answer")

    def test_eligibility_error_exit_3_redacted(self):
        r = self.run_dispatch({"AGY_STUB_USAGE": "not_eligible"})
        self.assertEqual(r.returncode, 3, r.stderr)
        self.assertIn("not eligible", r.stderr)
        self.assertNotIn("accounts.google.com", r.stderr)
        self.assertNotIn("SECRET123", r.stderr)

    def test_timeout_exit_5(self):
        t0 = time.monotonic()
        r = self.run_dispatch({"AGY_STUB_SLEEP": "5"}, timeout_arg=1, test_timeout=15)
        elapsed = time.monotonic() - t0
        self.assertLess(elapsed, 3.0, f"dispatch took {elapsed:.1f}s to fail")
        self.assertEqual(r.returncode, 5, r.stderr)
        self.assertTrue(r.stderr.startswith("✖ AGY"), r.stderr)

    def test_prompt_with_quotes_and_newlines_round_trips(self):
        prompt = ('line1 "quoted" \'single\' \\ backslash, then\n'
                  "a\ttab and ünïcodé — ECHO-MARKER end")
        self.prompt_file.write_text(prompt, encoding="utf-8")
        r = self.run_dispatch()
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual((self.outdir / "output.txt").read_text(encoding="utf-8"),
                         prompt)

    def test_help_and_unknown_flag(self):
        before = self.log.stat().st_size if self.log.exists() else 0
        r = subprocess.run([sys.executable, str(SCRIPT), "--help"],
                           env=self.env, capture_output=True, text=True)
        self.assertEqual(r.returncode, 0, r.stderr)
        after = self.log.stat().st_size if self.log.exists() else 0
        self.assertEqual(before, after, "--help ran the agy binary")
        r2 = subprocess.run([sys.executable, str(SCRIPT), "--bogus"],
                            env=self.env, capture_output=True, text=True)
        self.assertEqual(r2.returncode, 2)


if __name__ == "__main__":
    unittest.main()
