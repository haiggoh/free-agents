"""tests/test_registry_paid_tier.py — 0.69.0: the measured paid set lives in the registry tier.

Re-probed 2026-12-02 with known-free models (docs/measurements/2026-12-02-session-sized-probe.md):
cerebras/llm7/siliconflow/huggingface refuse with 402, vercel with 403 (card required). zai answers
200 on glm-4.5/4.7-flash and kilo's 401 is an expired key, so neither is paid.
"""
import os
import subprocess
import sys
import unittest
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO / "bin"))
import remote_provider_registry as reg  # noqa: E402

CLI = REPO / "bin" / "remote_provider_registry.py"
PAID = {"cerebras", "huggingface", "llm7", "siliconflow", "vercel"}


def run(*args, env=None):
    return subprocess.run([sys.executable, str(CLI), *args], capture_output=True, text=True,
                          env={**os.environ, **(env or {})})


class PaidTier(unittest.TestCase):
    def test_measured_paid_set_is_the_registry_paid_tier(self):
        self.assertEqual({p for p, v in reg.PROVIDERS.items() if v.tier == "paid"}, PAID)

    def test_free_verdicts_that_were_wrong_are_not_paid(self):
        self.assertNotEqual(reg.PROVIDERS["zai"].tier, "paid")
        self.assertNotEqual(reg.PROVIDERS["kilo"].tier, "paid")

    def test_cli_tier_query_prints_sorted_ids(self):
        r = run("--tier", "paid")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(r.stdout.split(), sorted(PAID))

    def test_cli_unknown_tier_fails_loudly(self):
        r = run("--tier", "bogus")
        self.assertEqual(r.returncode, 2)
        self.assertIn("bogus", r.stderr)

    def test_cli_bad_registry_override_fails(self):
        r = run("--tier", "paid", env={"LA_REMOTE_REGISTRY_JSON": "/nonexistent/registry.json"})
        self.assertNotEqual(r.returncode, 0)
        self.assertEqual(r.stdout.strip(), "")

    def test_help_names_the_flag(self):
        r = run("--help")
        self.assertEqual(r.returncode, 0)
        self.assertIn("--tier", r.stdout)


class ZaiFreeRoster(unittest.TestCase):
    def test_zai_free_flash_models_are_on_the_roster(self):
        roster = (REPO / "config" / "remote-agents.sh").read_text()
        for mid in ("glm-4.5-flash", "glm-4.7-flash"):
            self.assertTrue(f"|zai|{mid}|" in roster, f"roster has no zai row for {mid}")


if __name__ == "__main__":
    unittest.main()
