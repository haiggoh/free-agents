#!/usr/bin/env python3
"""Mistral is `tier: paid` since 0.70.0 but must stay FULLY WIRED (user 2026-12-04): its models
are used until the day its Free-plan API answers 402 (2027-01-01). Hiding is a display choice;
nothing in the roster, dispatch ladder or registry may be removed.
"""
import json
import sys
import unittest
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO / "bin"))
import remote_provider_registry as reg  # noqa: E402


class MistralKeptWired(unittest.TestCase):
    def test_registry_keeps_the_provider_and_its_models(self):
        p = reg.PROVIDERS["mistral"]
        self.assertEqual(p.tier, "paid")
        self.assertEqual(p.base_url, "https://api.mistral.ai/v1")
        self.assertIn("codestral-2508", p.default_models)

    def test_generated_roster_keeps_every_mistral_alias(self):
        roster = (REPO / "config" / "remote-agents.sh").read_text()
        rows = [ln.strip().strip('"') for ln in roster.splitlines()]
        aliases = {r.split("|")[0] for r in rows if r.count("|") >= 3 and r.split("|")[1] == "mistral"}
        self.assertLessEqual({"mistral", "mistral-codestral", "mistral-medium", "mistral-small",
                              "mistral-large-4"}, aliases, aliases)

    def test_dispatch_ladder_keeps_codestral_and_the_le_chonk_alternate(self):
        prefs = json.loads((REPO / "config" / "dispatch-preferences.json").read_text())
        entries = {e["id"]: e for e in prefs["order"]}
        self.assertEqual(entries["mistral-codestral"]["provider"], "mistral")
        alts = entries["nvidia-mistral-large4"].get("alternates", [])
        self.assertIn(("mistral", "mistral-large-4-0"), {(a["provider"], a["model"]) for a in alts})


if __name__ == "__main__":
    unittest.main()
