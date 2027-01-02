#!/usr/bin/env python3
"""The JSON files that NAME models must agree with the single source of truth.

config/remote-registry.yaml holds the objective model/provider facts. Three hand-kept JSON files
refer to its entries and are NOT generated from it (maintainer preferences and field notes stay
separate on purpose, user 2026-10-21), so this test is what stops them drifting:

  config/broken-nvidia-models.json   every alias exists in the YAML, with the same model id
  config/remote-model-notes.json     every alias key exists in the YAML
  config/dispatch-preferences.json   every remote provider/model exists in the YAML; every local
                                     alias is a la_register alias; nothing hidden as broken is on
                                     a dispatch or fallback list

Usage: python3 tests/test_model_facts_drift.py [-v]   (needs pyyaml: run under the LiteLLM venv)
"""
import json
import subprocess
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
try:
    import yaml
except ImportError:  # pragma: no cover
    yaml = None


def load(rel):
    return json.loads((ROOT / rel).read_text())


@unittest.skipIf(yaml is None, "pyyaml not installed (run under the LiteLLM venv)")
class ModelFactsDrift(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        reg = yaml.safe_load((ROOT / "config/remote-registry.yaml").read_text())
        cls.entries = {e["alias"]: e for e in reg["entries"]}
        cls.ids = {(e["provider"], e["model_id"]) for e in reg["entries"]}
        cls.providers = set(reg["providers"])
        # The registered LOCAL aliases, read the way the launchers read them (the live-config
        # resolution in config-lib.sh), from a probe with the ambient overrides STRIPPED —
        # an xdist worker can carry a leaked LA_CONFIG_DIR from an unrelated test module.
        # Reading the tree's own files made this test worktree-state-dependent: a fresh
        # worktree judged the user's personal aliases against the 9-model example roster
        # (gate run 2026-10-23). When only example defaults are available there is no live
        # registry to judge against, so the guard skips judgment (empty set).
        probe = subprocess.run(
            ["env", "-u", "LA_CONFIG_DIR", "-u", "LA_LIVE_CONFIG_DIR", "-u", "LA_USER_STATE_DIR",
             "bash", "-c",
             '. "$1" >/dev/null 2>&1; la_load_config >/dev/null 2>&1; '
             'printf "%s\\t%s\\t%s" "${LA_ALIASES[*]:-}" "${LA_FALLBACK_CONFIG:-0}" "${LA_CONFIG_SOURCE:-}"',
             "probe", str(ROOT / "config/config-lib.sh")],
            capture_output=True, text=True)
        cls.local_aliases: set[str] = set()
        if probe.returncode == 0:
            aliases, fallback, _source = (probe.stdout.split("\t", 2) + ["", "0", ""])[:3]
            if fallback.strip() != "1":
                cls.local_aliases = set(aliases.split())

    def test_broken_list_names_yaml_entries(self):
        for m in load("config/broken-nvidia-models.json")["models"]:
            with self.subTest(alias=m.get("alias")):
                self.assertTrue(m["alias"] in self.entries, f"{m['alias']}: alias not in remote-registry.yaml")
                self.assertEqual(m["model_id"], self.entries[m["alias"]]["model_id"])

    def test_model_notes_name_yaml_entries(self):
        for alias in load("config/remote-model-notes.json"):
            if alias.startswith("_"):
                continue
            with self.subTest(alias=alias):
                self.assertTrue(alias in self.entries, f"{alias}: alias not in remote-registry.yaml")

    # Plan A Task 3 added a THIRD lane kind: "cli" runs a sign-in CLI (agy) through its own dispatch
    # program, not an HTTP provider, so it has no remote-registry.yaml entry to agree with. Its
    # model catalogue is only available live (`agy models`), so offline it is checked against what
    # the dispatcher actually implements: a known CLI provider whose dispatch program exists.
    CLI_PROGRAMS = {"agy": "bin/agy-dispatch.py"}

    def _entry_error(self, e):
        """None when a dispatch/fallback entry agrees with the facts, else the reason."""
        kind = e.get("kind")
        if kind == "local":
            if self.local_aliases and e["alias"] not in self.local_aliases:
                return f"{e['alias']}: not a la_register alias"
            return None                     # a checkout without config files cannot judge
        if kind == "cli":
            prog = self.CLI_PROGRAMS.get(e.get("provider"))
            if prog is None:
                return f"{e.get('provider')}: not an implemented cli provider"
            if not (ROOT / prog).is_file():
                return f"{prog}: the cli dispatch program is missing"
            return None if e.get("model") else f"{e.get('id')}: cli entry names no model"
        if kind == "browser":
            # Plan B: browser lanes drive logged-out meta.ai in a throwaway Chrome,
            # not an HTTP provider, so there is no remote-registry.yaml entry to agree
            # with offline (the model/catalogue is only learnable live at Task 5).
            return None
        if e["provider"] not in self.providers:
            return f"{e['provider']}: provider not in the YAML"
        if (e["provider"], e["model"]) not in self.ids:
            return f"{e['provider']}:{e['model']}: not in the YAML"
        return None

    def test_dispatch_and_fallback_models_exist(self):
        prefs = load("config/dispatch-preferences.json")
        for e in prefs["order"] + prefs.get("session_fallbacks", {}).get("order", []):
            with self.subTest(entry=e.get("id") or e.get("model")):
                self.assertIsNone(self._entry_error(e))

    def test_cli_check_rejects_an_unknown_cli(self):
        """Planted positives: the cli branch must be able to fail, not just pass everything."""
        self.assertIsNotNone(self._entry_error({"kind": "cli", "provider": "nope", "model": "m"}))
        self.assertIsNotNone(self._entry_error({"kind": "cli", "provider": "agy", "model": ""}))
        self.assertIsNotNone(self._entry_error({"kind": "remote", "provider": "nope", "model": "m"}))

    def test_nothing_hidden_as_broken_is_recommended(self):
        broken = {m["model_id"] for m in load("config/broken-nvidia-models.json")["models"]}
        prefs = load("config/dispatch-preferences.json")
        for e in prefs["order"] + prefs.get("session_fallbacks", {}).get("order", []):
            if e.get("kind") != "local" and e.get("model"):
                with self.subTest(model=e["model"]):
                    self.assertFalse(e["model"] in broken, f"{e['model']}: hidden as broken but recommended")


if __name__ == "__main__":
    unittest.main()
