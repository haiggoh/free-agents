#!/usr/bin/env python3
"""Task 1: the meta.ai guest opt-in policy and the browser venv setup.

The opt-in lives in the csl local_registry section (schema 10, no schema bump): OFF by default,
unreadable/invalid settings read as OFF, set 1 refuses without --yes and shows the warning.
Tests use a tmp FREE_AGENTS_CONFIG_DIR and a tmp FA_META_AI_VENV — never live state (Do-not D6).
"""
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "bin"))
import session_menu_state as sms  # noqa: E402


def _load(path, name):
    import importlib.machinery, importlib.util
    loader = importlib.machinery.SourceFileLoader(name, str(path))
    spec = importlib.util.spec_from_loader(name, loader)
    assert spec is not None and spec.loader is not None
    mod = importlib.util.module_from_spec(spec)
    loader.exec_module(mod)
    return mod


mod = _load(ROOT / "bin" / "meta_ai_policy.py", "meta_ai_policy_task1")


def env_for(cfg, venv):
    return {sms.CONFIG_DIR_ENV: str(cfg), "FA_META_AI_VENV": str(venv),
            "PATH": os.environ.get("PATH", ""), "HOME": str(cfg.parent)}


def cli(*args, env):
    return subprocess.run([sys.executable, str(ROOT / "bin" / "meta_ai_policy.py"), *args],
                          capture_output=True, text=True, env=env)


class Tests(unittest.TestCase):
    def test_default_off(self):
        cfg = self._tmp_cfg()
        assert mod.enabled(env_for(cfg, self._tmp_venv())) is False

    def test_set_requires_yes(self):
        cfg = self._tmp_cfg(); venv = self._tmp_venv()
        r = cli("set", "1", env=env_for(cfg, venv))
        self.assertEqual(r.returncode, 2, r)
        self.assertIn("Turn on the meta.ai guest lane? (EXPERIMENTAL)", r.stdout)
        self.assertIn("against Meta's terms", r.stdout)
        self.assertIn("30 s", r.stdout)
        self.assertIn("100 a day", r.stdout)
        self.assertIn("IP address", r.stdout)
        assert mod.enabled(env_for(cfg, venv)) is False  # nothing saved
        r = cli("set", "1", "--yes", env=env_for(cfg, venv))
        self.assertEqual(r.returncode, 0, r)
        assert mod.enabled(env_for(cfg, venv)) is True

    def test_set_and_show_roundtrip_tmp_config(self):
        cfg = self._tmp_cfg(); venv = self._tmp_venv()
        err = mod.set_enabled(env_for(cfg, venv), True)
        self.assertIsNone(err, err)
        assert mod.enabled(env_for(cfg, venv)) is True
        err = mod.set_enabled(env_for(cfg, venv), False)
        self.assertIsNone(err, err)
        assert mod.enabled(env_for(cfg, venv)) is False

    def test_venv_override_invalid_aborts(self):
        cfg = self._tmp_cfg()
        bad = str(cfg / "no-such-parent") + "/meta-ai-venv"
        r = cli("set", "1", "--yes", env=env_for(cfg, bad))
        self.assertEqual(r.returncode, 1, r)
        self.assertIn("FA_META_AI_VENV", r.stderr)
        assert mod.enabled(env_for(cfg, bad)) is False  # nothing saved, still off

    def test_setup_script_help_runs_nothing(self):
        script = ROOT / "install" / "setup-meta-ai-browser.sh"
        r = subprocess.run(["bash", str(script), "--help"], capture_output=True, text=True)
        self.assertEqual(r.returncode, 0, r)
        self.assertIn("Usage:", r.stdout)
        self.assertNotIn("playwright", r.stderr.lower())

    def test_warning_text_mentions_terms_ip_and_limits(self):
        w = mod.warning_text()
        for needle in ("Turn on the meta.ai guest lane? (EXPERIMENTAL)",
                       "against Meta's terms", "IP address", "this Mac",
                       "30 s", "100 a day", "captcha, challenge or rate limit"):
            self.assertIn(needle, w, w)

    # --- helpers ----------------------------------------------------------

    def _tmp_cfg(self):
        d = Path(tempfile.mkdtemp(prefix="fa-meta-cfg-"))
        self.addCleanup(shutil.rmtree, d)
        return d

    def _tmp_venv(self):
        d = Path(tempfile.mkdtemp(prefix="fa-meta-venv-"))
        d.mkdir(parents=True, exist_ok=True)
        self.addCleanup(shutil.rmtree, d)
        return d


if __name__ == "__main__":
    unittest.main()
