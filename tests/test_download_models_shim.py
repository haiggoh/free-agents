#!/usr/bin/env python3
"""install/download-models.sh runs `hf` with the repo's network shim ON by default.

Since 2026-12-22 install/hf-ipv4/sitecustomize.py patches nothing unless FA_HF_IPV4=1 /
FA_TLS_INJECT=1 are set, so a bare PYTHONPATH (the old README recipe) became inert. The
downloader now sets both, like install/manage-backend.py does, unless the user set them.
A fake `hf` on PATH records the environment it actually receives (delivery, not source text).
"""
import os
import stat
import subprocess
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / "install" / "download-models.sh"
SHIM = str(ROOT / "install" / "hf-ipv4")
ROW = "shimtest|shim test|example/shim-test|0123456789abcdef0123456789abcdef01234567|shim-test|0.1|test|evaluation||omlx\n"


class HfGetsNetworkShim(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.addCleanup(subprocess.run, ["rm", "-rf", str(self.tmp)])
        bindir = self.tmp / "bin"
        bindir.mkdir()
        self.record = self.tmp / "hf-env.txt"
        fake = bindir / "hf"
        fake.write_text("#!/bin/sh\n"
                        f"printf 'PYTHONPATH=%s\\nFA_HF_IPV4=%s\\nFA_TLS_INJECT=%s\\n' "
                        f"\"$PYTHONPATH\" \"${{FA_HF_IPV4-unset}}\" \"${{FA_TLS_INJECT-unset}}\" > '{self.record}'\n"
                        "exit 0\n")
        fake.chmod(fake.stat().st_mode | stat.S_IXUSR)
        self.catalog = self.tmp / "catalog.psv"
        self.catalog.write_text(ROW)
        self.env = {"PATH": f"{bindir}:{os.environ['PATH']}", "HOME": str(self.tmp), "LC_ALL": "C",
                    "TMPDIR": str(self.tmp), "LA_DOWNLOAD_BACKGROUND": "0"}

    def run_dry(self, **extra):
        env = dict(self.env, **extra)
        return subprocess.run(["bash", str(SCRIPT), "--catalog", str(self.catalog), "--select", "shimtest",
                               "--dry-run", "--headroom-gb", "0", "--target", str(self.tmp / "models")],
                              env=env, capture_output=True, text=True, timeout=120)

    def seen(self) -> dict:
        self.assertTrue(self.record.exists(), "the fake hf was never run")
        return dict(line.split("=", 1) for line in self.record.read_text().splitlines())

    def test_shim_is_on_by_default(self):
        r = self.run_dry()
        self.assertEqual(r.returncode, 0, r.stderr)
        env = self.seen()
        self.assertEqual(env["PYTHONPATH"].split(":")[0], SHIM)
        self.assertEqual(env["FA_HF_IPV4"], "1")
        self.assertEqual(env["FA_TLS_INJECT"], "1")

    def test_existing_pythonpath_is_kept_after_the_shim(self):
        self.run_dry(PYTHONPATH="/somewhere/else")
        self.assertEqual(self.seen()["PYTHONPATH"], f"{SHIM}:/somewhere/else")

    def test_explicit_opt_out_is_respected(self):
        self.run_dry(FA_HF_IPV4="0", FA_TLS_INJECT="0")
        env = self.seen()
        self.assertEqual(env["FA_HF_IPV4"], "0")
        self.assertEqual(env["FA_TLS_INJECT"], "0")

    def test_invalid_switch_value_aborts_naming_it(self):
        r = self.run_dry(FA_HF_IPV4="yes")
        self.assertEqual(r.returncode, 2)
        self.assertIn("FA_HF_IPV4", r.stderr)
        self.assertFalse(self.record.exists(), "hf must not run on an invalid override")

    # --check-auth runs `hf auth whoami`, which can hit the same IPv6 stall as a download, so it
    # gets the same shim (2027-01-01: it ran before HF_ENV existed, with no shim at all).
    def run_auth(self, **extra):
        return subprocess.run(["bash", str(SCRIPT), "--check-auth"], env=dict(self.env, **extra),
                              capture_output=True, text=True, timeout=120)

    def test_auth_check_gets_the_shim(self):
        r = self.run_auth()
        self.assertEqual(r.returncode, 0, r.stderr)
        env = self.seen()
        self.assertEqual(env["PYTHONPATH"].split(":")[0], SHIM)
        self.assertEqual(env["FA_HF_IPV4"], "1")
        self.assertEqual(env["FA_TLS_INJECT"], "1")

    def test_auth_check_respects_opt_out(self):
        self.run_auth(FA_HF_IPV4="0")
        self.assertEqual(self.seen()["FA_HF_IPV4"], "0")

    def test_auth_check_aborts_on_invalid_switch_before_hf_runs(self):
        r = self.run_auth(FA_TLS_INJECT="on")
        self.assertEqual(r.returncode, 2)
        self.assertIn("FA_TLS_INJECT", r.stderr)
        self.assertFalse(self.record.exists(), "hf must not run on an invalid override")


if __name__ == "__main__":
    unittest.main()
