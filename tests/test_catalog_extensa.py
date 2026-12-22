#!/usr/bin/env python3
"""tests/test_catalog_extensa.py — plan Task 6: the extensa catalog registrations.

Loads the SHIPPED example catalog (config/config.example.sh) through config-lib, the same path a
fresh install takes, and asserts on the resulting registry — not on the file's text. Also runs the
real `csl --inventory` (the picker's model list) against that catalog: a CUDA-only pin must never
appear there, neither as launchable nor as a `#missing` row (which the picker would offer to delete
on every Mac). No weights are downloaded.

Run: ~/.local/pipx/venvs/pytest/bin/pytest tests/test_catalog_extensa.py
"""

import os
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
BASH = shutil.which("bash") or "/bin/bash"   # la_register needs bash 4+ (associative arrays)
MODEL = "extensa-qwen4-35b"
DRAFTER = "extensa-qwen4-35b-dflash2"


def registry(alias: str) -> dict:
    script = (
        '. "$1/config/config-lib.sh"; . "$1/config/config.example.sh"; a="$2"; '
        'printf "%s\\t%s\\t%s\\t%s\\t%s\\n" "${LA_SUBDIR[$a]-<unset>}" "${LA_SERVE_DECLARED[$a]-}" '
        '"${LA_REPO[$a]-}" "${LA_SIZE[$a]-}" "${LA_STATUS[$a]-}"'
    )
    out = subprocess.run([BASH, "-c", script, "_", str(ROOT), alias],
                         capture_output=True, text=True, timeout=60).stdout.rstrip("\n")
    subdir, serve, repo, size, status = (out.split("\t") + [""] * 5)[:5]
    return {"subdir": subdir, "serve": serve, "repo": repo, "size": size, "status": status}


class ExtensaCatalogTest(unittest.TestCase):
    def test_model_registered_pinned_to_extensa(self):
        r = registry(MODEL)
        self.assertNotEqual(r["subdir"], "<unset>", f"{MODEL} is not registered in config.example.sh")
        self.assertEqual(r["serve"], "extensa")
        self.assertEqual(r["repo"], "RadixArk/Qwen4-35B-A3B-NVFP4")
        self.assertEqual(r["size"], "44")

    def test_drafter_is_a_download_only_sibling(self):
        m, d = registry(MODEL), registry(DRAFTER)
        self.assertNotEqual(d["subdir"], "<unset>", f"{DRAFTER} is not registered")
        self.assertEqual(d["repo"], "RadixArk/Qwen4-35B-A3B-Dflash2")
        self.assertEqual(d["size"], "0.8")  # measured: 790.3M (hf download --dry-run)
        # The launcher (Task 5) finds the drafter as the model dir's sibling "<subdir>-dflash2".
        self.assertEqual(d["subdir"], m["subdir"] + "-dflash2")
        self.assertEqual(d["status"], "download-only")

    def test_picker_inventory_never_lists_the_cuda_pins(self):
        with tempfile.TemporaryDirectory() as empty_live, tempfile.TemporaryDirectory() as models:
            env = dict(os.environ, LA_LIVE_CONFIG_DIR=empty_live, LA_MODELS_DIR=models)
            r = subprocess.run([BASH, str(ROOT / "bin" / "csl"), "--inventory"],
                               capture_output=True, text=True, timeout=180, env=env)
        self.assertEqual(r.returncode, 0, r.stderr[-400:])
        rows = [line.split("\t") for line in r.stdout.splitlines()]
        named = {cols[1] if cols[0] == "#missing" and len(cols) > 1 else cols[0] for cols in rows if cols}
        # Planted positive: the example catalog's MLX models DO surface (launchable or #missing,
        # depending on the machine's weights), so an empty inventory cannot pass by accident.
        self.assertIn("granite-4.2-30b", named, "a known MLX alias is missing — inventory shape changed")
        self.assertNotIn(MODEL, named)
        self.assertNotIn(DRAFTER, named)


if __name__ == "__main__":
    unittest.main()
