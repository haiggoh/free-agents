"""tests/test_action_typed_settings.py — nicegui plan Task 5: every stepping Action row must
carry typed metadata (choices/value/put) so GUI adapters can render real controls (select /
toggle) instead of parse-the-label or cycle-a-button. `name` is the label without the current
value; empty `id` means adapters derive f"{type(screen).__name__}.{key}"."""

import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "bin"))
import session_picker_model as m


def synthetic_settings() -> m.Settings:
    s = m.Settings()
    s.last_launched_model = {"local_session": "qwen-3.8-operator",
                             "remote_api_session": "nvidia-a", "lowkey": None}
    s.last_launched_tier = {"remote_api_session": "unknown"}
    s.routes = {"agent": "free-first"}
    s.hw_hardware = "mlx"
    return s


def all_screens():
    """Every Screen subclass over a synthetic populated Settings (ledger ruling: test-local
    helper over the model classes; build_screen arrives in Task 6)."""
    s = synthetic_settings()
    agents = [m.RemoteAgent("nvidia-a", "nvidia", "NVIDIA A", "unknown", model_id="nvidia-a")]
    local = [m.LocalModel("qwen-3.8-operator", family="qwen")] if hasattr(m, "LocalModel") else []
    screens = [
        m.HomeScreen(s),
        m.LocalScreen(s, local),
        m.RemoteScreen(s, agents),
        m.LowkeyScreen(s, local, api_agents=agents),
        m.APIKeysScreen(s),
        m.RuntimeManagerScreen(s),
        m.VersionsScreen(s, "promote", owner=m.SUB),
        m.DownloadScreen(s, [], 100.0, 20.0),
        m.RateLimiterScreen(s),
        m.RemoteFiltersScreen(s),
        m.CloudConfigScreen(s),
        m.ThemeConfigScreen(s),
        m.LaunchdScreen(s),
        m.AboutScreen(s),
    ]
    if hasattr(m, "MemoryGuardScreen"):
        screens.append(m.MemoryGuardScreen(s))
    return screens


class TypedSettingMetadata(unittest.TestCase):
    def test_every_stepping_row_is_typed(self):
        for scr in all_screens():
            for a in scr.actions():
                if a.step is not None:
                    with self.subTest(screen=type(scr).__name__, key=a.key):
                        self.assertIsNotNone(a.choices, "choices missing")
                        self.assertIsNotNone(a.value, "value getter missing")
                        self.assertIsNotNone(a.put, "put missing")
                        self.assertTrue(callable(a.value) and callable(a.put))

    def test_put_then_step_round_trip(self):
        # close-gaps Task 2 (Review Focus 1): put() stores a value step() cycles FROM, so the
        # GUI's select and csl's arrows agree — put(choices[0]) then step(+1) reads choices[1]
        for scr in all_screens():
            for a in scr.actions():
                if a.step is None or not a.enabled:
                    continue
                with self.subTest(screen=type(scr).__name__, key=a.key):
                    put, get = a.put, a.value
                    assert put is not None and get is not None, "put/value missing"
                    self.assertGreaterEqual(len(a.choices), 2)
                    put(a.choices[0])
                    self.assertEqual(get(), a.choices[0])
                    a.step(1)
                    self.assertEqual(get(), a.choices[1])

    def test_put_is_what_the_row_label_shows(self):
        # M1 QC (2026-01-01): a row whose put/step/value all used the WRONG setting key passed
        # the round trip; the label reads the real key, so a put must show up in a fresh label
        for scr in all_screens():
            for a in scr.actions():
                if a.step is None or not a.enabled or len(a.labels) != len(a.choices):
                    continue
                put, get = a.put, a.value
                assert put is not None and get is not None
                i = next((i for i, c in enumerate(a.choices)
                          if c != get() and a.labels[i] not in a.label), None)
                if i is None:
                    continue
                with self.subTest(screen=type(scr).__name__, key=a.key):
                    put(a.choices[i])
                    fresh = next((b for b in scr.actions() if b.key == a.key), None)
                    if fresh is None:
                        continue      # an earlier row's put hid this dependent row (auto-mode's z)
                    self.assertIn(a.labels[i], fresh.label)

    def test_default_mode_cycle_under_policy_never_raises(self):
        # M1 QC: the managed-policy return must come BEFORE the next mode is computed (the old
        # order) — a blocked policy plus an unknown stored mode used to be a no-op, not a crash
        import json
        import os
        import tempfile
        from unittest import mock
        with tempfile.TemporaryDirectory() as d:
            Path(d, "managed-settings.json").write_text(json.dumps(
                {"permissions": {"disableBypassPermissionsMode": "disable"}}))
            with mock.patch.dict(os.environ, {"FA_MANAGED_SETTINGS_DIR": d}):
                s = synthetic_settings()
                s.default_mode = "plan"
                m.CloudConfigScreen(s)._cycle_default_mode()
                self.assertEqual(s.default_mode, "plan")

    def test_put_typed_value_equals_step_effect(self):
        s = m.Settings()
        s.telemetry = False
        a = m.setting("t", "Telemetry", (False, True),
                      lambda: s.telemetry, lambda v: setattr(s, "telemetry", v))
        a.put(True)
        self.assertIs(s.telemetry, True, "put(True) must set the field")
        s.telemetry = False
        a.step(1)
        self.assertIs(s.telemetry, True, "one step(+1) from False must equal put(True)")

    def test_setting_carries_name_and_semantic_id_defaults(self):
        s = m.Settings()
        a = m.setting("t", "Telemetry: OFF", (False, True), lambda: s.telemetry,
                      lambda v: setattr(s, "telemetry", v), name="Telemetry")
        self.assertEqual(a.name, "Telemetry")
        self.assertEqual(a.id, "")          # empty => adapters derive it
        self.assertIsNotNone(a.choices)


if __name__ == "__main__":
    unittest.main()
