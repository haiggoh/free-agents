#!/usr/bin/env python3
"""Delivery proof for the E3 fix (train-2 followups Task 2, 2026-11-29): the local dispatch
fallback registry must come from the config la_load_config RESOLVES — the route an INSTALLED
plugin actually has — never from text-parsing REPO_ROOT/config/config.local.sh.

An installed plugin ships only config/config.example.sh; the live config.local.sh lives in the
state dir config-lib resolves (LA_USER_STATE_DIR, default ~/.local/share/free-agents). The
0.56.14 text-parse read the repo tree's own config.local.sh, which an installed plugin does not
have, so the feature was inert there (bab2113 reverted the default-on for exactly that).

These tests run the REAL CLI as a subprocess from a temp copy laid out like the installed
plugin (bin/ + the shipped config files only), with a sandbox state dir registering an
on-disk local alias. The candidate order is observed through --background's plan.json, which
run_background writes BEFORE any dispatch: FA_DISPATCH_WALL_S=1e-7 trips execute_plan's
wall-cap check (its first statement per attempt), so the run exits decision_needed with
nothing sent anywhere — no network, no model provider contacted.
"""
import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
TOOL = "bin/free-agent-tool.py"

PREFS = {"order": [{"id": "gem-remote", "kind": "remote", "provider": "gemini",
                    "model": "gemini-3.8-flash", "display": "Gemini remote",
                    "family": "google", "smoke_tested": True}]}
SANDBOX_CONFIG = """\
LA_MODELS_DIR='{models_dir}'
la_register sbx-fallback-model sbx-weights rapid hermes "" false "" high "operator,validator"
"""

_WEIGHT = b"x" * 2_000_000   # la_on_disk: a real weight file is any file > 1 MB


def _installed_copy(tmp: Path) -> Path:
    """A temp copy laid out like the INSTALLED plugin: bin/ plus the SHIPPED config files —
    deliberately NO config.local.sh in the copy's own tree."""
    dst = tmp / "plugin"
    (dst / "config").mkdir(parents=True)
    shutil.copytree(REPO / "bin", dst / "bin", dirs_exist_ok=True,
                    ignore=shutil.ignore_patterns("__pycache__"))
    for name in ("config-lib.sh", "config.example.sh", "dispatch-preferences.json"):
        shutil.copy2(REPO / "config" / name, dst / "config" / name)
    return dst


def _sandbox_env(tmp: Path) -> dict:
    """Sandbox state dir with a live config.local.sh registering ONE on-disk alias, plus a
    models dir that ALSO holds the example roster's weights — so the negative test proves
    REGISTRATION in the live config is the gate, not disk presence."""
    state = tmp / "state"
    (state / "config").mkdir(parents=True)
    models = tmp / "models"
    (models / "sbx-weights").mkdir(parents=True)
    (models / "sbx-weights" / "weights.safetensors").write_bytes(_WEIGHT)
    (models / "KAT-Coder-V2.5-Dev-OptiQ-4bit").mkdir(parents=True)
    (models / "KAT-Coder-V2.5-Dev-OptiQ-4bit" / "weights.safetensors").write_bytes(_WEIGHT)
    (state / "config" / "config.local.sh").write_text(SANDBOX_CONFIG.format(models_dir=models))
    keys = tmp / "keys"
    keys.mkdir()
    (keys / "gemini").write_text("sandbox-not-a-real-key")
    prefs = tmp / "prefs.json"
    prefs.write_text(json.dumps(PREFS))
    return {"LA_USER_STATE_DIR": str(state),
            "LA_API_KEYS_DIR": str(keys),
            "FA_DISPATCH_PREFS": str(prefs),
            "FA_DISPATCH_WALL_S": "0.0000001"}


def _plan_ids(tmp: Path) -> list:
    """Run the CLI from the installed-layout copy; return the ordered plan ids."""
    plugin = _installed_copy(tmp)
    run_dir = tmp / "run"
    env = dict(os.environ)
    env.update(_sandbox_env(tmp))
    proc = subprocess.run(
        [sys.executable, str(plugin / TOOL), "--background", str(run_dir)],
        input=json.dumps({"prompt": "delivery probe"}),
        capture_output=True, text=True, timeout=120, env=env, cwd=str(tmp))
    # decision_needed (exit 6) is the proof nothing was dispatched
    assert proc.returncode == 6, (f"expected exit 6 (decision_needed, nothing dispatched), "
                                  f"got {proc.returncode}\nstdout: {proc.stdout[-2000:]}\n"
                                  f"stderr: {proc.stderr[-2000:]}")
    plan = json.loads((run_dir / "plan.json").read_text())["plan"]
    return [e["id"] for e in plan]


class InstalledLayoutFallback(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.base = Path(self.tmp.name)

    def test_state_dir_registered_alias_ends_the_candidate_list(self):
        """The RED/GREEN discriminant: a registry the text-parser cannot see (state dir, not
        the copy's own tree) still yields the local fallback entry, after the curated order."""
        ids = _plan_ids(self.base)
        self.assertEqual(ids[0], "gem-remote", f"curated order first, got {ids}")
        self.assertEqual(ids[-1], "local-sbx-fallback-model",
                         f"the state-dir-registered on-disk alias must end the candidate list "
                         f"(after the curated order), got {ids}")
        self.assertIn("local-sbx-fallback-model", ids)

    def test_example_only_alias_never_appears(self):
        """The opposite case (must still be blocked): the copy's config.example.sh registers
        kat-coder-optiq and the sandbox HAS its weights on disk — but it is not in the live
        config, so it is never offered. Guards against re-reading the example roster."""
        ids = _plan_ids(self.base)
        self.assertNotIn("local-kat-coder-optiq", ids,
                         f"an example-only alias (weights on disk!) must not be offered: {ids}")
        self.assertFalse([i for i in ids if "kat" in i], f"example roster leaked: {ids}")


if __name__ == "__main__":
    unittest.main()
