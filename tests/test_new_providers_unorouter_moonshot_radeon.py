"""tests/test_new_providers_unorouter_moonshot_radeon.py — three non-NVIDIA dispatch providers (2026-12-30).

User 2026-12-30: "we need viable alternatives if nvidia is down completely". No keys exist on this
machine, so every new lane ships smoke_tested false (user chose "ship marked untested"). Facts are
from each vendor's own docs, read 2026-12-30 (plan docs/superpowers/plans/2026-12-30-unorouter-moonshot-radeon-providers.md).
"""
import importlib.util
import json
import subprocess
import sys
import unittest
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO / "bin"))
import remote_provider_registry as reg  # noqa: E402

EXPECTED = {
    # id: (tier, base_url, anthropic_base, key_env)
    "unorouter": (reg.RENEWING_FREE, "https://api.unorouter.com/v1", "https://api.unorouter.com",
                  "UNOROUTER_API_KEY"),
    "moonshot": (reg.PAID, "https://api.moonshot.ai/v1", "https://api.moonshot.ai/anthropic",
                 "MOONSHOT_API_KEY"),
    "radeon": (reg.RENEWING_FREE, "https://developer.amd.com.cn/radeon/api/v1",
               "https://developer.amd.com.cn/radeon/api", "RADEON_API_KEY"),
}
LANES = {  # dispatch-preferences id: (provider, model, paid)
    "unorouter-gpt-oss-120b": ("unorouter", "gpt-oss-120b:free", False),
    "moonshot-kimi-k3-1-pro": ("moonshot", "kimi-k3.1-pro", True),
    "radeon-deepseek-v4-1-flash": ("radeon", "DeepSeek-V4.1-Flash", False),
    "radeon-glm-5-3-flash": ("radeon", "GLM-5.3-Flash", False),
}


def _setup_module():
    spec = importlib.util.spec_from_file_location("setup_api_keys", REPO / "install/setup-api-keys.py")
    assert spec is not None and spec.loader is not None
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


class NewProviders(unittest.TestCase):
    def test_registry_declares_each_provider_with_vendor_endpoints(self):
        for pid, (tier, base, anthropic, key_env) in EXPECTED.items():
            with self.subTest(pid):
                p = reg.PROVIDERS.get(pid)
                assert p is not None, f"provider {pid} missing from remote-registry.yaml"
                self.assertEqual((p.tier, p.base_url, p.key_env), (tier, base, key_env))
                raw = json.loads((REPO / "config/remote-registry.json").read_text())["providers"][pid]
                self.assertEqual(raw.get("anthropic_base"), anthropic)
                self.assertIn(pid, reg.IMPLEMENTED)

    def test_remote_keys_maps_each_provider_to_its_key_file(self):
        for pid, (_, _, _, key_env) in EXPECTED.items():
            with self.subTest(pid):
                out = subprocess.run([str(REPO / "bin/remote-keys.sh"), "--names", pid],
                                     capture_output=True, text=True)
                self.assertEqual(out.returncode, 0, out.stderr)
                self.assertEqual(out.stdout.split(), [key_env])

    def test_each_provider_has_a_choose_model_roster_row(self):
        aliases = {e["alias"]: e for e in json.loads((REPO / "config/remote-registry.json").read_text())["entries"]}
        for pid in EXPECTED:
            with self.subTest(pid):
                self.assertEqual(aliases.get(pid, {}).get("model_id"), "SELECT")

    def test_dispatch_lanes_are_last_and_untested(self):
        order = json.loads((REPO / "config/dispatch-preferences.json").read_text())["order"]
        ids = [lane["id"] for lane in order]
        for lid, (prov, model, paid) in LANES.items():
            with self.subTest(lid):
                lane = next((x for x in order if x["id"] == lid), None)
                assert lane is not None, f"dispatch lane {lid} missing"
                self.assertEqual((lane["provider"], lane["model"]), (prov, model))
                self.assertIs(lane["smoke_tested"], False, "no key here: a new lane must ship untested")
                self.assertIs(bool(lane.get("paid")), paid)
        # untested lanes never lead the ladder: each new one sits after every smoke-tested lane,
        # and the self-hosted extensa lane stays the very last entry (test_extensa_lane pins it)
        last_tested = max(i for i, lane in enumerate(order) if lane["smoke_tested"])
        self.assertTrue(all(ids.index(lid) > last_tested for lid in LANES))
        self.assertEqual(ids[-1], "extensa-qwen4-35b")

    def test_setup_api_keys_lists_each_provider_with_its_cost_marker(self):
        by_slug = {p.slug: p for p in _setup_module().PROVIDERS}
        for pid, (tier, *_rest) in EXPECTED.items():
            with self.subTest(pid):
                self.assertIn(pid, by_slug)
                self.assertEqual(by_slug[pid].paid, tier == reg.PAID)
        self.assertIn("top-up", by_slug["moonshot"].steps)
        self.assertIn("phone", by_slug["radeon"].steps)


if __name__ == "__main__":
    unittest.main()
