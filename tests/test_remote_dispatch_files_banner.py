#!/usr/bin/env python3
"""Remote dispatch attaches files like any lane and names its lane in ONE plain line (user, 2026-12-06).

A configured provider key is the user's trust decision: no `--allow-remote-files` gate (the flag
stays accepted as a no-op), and the pre-send banner is a single `→ remote <provider>/<model>` line
with no warning sign and no key fragment. Drives rad.main() — the default entry point.

Usage: python3 tests/test_remote_dispatch_files_banner.py [-v]
Environment: none required; the provider call is replaced, nothing is sent.
"""
import contextlib
import importlib.util
import io
from pathlib import Path
import sys
import tempfile
import unittest
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "bin"))
_spec = importlib.util.spec_from_file_location("rad_files", ROOT / "bin/remote-agent-dispatch.py")
rad = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(rad)


class FilesAndBannerTests(unittest.TestCase):
    def dispatch(self, *extra):
        """Run main() with a fake transport; return (exit code, sent body, stderr)."""
        seen = {}

        def fake_stream(provider, body, *a, **k):
            seen["body"] = body
            return rad.remote_http.Result(ok=True, provider=provider.id, tier=provider.tier,
                                          model_requested=body["model"], model_effective=body["model"])

        err = io.StringIO()
        with tempfile.TemporaryDirectory() as td, \
                mock.patch.dict("os.environ", {"NVIDIA_API_KEY": "nvapi-synthetic-0000"}), \
                mock.patch.object(rad.remote_http, "stream_chat", side_effect=fake_stream), \
                contextlib.redirect_stderr(err):
            attach = Path(td) / "notes.txt"
            attach.write_text("ATTACHED-MARKER-42\n", encoding="utf-8")
            argv = ["--provider", "nvidia", "--model", "z-ai/glm-5.3", "--prompt", "hi",
                    "--outdir", td, "--files", str(attach), *extra]
            with mock.patch.object(sys, "argv", ["remote-agent-dispatch.py", *argv]):
                try:
                    rc = rad.main()
                except SystemExit as e:          # the old gate refused with SystemExit
                    rc = e.code
        return rc, seen.get("body"), err.getvalue()

    def test_files_attach_without_flag(self):
        rc, body, _ = self.dispatch()
        self.assertIsNotNone(body, "nothing was sent — the files gate is still refusing")
        self.assertIn("ATTACHED-MARKER-42", body["messages"][-1]["content"])

    def test_old_flag_still_accepted(self):
        rc, body, _ = self.dispatch("--allow-remote-files")
        self.assertIsNotNone(body)
        self.assertIn("ATTACHED-MARKER-42", body["messages"][-1]["content"])

    def test_banner_is_one_plain_line(self):
        _, _, err = self.dispatch()
        lines = [ln for ln in err.splitlines() if ln.strip()]
        banner = [ln for ln in lines if ln.startswith("→ remote ")]
        self.assertEqual(len(banner), 1, err)
        self.assertEqual(banner[0], "→ remote nvidia/z-ai/glm-5.3  (1 file(s) attached)")
        self.assertNotIn("⚠", err)
        self.assertNotIn("key=", err)
        self.assertNotIn("synthetic", err)   # no key fragment of any length

    def test_dry_run_line(self):
        _, _, err = self.dispatch("--dry-run")
        self.assertIn("→ remote nvidia/z-ai/glm-5.3  (1 file(s) attached) — dry run, nothing sent", err)


if __name__ == "__main__":
    unittest.main()
