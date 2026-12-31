"""tests/test_picker_core.py — nicegui plan Task 6: picker_core holds the non-terminal core
(settings build, Savers, build_screen, loaders, command_for) so both frontends (Textual app and
NiceGUI adapter) drive the same code without importing the Textual app."""
import json
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "bin"))
import session_menu_state as sms  # noqa: E402
import session_picker_model as m  # noqa: E402
import picker_core as pc  # noqa: E402


class BuildSettings(unittest.TestCase):
    def test_reads_store_and_env(self):
        with tempfile.TemporaryDirectory() as d:
            cfg = Path(d)
            sms.save_effort(cfg, "local_session", "high")
            savers = pc.Savers(cfg)
            with mock.patch.dict(os.environ, {"CSL_TELEMETRY": "1"}):
                s = pc.build_settings(None, savers, env=dict(os.environ))
            self.assertIs(s.telemetry, True, "CSL_TELEMETRY=1 must land in Settings")
            self.assertEqual(s.local_effort, "high", "the store's effort must be read")


class RemoteFiltersSaveThroughSavers(unittest.TestCase):
    def test_large_context_toggle_lands_in_the_savers_dir_not_repo_config(self):
        # main 0.62.0 C9 wrote remote_filters straight to sms.REPO_CONFIG_DIR, the only setting
        # that bypassed the injected saver: with LA_SESSION_MENU_CONFIG_DIR (GUI, tests) the
        # read and the write landed in DIFFERENT dirs and the toggle never stuck
        with tempfile.TemporaryDirectory() as d, tempfile.TemporaryDirectory() as repo:
            cfg = Path(d)
            with mock.patch.object(sms, "REPO_CONFIG_DIR", Path(repo)):
                s = pc.build_settings(None, pc.Savers(cfg))
                scr = pc.build_screen(m.Nav("remote_filters", m.HOME_OWNED), s, {}).screen
                row = next(a for a in scr.actions() if a.key == "d")
                self.assertTrue(row.put, "the Large-context row must be a typed setting")
                row.put(False)
                self.assertIs(sms.load(cfg).remote_filters.get("large_context_only"), False,
                              "toggle not in the savers dir")
                # csl's route (Enter -> run()): main 0.62.0-0.63.2 raised AttributeError here
                # ('RemoteFiltersScreen' has no '_regroup') right after saving
                row.run()
            stored = sms.load(cfg).remote_filters
            self.assertIs(stored.get("large_context_only"), True, "run() must toggle it back on")
            self.assertEqual(list(Path(repo).iterdir()), [], "REPO_CONFIG_DIR must stay untouched")


class SaversMerge(unittest.TestCase):
    def test_two_frontends_field_level_merge(self):
        with tempfile.TemporaryDirectory() as d:
            a = pc.Savers(Path(d))
            b = pc.Savers(Path(d))           # a second frontend on the SAME dir (possibly stale)
            a.effort("local_session", "high")
            b.temperature("local_session", "0.3")
            doc = json.loads((Path(d) / "session-menu.local.json").read_text())
            self.assertEqual(doc["effort"]["local_session"], "high",
                             "A's effort save must survive B's temperature save")
            self.assertEqual(doc["temperature"]["local_session"], "0.3")


class BuildScreen(unittest.TestCase):
    TARGETS = ["home", "about", "local", "remote", "lowkey", "download", "rate_limiter",
               "memguard", "runtime_manager", "runtime", "runtime_launchd", "api_keys",
               "runtime_versions:promote", "remote_filters", "cloud_config", "theme_config"]

    def test_covers_every_target(self):
        s = m.Settings()
        cache = {"local": [m.LocalModel("qwen-3.8-operator", family="qwen")],
                 "remote": [m.RemoteAgent("nvidia-a", "nvidia", "NVIDIA A", "unknown",
                                          model_id="nvidia-a")]}
        for t in self.TARGETS:
            with self.subTest(target=t):
                b = pc.build_screen(m.Nav(t, m.HOME_OWNED), s, dict(cache))
                self.assertIsNotNone(b.screen, t)
                self.assertIsInstance(b.prefetch, tuple)

    def test_prefetch_kinds(self):
        s = m.Settings()
        self.assertEqual(pc.build_screen(m.Nav("download", m.HOME_OWNED), s, {}).prefetch,
                         ("catalog",))
        b = pc.build_screen(m.Nav("runtime_versions:promote", m.HOME_OWNED), s, {})
        self.assertEqual(b.prefetch, (b.screen.inventory_kind,))


class CommandFor(unittest.TestCase):
    def test_lanes_unchanged(self):
        env = {"CSL_SELF": "/stub/csl", "CSL_REMOTE_LAUNCHER": "/stub/remote-session.sh"}
        with mock.patch.dict(os.environ, env, clear=False):
            local = pc.command_for(m.LaunchRequest("local", ["local", "--model", "x"], {}, "x"))
            self.assertEqual(local[0], "/stub/csl")
            self.assertIn("--picker-launch", local)
            self.assertIn("--model", local)
            remote = pc.command_for(m.LaunchRequest("remote", ["remote", "-a", "nvidia-a"], {}, "nvidia-a"))
            self.assertEqual(remote[0], "/stub/remote-session.sh")
            self.assertIn("-a", remote)
            self.assertIn("nvidia-a", remote)
            lowkey = pc.command_for(m.LaunchRequest("lowkey", ["lowkey", "--model", "x"], {}, "x"))
            self.assertTrue(lowkey[1].endswith("lowkey-cli.py"))
            self.assertIn("--model", lowkey)


if __name__ == "__main__":
    unittest.main()


class CatchupMergeFindings(unittest.TestCase):
    """2026-12-31 catch-up merge (M1 review): main behaviours the branch's core had lost."""

    def test_memguard_save_warning_is_surfaced(self):
        with tempfile.TemporaryDirectory() as d:
            savers = pc.Savers(Path(d))
            with mock.patch.object(sms, "save_memguard", return_value="memguard store unwritable"):
                savers.memguard({"enabled": True})
            self.assertEqual(savers.warnings, ["memguard store unwritable"],
                             "main's _save_mg surfaced the save warning; the core swallowed it")

    def test_store_load_warnings_reach_the_frontend(self):
        real = sms.load

        def load_with_warning(cfg):
            st = real(cfg)
            st.warnings.append("store was corrupt; defaults used")
            return st
        with tempfile.TemporaryDirectory() as d:
            savers = pc.Savers(Path(d))
            with mock.patch.object(sms, "load", side_effect=load_with_warning):
                pc.build_settings(None, savers)
            self.assertIn("store was corrupt; defaults used", savers.warnings,
                          "main showed sms.load()'s warnings at picker start")

    def test_unwired_remote_filter_write_follows_the_canonical_config_dir(self):
        with tempfile.TemporaryDirectory() as d, tempfile.TemporaryDirectory() as repo:
            env = {"FREE_AGENTS_CONFIG_DIR": d}
            with mock.patch.dict(os.environ, env), mock.patch.object(sms, "REPO_CONFIG_DIR", Path(repo)):
                s = pc.build_settings(None, pc.Savers(Path(d)))
                s.on_remote_filters_saved = None          # the unwired fallback path
                scr = pc.build_screen(m.Nav("remote_filters", m.HOME_OWNED), s, {}).screen
                scr._put_remote_filter("paid_shown", True)
                self.assertTrue(sms.load(Path(d)).remote_filters.get("paid_shown"),
                                "the fallback must write where sms.config_dir() points (main R1-A)")

    def test_frontends_resolve_the_config_dir_through_sms_config_dir(self):
        # main R1-A (3d52bd0f): one call-time resolver; FREE_AGENTS_CONFIG_DIR is canonical
        bad = 'os.environ.get("LA_SESSION_MENU_CONFIG_DIR") or sms.REPO_CONFIG_DIR'
        root = Path(__file__).resolve().parents[1]
        checked = 0
        for rel in ("bin/session_picker.py", "bin/fa_gui/app.py"):
            src = (root / rel).read_text(encoding="utf-8")
            checked += 1
            self.assertNotIn(bad, src, f"{rel} bypasses sms.config_dir()")
            self.assertIn("config_dir()", src, f"{rel} must call sms.config_dir()")
        self.assertEqual(checked, 2)
