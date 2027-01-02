#!/usr/bin/env python3
"""Task 4: bin/meta-ai-dispatch.py exit codes.

D1/D2/D5: no real Chrome profile, no imitation, fake page only via FA_META_AI_FAKE.
State and settings live in tmp dirs — never the real ones (Do-not D6).
"""
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "bin"))
sys.path.insert(0, str(ROOT / "tests"))

import meta_ai_policy as policy  # noqa: E402
from fixtures.meta_ai_fake import FakePage  # noqa: E402

SCRIPT = ROOT / "bin" / "meta-ai-dispatch.py"


def _write_fake_module(tmp, page: FakePage) -> str:
    """Write a FA_META_AI_FAKE module exposing a configured FakePage as `page`."""
    src = ("import sys\n"
           "sys.path.insert(0, %r)\n"
           "from fixtures.meta_ai_fake import FakePage\n"
           "page = FakePage(**%s)\n" % (str(ROOT / "tests"), repr({
               "login_visible": page.login_visible,
               "input_visible": page.input_visible,
               "input_enabled": page.input_enabled,
               "input_focused": page.input_focused,
               "account_cookies": dict(page.account_cookies),
               "attach_ok": page.attach_ok,
               "challenge": page.challenge,
               "answer_text": page.answer_text,
               "thinking_text": page.thinking_text,})))
    path = tmp / "dispatch_fake.py"
    path.write_text(src)
    return str(path)


def _base_env(td):
    env = dict(os.environ)
    env["FA_STATE_DIR"] = str(td)
    env["FA_META_AI_HEADED"] = "0"
    return env


def _run(td, prompt, extra_env=None):
    env = _base_env(td)
    if extra_env:
        env.update(extra_env)
    cfg = td / "cfg"; cfg.mkdir(exist_ok=True)
    env["FREE_AGENTS_CONFIG_DIR"] = str(cfg)
    pf = td / "prompt.txt"; pf.write_text(prompt, encoding="utf-8")
    outdir = td / "out"
    return subprocess.run([sys.executable, str(SCRIPT), "--prompt-file", str(pf),
                           "--outdir", str(outdir)], env=env,
                          capture_output=True, text=True, timeout=25), outdir


class DispatchTests(unittest.TestCase):
    def setUp(self):
        self.td = Path(tempfile.mkdtemp(prefix="fa-meta-dispatch-"))
        self.addCleanup(shutil.rmtree, self.td)

    def _opt_in(self):
        cfg = self.td / "cfg"; cfg.mkdir(exist_ok=True)
        policy.set_enabled({"FREE_AGENTS_CONFIG_DIR": str(cfg)}, True)

    def _venv(self):
        venv = self.td / "venv"; (venv / "bin").mkdir(parents=True)
        py = venv / "bin" / "python"
        py.write_text("#!/bin/sh\necho fake\n", encoding="utf-8")
        py.chmod(0o755)
        return str(venv)

    def test_exit_3_when_opted_out(self):
        r, _ = _run(self.td, "hi")
        self.assertEqual(r.returncode, 3, r.stderr)
        self.assertTrue(r.stderr.startswith("✖ META-AI"), r.stderr)
        self.assertIn("off (csl", r.stderr)

    def test_exit_3_when_venv_missing(self):
        self._opt_in()
        env = {"FA_META_AI_VENV": str(self.td / "no-such-venv")}
        r, _ = _run(self.td, "hi", env)
        self.assertEqual(r.returncode, 3, r.stderr)
        self.assertIn("venv missing", r.stderr)

    def test_exit_0_successful_dispatch(self):
        self._opt_in()
        venv = self._venv()
        page = FakePage(login_visible=True, answer_text="the answer is 42")
        fake = _write_fake_module(self.td, page)
        r, outdir = _run(self.td, "hi\nthere", {"FA_META_AI_VENV": venv,
                                                "FA_META_AI_FAKE": fake})
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual((outdir / "output.txt").read_text(encoding="utf-8"),
                         "the answer is 42")
        # page.calls lives in the subprocess; the receipt is output.txt (asserted above)

    def test_exit_3_guard_refused(self):
        self._opt_in()
        venv = self._venv()
        page = FakePage(login_visible=True)
        page.account_cookies["xs"] = "v"
        fake = _write_fake_module(self.td, page)
        r, _ = _run(self.td, "hi", {"FA_META_AI_VENV": venv, "FA_META_AI_FAKE": fake})
        self.assertEqual(r.returncode, 3, r.stderr)
        self.assertIn("xs", r.stderr)
        self.assertNotIn("v", r.stderr)   # never the cookie value

    def test_exit_5_unexpected_blocks_for_today(self):
        self._opt_in()
        venv = self._venv()
        page = FakePage(login_visible=True, challenge=True)
        fake = _write_fake_module(self.td, page)
        r, outdir = _run(self.td, "hi", {"FA_META_AI_VENV": venv, "FA_META_AI_FAKE": fake})
        self.assertEqual(r.returncode, 5, r.stderr)
        # blocked for the day: a second dispatch now hits the rate gate (exit 4)
        r2, _ = _run(self.td, "hi", {"FA_META_AI_VENV": venv, "FA_META_AI_FAKE": fake})
        self.assertEqual(r2.returncode, 4, r2.stderr)
        self.assertIn("blocked for today", r2.stderr)

    def test_help_runs_nothing(self):
        before = os.path.getsize(SCRIPT)
        r = subprocess.run([sys.executable, str(SCRIPT), "--help"],
                           capture_output=True, text=True)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("meta-ai-dispatch.py", r.stdout)
        self.assertEqual(os.path.getsize(SCRIPT), before)  # --help ran nothing


if __name__ == "__main__":
    unittest.main()
