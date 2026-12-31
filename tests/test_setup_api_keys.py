"""Offline credential onboarding checks; all credentials and HOME directories are fake."""
import contextlib
import importlib.util
import io
import os
from pathlib import Path
import select
import stat
import subprocess
import sys
import tempfile
import time
import unittest
from unittest.mock import patch

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent))   # for loadscale
import loadscale  # noqa: E402 — load-scaled waits (waypoint pty-litellm-venv-tests-flake)

# 0.69.1: the child Python's START-UP is not what these PTY tests measure; on a loaded or
# cold machine it alone outran the 4 s step budget. Start-up gets its own budget; both scale
# with the load average at call time.
STARTUP_S = 30


def _budget(seconds: float) -> float:
    return seconds * loadscale.current_scale()

ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / "install/setup-api-keys.py"
spec = importlib.util.spec_from_file_location("setup_api_keys", SCRIPT)
setup = importlib.util.module_from_spec(spec)
sys.modules[spec.name] = setup
spec.loader.exec_module(setup)


class SetupTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.home = Path(self.temp.name).resolve()
        self.keys = self.home / ".api_keys"

    def run_cli(self, *args):
        return subprocess.run([sys.executable, str(SCRIPT), *args], text=True,
                              input="", capture_output=True,
                              env={**os.environ, "HOME": str(self.home),
                                   "LA_API_KEYS_DIR": str(self.keys)}, timeout=5)

    def test_help_unknown_flags_and_inventory_never_create_store(self):
        for args, code in [(('--help',), 0), (('--not-a-flag',), 2), (('--list',), 0), ((), 1)]:
            result = self.run_cli(*args)
            self.assertEqual(result.returncode, code, result.stderr)
            self.assertFalse(self.keys.exists())

    def test_csl_entrypoint_works_without_local_configuration(self):
        result = subprocess.run([str(ROOT / "bin/csl"), "setup-remote", "--help"],
                                capture_output=True, text=True, timeout=5)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("LA_API_KEYS_DIR", result.stdout)

    def test_atomic_new_files_have_private_permissions_and_no_leftovers(self):
        with setup.Store(self.keys) as store:
            store.save_new("mistral", "fixture-value")
            self.assertEqual(store.state("mistral"), "saved")
        self.assertEqual(stat.S_IMODE(self.keys.stat().st_mode), 0o700)
        self.assertEqual(stat.S_IMODE((self.keys / "mistral").stat().st_mode), 0o600)
        self.assertEqual((self.keys / "mistral").read_text(), "fixture-value\n")
        self.assertEqual([p.name for p in self.keys.iterdir()], ["mistral"])

    def test_existing_key_and_mode_preserved_even_on_concurrent_add(self):
        with setup.Store(self.keys) as store:
            store.save_new("groq", "original-fixture")
            before = (self.keys / "groq").stat()
            with self.assertRaises(setup.StoreError):
                store.save_new("groq", "new-fixture")
        self.assertEqual((self.keys / "groq").read_text(), "original-fixture\n")
        self.assertEqual((self.keys / "groq").stat().st_ino, before.st_ino)
        self.assertEqual((self.keys / "groq").stat().st_mode, before.st_mode)

    def test_failed_publish_cleans_temp_and_does_not_create_key(self):
        with setup.Store(self.keys) as store:
            with patch.object(setup.os, "link", side_effect=OSError("fixture")):
                with self.assertRaises(OSError):
                    store.save_new("groq", "fixture-value")
        self.assertEqual(list(self.keys.iterdir()), [])

    def test_refuse_symlink_directory_and_parent(self):
        target = self.home / "target"
        target.mkdir(mode=0o700)
        self.keys.symlink_to(target, target_is_directory=True)
        for path in (self.keys, self.keys / "child"):
            with self.assertRaises(setup.StoreError):
                with setup.Store(path):
                    pass

    def test_refuse_nonprivate_directory_without_changing_mode(self):
        self.keys.mkdir(mode=0o755)
        with self.assertRaises(setup.StoreError):
            with setup.Store(self.keys):
                pass
        self.assertEqual(stat.S_IMODE(self.keys.stat().st_mode), 0o755)

    def test_foreign_owner_directory_refused(self):
        self.keys.mkdir(mode=0o700)
        with patch.object(setup.os, "getuid", return_value=os.getuid() + 1):
            with self.assertRaises(setup.StoreError):
                with setup.Store(self.keys):
                    pass

    def test_symlink_and_empty_existing_files_kept(self):
        self.keys.mkdir(mode=0o700)
        outside = self.home / "outside"
        outside.write_text("original")
        (self.keys / "groq").symlink_to(outside)
        (self.keys / "mistral").touch(mode=0o600)
        with setup.Store(self.keys) as store:
            self.assertEqual(store.state("groq"), "protected")
            self.assertEqual(store.state("mistral"), "empty (kept)")
            for name in ("groq", "mistral"):
                with self.assertRaises(setup.StoreError):
                    store.save_new(name, "fixture-value")
        self.assertEqual(outside.read_text(), "original")

    @pytest.mark.load_sensitive  # PTY paste; flaked in a loaded gate run 2026-11-22 (passes alone)
    def test_reject_multiline_commands_quotes_and_bad_account_id(self):
        for value in ("", "abc\nxyz", "export KEY=abc", "Bearer abc", '"abc"', "abc\x1b[1m", "üabc"):
            with self.subTest(value=value), self.assertRaises(setup.StoreError):
                setup.validate_value("groq", value)
        with self.assertRaises(setup.StoreError):
            setup.validate_value("cloudflare-account-id", "not-an-account-id")
        setup.validate_value("cloudflare-account-id", "a" * 32)

    def test_selection_deduplicates_and_missing_excludes_optional_accounts(self):
        with setup.Store(self.keys) as store:
            store.save_new("groq", "fixture-value")
            self.assertEqual([p.slug for p in setup.select("6,mistral 8", store)], ["mistral", "siliconflow"])
            missing = [p.slug for p in setup.select("missing", store)]
            self.assertNotIn("groq", missing)
            self.assertNotIn("github", missing)
            self.assertNotIn("cerebras", missing)
            with self.assertRaises(setup.StoreError):
                setup.select("1,invalid", store)

    def test_hidden_input_refuses_echo_fallback(self):
        with patch.object(setup.sys.stdin, "isatty", return_value=True), \
             patch.object(setup.sys.stderr, "isatty", return_value=True), \
             patch.object(setup.getpass, "getpass", side_effect=setup.getpass.GetPassWarning("fixture")):
            with self.assertRaises(setup.StoreError):
                setup.hidden_input("Key: ")

    def test_cancel_second_cloudflare_field_creates_nothing(self):
        provider = next(p for p in setup.PROVIDERS if p.slug == "cloudflare")
        with setup.Store(self.keys) as store, patch("builtins.input", return_value=""), \
             patch.object(setup, "hidden_input", side_effect=["fixture-value", KeyboardInterrupt]), \
             contextlib.redirect_stdout(io.StringIO()):
            with self.assertRaises(KeyboardInterrupt):
                setup.wizard(store, [provider])
        self.assertFalse(self.keys.exists())

    def test_existing_cloudflare_token_only_prompts_for_account(self):
        provider = next(p for p in setup.PROVIDERS if p.slug == "cloudflare")
        with setup.Store(self.keys) as store:
            store.save_new("cloudflare", "original-fixture")
            with patch("builtins.input", return_value=""), \
                 patch.object(setup, "hidden_input", return_value="a" * 32) as prompt, \
                 contextlib.redirect_stdout(io.StringIO()):
                setup.wizard(store, [provider])
            prompt.assert_called_once()
            self.assertIn("Account ID", prompt.call_args.args[0])
        self.assertEqual((self.keys / "cloudflare").read_text(), "original-fixture\n")

    def test_real_terminal_paste_is_hidden_and_saved(self):
        import pty
        pid, fd = pty.fork()
        if pid == 0:
            os.execve(sys.executable, [sys.executable, str(SCRIPT), "mistral"],
                      {**os.environ, "HOME": str(self.home), "LA_API_KEYS_DIR": str(self.keys)})
        output = b""
        stage = 0
        deadline = time.monotonic() + _budget(STARTUP_S + 10)
        secret = b"terminal-fixture-only"
        try:
            while time.monotonic() < deadline:
                ready, _, _ = select.select([fd], [], [], 0.1)
                if ready:
                    try:
                        chunk = os.read(fd, 8192)
                    except OSError:
                        break
                    if not chunk:
                        break
                    output += chunk
                if stage == 0 and b"Finish:" in output:
                    os.write(fd, b"\n")
                    stage = 1
                if stage == 1 and b"Enter skips provider):" in output:
                    os.write(fd, secret + b"\n")
                    stage = 2
                if b"Providers [Enter to quit]:" in output:
                    os.write(fd, b"q\n")
                    break
            self.assertEqual(stage, 2, output.decode())
            self.assertNotIn(secret, output)
            self.assertIn(b"Saved mistral (not tested)", output)
            self.assertEqual((self.keys / "mistral").read_bytes(), secret + b"\n")
        finally:
            os.close(fd)
            # Close the PTY and reap the bounded fixture process even on failure.
            try:
                os.kill(pid, 15)
            except ProcessLookupError:
                pass
            os.waitpid(pid, 0)

    @contextlib.contextmanager
    def terminal(self, *providers):
        import pty
        pid, fd = pty.fork()
        if pid == 0:
            os.execve(sys.executable, [sys.executable, str(SCRIPT), *providers],
                      {**os.environ, "HOME": str(self.home), "LA_API_KEYS_DIR": str(self.keys)})
        output = bytearray()
        position = 0

        def expect(token, timeout=4):
            nonlocal position
            # the first prompt also waits out the child's start-up
            deadline = time.monotonic() + _budget(timeout + (STARTUP_S if not output else 0))
            while time.monotonic() < deadline:
                found = output.find(token, position)
                if found >= 0:
                    position = found + len(token)
                    return
                if select.select([fd], [], [], 0.1)[0]:
                    try:
                        chunk = os.read(fd, 8192)
                    except OSError:
                        break
                    if not chunk:
                        break
                    output.extend(chunk)
            self.fail("Expected terminal message: " + token.decode())

        try:
            yield fd, expect, output
        finally:
            os.close(fd)
            try:
                os.kill(pid, 15)
            except ProcessLookupError:
                pass
            os.waitpid(pid, 0)

    def test_late_duplicate_paste_is_hidden_at_menu_and_next_provider_can_be_added(self):
        key = b"first-fixture"
        packet = b"\x1b[200~" + key + b"\x1b[201~"
        with self.terminal("mistral") as (fd, expect, output):
            expect(b"Finish:")
            os.write(fd, b"\n")
            expect(b"Enter skips provider):")
            os.write(fd, packet)
            expect(b"Providers [Enter to quit]:")
            os.write(fd, packet)
            expect(b"Paste ignored here")
            expect(b"Providers [Enter to quit]:")
            os.write(fd, b"siliconflow\n")
            expect(b"Finish:")
            os.write(fd, b"\n")
            expect(b"Enter skips provider):")
            os.write(fd, b"\x1b[200~second-fixture\x1b[201~")
            expect(b"Providers [Enter to quit]:")
            os.write(fd, b"q\n")
            expect(b"\x1b[?2004l")
            self.assertNotIn(key, output)
            self.assertNotIn(b"second-fixture", output)
        self.assertEqual((self.keys / "mistral").read_bytes(), key + b"\n")
        self.assertEqual((self.keys / "siliconflow").read_bytes(), b"second-fixture\n")

    @pytest.mark.load_sensitive  # PTY paste; flaked in a loaded gate run 2026-11-22 (passes alone)
    def test_multiline_paste_is_rejected_and_trailing_clipboard_newline_is_accepted(self):
        with self.terminal("mistral") as (fd, expect, output):
            expect(b"Finish:")
            os.write(fd, b"\n")
            expect(b"Enter skips provider):")
            os.write(fd, b"\x1b[200~bad-fixture\nsecond-line\x1b[201~")
            expect(b"no spaces, newlines")
            self.assertFalse((self.keys / "mistral").exists())
            expect(b"Enter skips provider):")
            os.write(fd, b"\x1b[200~good-fixture\n\x1b[201~")
            expect(b"Providers [Enter to quit]:")
            os.write(fd, b"q\n")
            self.assertNotIn(b"bad-fixture", output)
        self.assertEqual((self.keys / "mistral").read_bytes(), b"good-fixture\n")

    def test_complete_store_exits_without_picker(self):
        with setup.Store(self.keys) as store:
            for provider in setup.PROVIDERS:
                for name in provider.files:
                    store.save_new(name, "a" * 32 if name.endswith("account-id") else "fixture-value")
        with self.terminal() as (fd, expect, output):
            expect(b"All available providers have credentials saved. Setup complete.")
            expect(b"\x1b[?2004l")
            self.assertNotIn(b"Providers [Enter to quit]", output)

    def test_slow_interpreter_start_is_tolerated(self):
        """0.69.1 (waypoint free-agents-test-setup-api): the PTY waits used to count the child
        Python's START-UP against a 4 s step budget, so a loaded or cold machine failed with
        'Expected terminal message: Finish:'. A sitecustomize that sleeps 6 s stands in for a
        slow start; the flow must still complete. The load scale is pinned to x1 so ONLY the
        start-up budget can make this pass (at load 6.6 the x3.3 scale alone covered 6 s and a
        STARTUP_S = 0 mutant stayed green — measured 2026-12-04)."""
        slow = Path(self.home) / "slow-start"
        slow.mkdir()
        (slow / "sitecustomize.py").write_text("import time\ntime.sleep(6)\n")
        with patch.dict(os.environ, {"PYTHONPATH": str(slow)}), \
                patch.object(loadscale, "current_scale", return_value=1.0):
            with self.terminal("mistral") as (fd, expect, _output):
                expect(b"Finish:")
                os.write(fd, b"\n")
                expect(b"Enter skips provider):")
                os.write(fd, b"partial-fixture\x03")
                expect(b"Setup stopped.")

    def test_cancel_restores_terminal_echo_and_canonical_input(self):
        import termios
        with self.terminal("mistral") as (fd, expect, output):
            expect(b"Finish:")
            os.write(fd, b"\n")
            expect(b"Enter skips provider):")
            os.write(fd, b"partial-fixture\x03")
            expect(b"Setup stopped.")
            modes = termios.tcgetattr(fd)[3]
            self.assertTrue(modes & termios.ECHO)
            self.assertTrue(modes & termios.ICANON)
            self.assertNotIn(b"partial-fixture", output)
            self.assertFalse((self.keys / "mistral").exists())

    PAID = {"cerebras", "huggingface", "llm7", "mistral", "siliconflow", "vercel",
            # meta: paid BY DESIGN (Meta Model API is pay-as-you-go, user-approved 2026-12-21,
            # Plan A Task 5) — not a probe verdict; no key exists here, so it is never probed.
            "meta",
            # moonshot: paid BY DESIGN ($1 minimum top-up before any API call, platform.kimi.ai docs
            # read 2026-12-30) — not a probe verdict; no key exists here.
            "moonshot"}   # 0.69.0 measured set + meta

    def test_paid_flag_matches_the_registry_paid_tier(self):
        import json
        reg = json.loads((ROOT / "config" / "remote-registry.json").read_text())["providers"]
        self.assertEqual({p.slug for p in setup.PROVIDERS if p.paid}, self.PAID)
        self.assertEqual({p.slug for p in setup.PROVIDERS if p.paid},
                         {s for s, v in reg.items() if v.get("tier") == "paid"} & {p.slug for p in setup.PROVIDERS})

    def test_missing_sweep_skips_paid_but_a_named_paid_provider_is_selectable(self):
        with setup.Store(self.keys) as store:
            missing = {p.slug for p in setup.select("missing", store)}
            self.assertFalse(missing & self.PAID, missing & self.PAID)
            self.assertEqual([p.slug for p in setup.select("llm7", store)], ["llm7"])

    def test_list_labels_every_paid_row_and_no_free_row(self):
        out = self.run_cli("--list").stdout
        rows = [ln for ln in out.splitlines() if ln[:4].strip().rstrip(")").isdigit()]
        names = {p.name: p.paid for p in setup.PROVIDERS}
        seen = 0
        for ln in rows:
            name = next(n for n in names if n in ln)
            self.assertEqual(setup.PAID_LABEL in ln, names[name], ln)
            seen += 1
        self.assertEqual(seen, len(setup.PROVIDERS))

    def test_retired_github_is_absent_and_cannot_write_a_credential(self):
        result = self.run_cli("--list")
        self.assertNotIn("GitHub", result.stdout)
        with setup.Store(self.keys) as store:
            with self.assertRaises(setup.StoreError):
                setup.select("github", store)
            with self.assertRaises(setup.StoreError):
                store.save_new("github-models", "fixture-value")
        self.assertFalse(self.keys.exists())

    @pytest.mark.load_sensitive  # PTY paste; flaked in a loaded gate run 2026-11-22 (passes alone)
    def test_bracketed_paste_advances_without_enter_and_returns_to_picker(self):
        import pty
        pid, fd = pty.fork()
        if pid == 0:
            os.execve(sys.executable, [sys.executable, str(SCRIPT), "mistral"],
                      {**os.environ, "HOME": str(self.home), "LA_API_KEYS_DIR": str(self.keys)})
        output = b""
        deadline = time.monotonic() + _budget(STARTUP_S + 5)
        stage = 0
        secret = b"automatic-fixture-only"
        try:
            while time.monotonic() < deadline:
                if select.select([fd], [], [], 0.1)[0]:
                    try:
                        output += os.read(fd, 8192)
                    except OSError:
                        break
                if stage == 0 and b"Finish:" in output:
                    os.write(fd, b"\n")
                    stage = 1
                if stage == 1 and b"API key/token (" in output:
                    packet = b"\x1b[200~" + secret + b"\x1b[201~"
                    os.write(fd, packet + packet)
                    stage = 2
                if stage == 2 and b"Providers [Enter to quit]:" in output:
                    os.write(fd, b"q\n")
                    stage = 3
                    break
            self.assertEqual(stage, 3, "Paste must advance without Enter and return to the picker")
            self.assertIn("✓ Key received".encode(), output)
            self.assertNotIn(secret, output)
            self.assertEqual((self.keys / "mistral").read_bytes(), secret + b"\n")
        finally:
            os.close(fd)
            try:
                os.kill(pid, 15)
            except ProcessLookupError:
                pass
            os.waitpid(pid, 0)


class AgyLoginRowTests(unittest.TestCase):
    """Plan A Task 4: the "Antigravity (Google sign-in)" row beside the Gemini API-key row."""

    def test_agy_row_follows_gemini(self):
        slugs = [p.slug for p in setup.PROVIDERS]
        self.assertEqual(slugs[slugs.index("gemini") + 1], "agy",
                         f"agy must sit directly after gemini, got {slugs[:5]}")
        # The order the user sees in csl (KEY_PROVIDERS sorted): nvidia, gemini, agy, groq.
        sys.path.insert(0, str(ROOT / "bin"))
        import session_picker_model as m
        order = [p.slug for p in m._key_provider_order()]
        self.assertEqual(order[:4], ["nvidia", "gemini", "agy", "groq"], order[:6])

    def test_login_row_needs_no_key_file(self):
        agy = next(p for p in setup.PROVIDERS if p.slug == "agy")
        self.assertEqual(agy.auth, "login")
        self.assertEqual(agy.files, ())
        self.assertEqual(agy.login_cmd, ("agy", "login"))
        # provider_has_key("agy") is vacuously True (empty files tuple) — proof the login
        # row's status must never be derived from it. The pilot tests pin the real labels.
        with tempfile.TemporaryDirectory() as d:
            sys.path.insert(0, str(ROOT / "bin"))
            import session_picker_model as m
            with patch.dict(os.environ, {"LA_API_KEYS_DIR": d}):
                self.assertTrue(m.provider_has_key("agy"))

    def test_wizard_login_provider_prints_steps_runs_login_saves_nothing(self):
        agy = next(p for p in setup.PROVIDERS if p.slug == "agy")
        with tempfile.TemporaryDirectory() as d:
            store = setup.Store(Path(d) / "keys")
            env = {k: v for k, v in os.environ.items() if k != "AGY_BIN"}   # the PATH default
            (Path(d) / "bin").mkdir()
            fake = Path(d) / "bin" / "agy"
            fake.write_text("#!/bin/sh\nexit 0\n")
            fake.chmod(0o755)
            env["PATH"] = str(fake.parent)
            with patch.dict(os.environ, env, clear=True), patch("subprocess.run") as run, \
                    patch.object(sys, "platform", "darwin"), \
                    contextlib.redirect_stdout(io.StringIO()) as out:
                setup.wizard(store, [agy])
            run.assert_called_once()
            self.assertEqual(tuple(run.call_args.args[0]), (str(fake), "login"))
            keys = Path(d) / "keys"
            self.assertEqual(list(keys.iterdir()) if keys.exists() else [], [],
                             "the login row saves no key files")
            self.assertIn(agy.steps, out.getvalue())

    def test_agy_missing_on_macos_gets_the_brew_hint(self):
        agy = next(p for p in setup.PROVIDERS if p.slug == "agy")
        env = {k: v for k, v in os.environ.items() if k != "AGY_BIN"}
        with tempfile.TemporaryDirectory() as d:
            env["PATH"] = d
            with patch.dict(os.environ, env, clear=True), patch.object(sys, "platform", "darwin"), \
                    patch("subprocess.run") as run, contextlib.redirect_stdout(io.StringIO()) as out:
                setup.wizard(setup.Store(Path(d) / "keys"), [agy])
        run.assert_not_called()
        self.assertIn("brew install --cask antigravity-cli", out.getvalue())


    def test_wizard_login_uses_agy_bin_and_refuses_a_bad_one(self):
        """M2 review F1: the wizard's sign-in runs the agy AGY_BIN names; a SET but missing
        AGY_BIN is refused loudly (explicit overrides fail loudly), never PATH's agy."""
        agy = next(p for p in setup.PROVIDERS if p.slug == "agy")
        with tempfile.TemporaryDirectory() as d:
            fake = Path(d) / "my-agy"
            fake.write_text("#!/bin/sh\nexit 0\n")
            store = setup.Store(Path(d) / "keys")
            with patch.dict(os.environ, {"AGY_BIN": str(fake)}), patch("subprocess.run") as run, \
                    contextlib.redirect_stdout(io.StringIO()):
                setup.wizard(store, [agy])
            self.assertEqual(tuple(run.call_args.args[0]), (str(fake), "login"))
            with patch.dict(os.environ, {"AGY_BIN": str(Path(d) / "missing")}), \
                    patch("subprocess.run") as run, contextlib.redirect_stdout(io.StringIO()) as out:
                setup.wizard(store, [agy])
            run.assert_not_called()
            self.assertIn("AGY_BIN", out.getvalue())


class WslDogfoodTests(unittest.TestCase):
    """WSL2/Ubuntu one-line-installer dogfood, 2026-12-29."""

    def test_recommended_is_nvidia_then_agy_then_gemini(self):
        self.assertEqual([p.slug for p in setup.recommended_providers()], ["nvidia", "agy", "gemini"])

    def test_main_recommended_runs_one_pass_over_the_three_without_the_full_menu(self):
        calls = []
        with tempfile.TemporaryDirectory() as d, \
                patch.object(setup, "wizard", side_effect=lambda st, prov, t=None: calls.append(
                    [p.slug for p in prov]) or False), \
                patch.object(setup, "TerminalInput", return_value=contextlib.nullcontext(None)), \
                patch.object(sys.stdin, "isatty", return_value=True), \
                patch.object(sys.stderr, "isatty", return_value=True), \
                contextlib.redirect_stdout(io.StringIO()) as out:
            rc = setup.main(["--recommended", "--keys-dir", os.path.realpath(d)])
        self.assertEqual(rc, 0)
        self.assertEqual(calls, [["nvidia", "agy", "gemini"]], "exactly one pass, in that order")
        self.assertNotIn("Optional accounts", out.getvalue(), "the full 19-row menu is not shown")

    def _agy_wizard(self, path_dir, platform="linux"):
        agy = next(p for p in setup.PROVIDERS if p.slug == "agy")
        env = {k: v for k, v in os.environ.items() if k != "AGY_BIN"}
        env["PATH"] = str(path_dir)
        with tempfile.TemporaryDirectory() as d, patch.dict(os.environ, env, clear=True), \
                patch.object(sys, "platform", platform), patch("subprocess.run") as run, \
                contextlib.redirect_stdout(io.StringIO()) as out:
            setup.wizard(setup.Store(Path(d)), [agy])
        return run, out.getvalue()

    def test_agy_not_executable_on_path_is_skipped_with_a_hint_not_errno_13(self):
        # WSL appends Windows PATH entries; a non-executable `agy` there gave
        # "[Errno 13] Permission denied: 'agy'".
        with tempfile.TemporaryDirectory() as bindir:
            (Path(bindir) / "agy").write_text("not a program")   # mode 0644
            run, out = self._agy_wizard(bindir)
        run.assert_not_called()
        self.assertIn("not installed", out)
        self.assertNotIn("brew", out, "a Linux host gets no Homebrew hint")
        self.assertIn("antigravity.google", out)

    def test_agy_on_path_runs_the_resolved_binary(self):
        with tempfile.TemporaryDirectory() as bindir:
            fake = Path(bindir) / "agy"
            fake.write_text("#!/bin/sh\nexit 0\n")
            fake.chmod(0o755)
            run, _ = self._agy_wizard(bindir, platform="darwin")
        self.assertEqual(tuple(run.call_args.args[0]), (str(fake), "login"))

    def test_url_opener_on_wsl_prefers_wslview_then_explorer(self):
        found = {"wslview": None, "explorer.exe": "/mnt/c/Windows/explorer.exe", "xdg-open": "/usr/bin/xdg-open"}
        env = {k: v for k, v in os.environ.items() if k != "LA_URL_OPENER"}
        env["WSL_DISTRO_NAME"] = "Ubuntu"
        with patch.dict(os.environ, env, clear=True), patch.object(sys, "platform", "linux"), \
                patch("shutil.which", side_effect=found.get):
            self.assertEqual(setup.url_opener(), ["/mnt/c/Windows/explorer.exe"])
            found["wslview"] = "/usr/bin/wslview"
            self.assertEqual(setup.url_opener(), ["/usr/bin/wslview"])

    def test_picker_open_url_on_linux_without_an_opener_spawns_nothing(self):
        # Linux /usr/bin/open is openvt (kbd): falling back to "open" there starts the wrong tool.
        sys.path.insert(0, str(ROOT / "bin"))
        import session_picker_model as m
        env = {k: v for k, v in os.environ.items() if k != "LA_URL_OPENER"}
        with patch.dict(os.environ, env, clear=True), patch.object(sys, "platform", "linux"), \
                patch.object(m._KEY_MODULE, "url_opener", return_value=None), \
                patch("subprocess.Popen") as popen:
            m.open_url("https://example.invalid/")
        popen.assert_not_called()

    def test_wizard_open_page_without_an_opener_prints_the_url_hint(self):
        nv = next(p for p in setup.PROVIDERS if p.slug == "nvidia")
        answers = iter(["o", ""])
        with tempfile.TemporaryDirectory() as d, patch.object(setup, "url_opener", return_value=None), \
                patch.object(setup, "hidden_input", return_value=""), \
                patch("builtins.input", side_effect=lambda *_: next(answers)), \
                patch("subprocess.Popen") as popen, contextlib.redirect_stdout(io.StringIO()) as out:
            setup.wizard(setup.Store(Path(d)), [nv])
        popen.assert_not_called()
        self.assertIn("Open the URL above in your browser", out.getvalue())


if __name__ == "__main__":
    unittest.main()
