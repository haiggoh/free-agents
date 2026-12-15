"""Task 1 (extensa plan): the self-hosted `extensa` provider is routable end to end.

Pins the routable minimum only: yaml source of truth, the GENERATED bash routes, the Python
IMPLEMENTED gate, and the key lookup. Picker/roster visibility is Task 2.
"""

from __future__ import annotations

import importlib.util
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
BIN = ROOT / "bin"
BASE = "http://127.0.0.1:8087/v1"


def _load(name: str, path: Path):
    spec = importlib.util.spec_from_file_location(name, path)
    assert spec and spec.loader
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def _bash(snippet: str, **env: str) -> subprocess.CompletedProcess:
    lib = BIN / "remote-provider-registry.sh"
    return subprocess.run(
        ["bash", "-c", f'source "{lib}"; {snippet}'],
        capture_output=True, text=True, env={**os.environ, **env})


class TestExtensaProvider(unittest.TestCase):
    def test_yaml_declares_a_local_self_hosted_provider(self) -> None:
        try:
            import yaml  # noqa: F401
        except ImportError:
            self.skipTest("pyyaml not installed")
        rrg = _load("rrg", BIN / "remote-registry-generate.py")
        prov = rrg.load(ROOT / "config" / "remote-registry.yaml")["providers"]["extensa"]
        self.assertEqual(prov["tier"], "local")
        self.assertEqual(prov["base_url"], BASE)
        self.assertEqual(prov["key_env"], "EXTENSA_API_KEY")
        self.assertTrue(prov["generic_openai_base"])
        self.assertEqual((prov["chat_path"], prov["models_path"]), ("/chat/completions", "/models"))
        self.assertEqual((prov["litellm_prefix"], prov["api_base_mode"]), ("openai", "static"))
        # anthropic_base must be https:// (generator rule) and we have no TLS endpoint: omit it.
        self.assertFalse(prov.get("anthropic_base"))

    def test_generated_bash_routes_extensa_over_the_chat_path(self) -> None:
        self.assertEqual(_bash("_openai_base extensa").stdout.strip(), BASE)
        self.assertEqual(_bash('_litellm_route extensa qwen4').stdout.strip(),
                         f"openai/qwen4|{BASE}")
        # no native Anthropic base -> anthropic-route.py is never consulted for it
        self.assertNotEqual(_bash("_anthropic_base extensa").returncode, 0)
        self.assertIn("extensa", _bash('echo "$_PROVIDER_IDS"').stdout.split())
        self.assertIn("EXTENSA_API_KEY", _bash('echo "$_CLEAR_PROVIDER_ENV_VARS"').stdout.split())

    def test_generated_files_are_not_stale(self) -> None:
        # the committed .sh/.json must equal generator output (never hand-edited)
        r = subprocess.run([sys.executable, str(BIN / "remote-registry-generate.py"), "--check"],
                           capture_output=True, text=True, cwd=ROOT)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)

    def test_python_registry_marks_extensa_implemented(self) -> None:
        sys.path.insert(0, str(BIN))
        try:
            mod = _load("rpr_extensa", BIN / "remote_provider_registry.py")
        finally:
            sys.path.remove(str(BIN))
        self.assertIn("extensa", mod.IMPLEMENTED)

    def test_key_lookup_reads_the_extensa_credential_file(self) -> None:
        keys = BIN / "remote-keys.sh"
        with tempfile.TemporaryDirectory() as d:
            env = {**os.environ, "LA_API_KEYS_DIR": d}
            miss = subprocess.run(["bash", str(keys), "--env", "extensa"],
                                  capture_output=True, text=True, env=env)
            self.assertEqual(miss.returncode, 1, "no key file -> the normal 'no credential' exit 1")
            self.assertNotIn("unknown provider", miss.stderr)  # known, merely unkeyed
            Path(d, "extensa").write_text("not-a-real-key\n")
            hit = subprocess.run(["bash", str(keys), "--env", "extensa"],
                                 capture_output=True, text=True, env=env)
            self.assertEqual(hit.returncode, 0, hit.stderr)
            self.assertEqual(hit.stdout.strip(), "EXTENSA_API_KEY=not-a-real-key")


if __name__ == "__main__":
    unittest.main()
