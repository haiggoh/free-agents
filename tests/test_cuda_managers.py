#!/usr/bin/env python3
"""tests/test_cuda_managers.py — the registered CUDA managers (plan Task 14; five since Task 4).

No CUDA hardware here: every test stubs the command runner and pip. Covers: side-by-side
versioned venvs, the GPU smoke GATING promote (a failed smoke leaves the live pin untouched),
dead venv -> broken, the legacy unversioned dir listed as "legacy", --cuda-version validation,
the PyTorch index mapping, and sglang's --only-binary flashinfer-python (never source-build).

Run: ~/.local/pipx/venvs/litellm/bin/python -m pytest tests/test_cuda_managers.py
"""

import os
import subprocess
import sys
import tempfile
import unittest
from unittest import mock
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "install"))

import managers  # noqa: E402
import managers._cuda  # noqa: F401,E402
import managers.litellm  # noqa: F401,E402
import managers.llama_cpp  # noqa: F401,E402
import managers.mlx_vlm  # noqa: F401,E402
import managers.moespresso  # noqa: F401,E402
import managers.omlx  # noqa: F401,E402
import managers.prism  # noqa: F401,E402
import managers.rapid_mlx  # noqa: F401,E402
import managers.vllm_mlx  # noqa: F401,E402
from managers._common import ManagerError  # noqa: E402


def make_venv(root: Path, prefix: str, version: str, binary: str) -> Path:
    target = root / f"{prefix}-{version}"
    subprocess.run([sys.executable, "-m", "venv", "--without-pip", str(target)], check=True)
    script = target / "bin" / binary
    script.write_text(f"#!{target}/bin/python\nimport sys\nsys.exit(0)\n", encoding="utf-8")
    script.chmod(0o755)
    return target


def break_venv(target: Path) -> None:
    dead = target / "bin" / "python-dead-keg"
    for name in os.listdir(target / "bin"):
        link = target / "bin" / name
        if name.startswith("python") and link.is_symlink():
            link.unlink()
            link.symlink_to(dead)


class FakeResult:
    def __init__(self, rc=0, stdout="", stderr=""):
        self.returncode, self.stdout, self.stderr = rc, stdout, stderr


class FakeRunner:
    """Records commands; per-command scripted results via a handler."""
    def __init__(self, handler=None):
        self.calls = []
        self.kwcalls = []  # 0.87.0 QC: kwargs (cwd/timeout) recorded so cwd is assertable
        self.handler = handler or (lambda cmd: FakeResult(0, "ok"))

    def __call__(self, cmd, **kwargs):
        self.calls.append(list(cmd))
        self.kwcalls.append(dict(kwargs))
        return self.handler(cmd)


class CudaRegistryTest(unittest.TestCase):
    def test_thirteen_managers_registered_including_five_cuda(self):
        names = managers.list_managers()
        self.assertEqual(len(names), 13, names)
        for n in ("cuda-vllm", "cuda-llama-cpp", "cuda-exllamav2", "cuda-sglang", "cuda-extensa"):
            self.assertIn(n, names)


class CudaManagerTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        base = Path(self.tmp.name)
        self.home = base / "home"
        self.state = base / "state"
        self.live = base / "live"
        self.home.mkdir()
        self.live.mkdir()
        (self.live / "config.local.sh").write_text(
            '# live\nLA_CUDA_BIN="$HOME/.local/share/free-agents/cuda-backends/cuda-vllm-0.8.0/bin/vllm"\n',
            encoding="utf-8")
        os.environ["LA_USER_STATE_DIR"] = str(self.state)
        os.environ["LA_LIVE_CONFIG_DIR"] = str(self.live)
        self.addCleanup(os.environ.pop, "LA_USER_STATE_DIR", None)
        self.addCleanup(os.environ.pop, "LA_LIVE_CONFIG_DIR", None)
        self.root = self.state / "cuda-backends"
        make_venv(self.root, "cuda-vllm", "0.8.0", "vllm")
        self.mgr = managers.get_manager_instance("cuda-vllm", self.home)

    def tearDown(self):
        self.tmp.cleanup()

    def _fake_build(self, target: Path, version: str, index_url: str, runner) -> None:
        (target / "bin").mkdir(parents=True)
        script = target / "bin" / "vllm"
        script.write_text(f"#!{target}/bin/python\nimport sys\nsys.exit(0)\n")
        script.chmod(0o755)
        (target / "bin" / "python").symlink_to(Path(sys.executable))

    def test_install_builds_side_by_side_then_promote_writes_live_pin(self):
        self.mgr._build = self._fake_build
        self.mgr.gpu_smoke = lambda *a, **k: None
        self.mgr.validate_environment = lambda v: {"version": v}
        runner = FakeRunner()
        info = self.mgr.install_version("0.9.0", cuda_version="12.8", runner=runner)
        self.assertEqual(info.status, "complete")
        self.assertTrue((self.root / "cuda-vllm-0.9.0" / "bin" / "vllm").exists())
        self.assertTrue((self.root / "cuda-vllm-0.8.0").is_dir())  # side-by-side, not rmtree'd
        self.mgr.promote_pins("0.9.0")
        live_text = (self.live / "config.local.sh").read_text()
        self.assertIn("cuda-vllm-0.9.0", live_text)

    def test_failing_gpu_smoke_blocks_promote_and_leaves_pin_untouched(self):
        self.mgr._build = self._fake_build
        smoke = {"ok": True}
        def maybe_bad_smoke(target, runner=None):
            if not smoke["ok"]:
                raise ManagerError("GPU smoke failed: no CUDA device visible")
        self.mgr.gpu_smoke = maybe_bad_smoke
        runner = FakeRunner()
        self.mgr.install_version("0.9.0", cuda_version="12.8", runner=runner)  # smoke ok during install
        smoke["ok"] = False                                                        # ...but fails at promote
        with self.assertRaises(ManagerError):
            self.mgr.promote_pins("0.9.0")
        live_text = (self.live / "config.local.sh").read_text()
        self.assertIn("cuda-vllm-0.8.0", live_text)
        self.assertNotIn("0.9.0", live_text)

    def test_dead_venv_is_broken_not_complete(self):
        break_venv(self.root / "cuda-vllm-0.8.0")
        rows = dict((v, s) for v, _p, s in self.mgr.installed_versions())
        self.assertEqual(rows.get("0.8.0"), "broken")

    def test_legacy_unversioned_dir_is_listed_as_legacy(self):
        legacy = self.root / "cuda-vllm"
        (legacy / "bin").mkdir(parents=True)
        rows = dict((v, s) for v, _p, s in self.mgr.installed_versions())
        self.assertIn("legacy", rows)

    def test_cuda_version_override_malformed_aborts_naming_it(self):
        with self.assertRaises(ManagerError) as ctx:
            self.mgr.detect_cuda("12", runner=FakeRunner())
        self.assertIn("--cuda-version", str(ctx.exception))

    def test_cuda_override_and_nvcc_detection(self):
        self.assertEqual(self.mgr.detect_cuda("12.8", runner=FakeRunner()), "12.8")
        runner = FakeRunner(lambda cmd: FakeResult(0, "Cuda compilation tools, release 12.6, V12.6.85"))
        self.assertEqual(self.mgr.detect_cuda(None, runner=runner), "12.6")

    def test_pytorch_index_maps_and_falls_back(self):
        self.assertTrue(self.mgr.pytorch_index("12.8").endswith("/cu128"))
        self.assertTrue(self.mgr.pytorch_index("12.3").endswith("/cu121"))  # nearest lower 12.x
        self.assertTrue(self.mgr.pytorch_index("99.9").endswith("/cu121"))  # unknown -> safe default

    def test_sglang_refuses_source_build_of_flashinfer(self):
        sgl = managers.get_manager_instance("cuda-sglang", self.home)
        cmds = []
        def handler(cmd):
            cmds.append(list(cmd))
            return FakeResult(1, "", "Could not find a version that satisfies flashinfer-python")
        with self.assertRaises(ManagerError) as ctx:
            sgl._build(self.root / "cuda-sglang-1.0.0", "1.0.0", "https://download.pytorch.org/whl/cu128",
                       FakeRunner(handler))
        flat = " ".join(" ".join(c) for c in cmds)
        self.assertIn("--only-binary flashinfer-python", flat.replace("--only-binary", "--only-binary"))
        self.assertIn("flashinfer", str(ctx.exception).lower())
        self.assertFalse((self.root / "cuda-sglang-1.0.0").exists())  # cleaned up


class CudaExtensaTest(unittest.TestCase):
    """Plan Task 4: the fifth CUDA manager — extensa (github.com/dialectmaterial/extensa),
    a C++20 source build: configure.py --models=qwen4_moe + ninja, compiled for ONE model
    family. Promote is gated by upstream's extensa-test binary, NOT the torch smoke (extensa
    is not a torch package). No CUDA hardware here: every runner is stubbed."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        base = Path(self.tmp.name)
        self.home = base / "home"
        self.state = base / "state"
        self.live = base / "live"
        self.home.mkdir()
        self.live.mkdir()
        (self.live / "config.local.sh").write_text("# live\n", encoding="utf-8")
        os.environ["LA_USER_STATE_DIR"] = str(self.state)
        os.environ["LA_LIVE_CONFIG_DIR"] = str(self.live)
        self.addCleanup(os.environ.pop, "LA_USER_STATE_DIR", None)
        self.addCleanup(os.environ.pop, "LA_LIVE_CONFIG_DIR", None)
        self.root = self.state / "cuda-backends"
        # A fake CUDA toolkit (the build now requires one): bin/nvcc + include/cuda_runtime.h.
        self.toolkit = base / "cuda-13.0"
        (self.toolkit / "bin").mkdir(parents=True)
        (self.toolkit / "include").mkdir()
        (self.toolkit / "bin" / "nvcc").write_text("", encoding="utf-8")
        (self.toolkit / "include" / "cuda_runtime.h").write_text("", encoding="utf-8")
        env = mock.patch.dict(os.environ, {"CUDA_HOME": str(self.toolkit)})
        env.start()
        self.addCleanup(env.stop)
        os.environ.pop("CUDA_PATH", None)
        try:
            self.mgr = managers.get_manager_instance("cuda-extensa", self.home)
        except Exception as exc:
            self.fail(f"cuda-extensa manager not registered (Task 4 unimplemented?): {exc}")

    def tearDown(self):
        self.tmp.cleanup()

    def _linux(self):
        # The build path is Linux-only; these tests patch the platform system the guard
        # reads (platform.system, not sys.platform) so the build logic is exercised on
        # this darwin host. The refusal test below runs UNPATCHED.
        return mock.patch("managers._cuda.platform.system", return_value="Linux")

    def test_registered_as_cuda_extensa(self):
        self.assertIn("cuda-extensa", managers.list_managers())

    def test_default_version_pin(self):
        # 0.87.0 mutation drill found DEFAULT_VERSION unguarded: the "drop the tag pin"
        # mutation stayed green. House pattern (test_litellm_manager.py:87) pins it directly.
        self.assertEqual(self.mgr.DEFAULT_VERSION, "0.7.0")

    def test_missing_prereqs_raise_before_clone(self):
        def no_tools(cmd, **kw):
            if cmd[0] == "nvcc":
                return FakeResult(0, "release 13.0", "")  # CUDA detection passes
            return FakeResult(1, "", "not found")
        runner = FakeRunner(no_tools)
        with self._linux():
            with self.assertRaises(ManagerError) as cm:
                self.mgr.install_version("0.7.0", runner=runner)
        msg = str(cm.exception)
        for name in ("ninja-build", "libpcre2-dev", "liburing-dev", "g++"):
            self.assertIn(name, msg)
        self.assertFalse(any(c[0] == "git" for c in runner.calls),
                         "cloned before the prerequisite check")
        self.assertFalse((self.root / "cuda-extensa-0.7.0").exists())

    def test_a_non_executable_ninja_on_path_reads_as_missing_not_a_crash(self):
        """WSL2 dogfood 2026-12-29: WSL appends the Windows PATH, a non-executable `ninja` there made
        the probe raise PermissionError (EACCES) and the whole install crashed with a traceback."""
        def eacces(cmd, **kw):
            if cmd[0] == "nvcc":
                return FakeResult(0, "release 13.0", "")
            if cmd[0] == "ninja":
                raise PermissionError(13, "Permission denied", "ninja")
            return FakeResult(0, "ok", "")
        self.mgr._uv_path = lambda: None  # no uv: ninja cannot be installed for the user
        runner = FakeRunner(eacces)
        with self._linux():
            with self.assertRaises(ManagerError) as cm:
                self.mgr.install_version("0.7.0", runner=runner)
        self.assertIn("ninja-build", str(cm.exception))

    def test_a_missing_ninja_is_installed_for_the_user_with_uv(self):
        """No sudo needed: ninja ships as a Python wheel, `uv tool install ninja` puts it in ~/.local/bin."""
        state = {"installed": False}

        def tools(cmd, **kw):
            if cmd[0] == "nvcc":
                return FakeResult(0, "release 13.0", "")
            if cmd[0] == "/fake/uv":
                state["installed"] = True
                return FakeResult(0, "", "")
            if cmd[0] == "ninja" and cmd[1:] == ["--version"]:
                return FakeResult(0 if state["installed"] else 1, "", "")
            if cmd[0] == "git":
                raise ManagerError("stop after the prerequisite check")
            return FakeResult(0, "ok", "")
        self.mgr._uv_path = lambda: "/fake/uv"
        runner = FakeRunner(tools)
        with self._linux():
            with self.assertRaises(ManagerError) as cm:
                self.mgr.install_version("0.7.0", runner=runner)
        self.assertIn("stop after the prerequisite check", str(cm.exception))
        self.assertIn(["/fake/uv", "tool", "install", "ninja"], [list(c) for c in runner.calls])

    def test_a_failed_ninja_build_shows_its_real_error_and_keeps_a_log(self):
        """WSL2 dogfood 2026-12-30: "extensa ninja build failed:" with NOTHING after it. ninja prints
        compiler errors on STDOUT; the message showed only stderr. Now: the tail of both, and the
        full output saved to a build log named in the message."""
        def build_fails(cmd, **kw):
            if cmd[0] == "git" and cmd[1] == "rev-parse":
                return FakeResult(0, self.mgr.TAG_COMMITS["0.7.0"] + "\n", "")
            if cmd[0] == "nvcc":
                return FakeResult(0, "release 13.0", "")
            if cmd[0] == "ninja" and "-C" in cmd:
                return FakeResult(1, "[1/40] nvcc foo.cu\nFAILED: foo.o\nerror: CUDA-ERROR-XYZ unsupported gpu\n", "")
            return FakeResult(0, "ok", "")
        runner = FakeRunner(build_fails)
        with self._linux():
            with self.assertRaises(ManagerError) as cm:
                self.mgr.install_version("0.7.0", runner=runner)
        msg = str(cm.exception)
        self.assertIn("CUDA-ERROR-XYZ", msg)
        logs = list(self.root.glob("cuda-extensa-0.7.0*build*.log"))
        self.assertTrue(logs, f"no build log next to the backend: {list(self.root.iterdir())}")
        self.assertIn("CUDA-ERROR-XYZ", logs[0].read_text())
        self.assertIn(str(logs[0]), msg)

    def test_a_failed_ninja_build_shows_the_failed_block_not_just_the_tail(self):
        """WSL2 dogfood 2026-12-30 (0.105.53): ninja runs jobs in parallel, so after the FAILED:
        block the other jobs keep printing [n/60] lines — a last-15-lines tail showed only those."""
        progress = "".join(f"[{i}/60] CXX build/obj/src/x{i}.cpp.o\n" for i in range(6, 26))
        out = ("[1/60] CXX a.o\n[2/60] CXX b.o\nFAILED: build/obj/src/ops/kern.cu.o\n"
               "nvcc -c kern.cu\nkern.cu(12): error: COMPILER-ERROR-ABC identifier undefined\n"
               + progress + "ninja: build stopped: subcommand failed.\n")
        def build_fails(cmd, **kw):
            if cmd[0] == "git" and cmd[1] == "rev-parse":
                return FakeResult(0, self.mgr.TAG_COMMITS["0.7.0"] + "\n", "")
            if cmd[0] == "nvcc":
                return FakeResult(0, "release 13.0", "")
            if cmd[0] == "ninja" and "-C" in cmd:
                return FakeResult(1, out, "")
            return FakeResult(0, "ok", "")
        with self._linux():
            with self.assertRaises(ManagerError) as cm:
                self.mgr.install_version("0.7.0", runner=FakeRunner(build_fails))
        msg = str(cm.exception)
        self.assertIn("FAILED: build/obj/src/ops/kern.cu.o", msg)
        self.assertIn("COMPILER-ERROR-ABC", msg)
        self.assertIn("ninja: build stopped", msg)
        self.assertNotIn("[15/60]", msg)  # progress noise from parallel jobs is dropped

    def _toolkit_runner(self, calls):
        def run(cmd, **kw):
            calls.append(cmd)
            if cmd[0] == "git" and cmd[1] == "rev-parse":
                return FakeResult(0, self.mgr.TAG_COMMITS["0.7.0"] + "\n", "")
            if cmd[0] == "git":
                src = Path(cmd[-1])
                (src / "build").mkdir(parents=True, exist_ok=True)
                for name in ("extensa", "extensa-test"):
                    (src / "build" / name).write_text("", encoding="utf-8")
                return FakeResult(0, "", "")
            return FakeResult(0, "release 13.0", "")
        return run

    def test_configure_gets_the_found_cuda_toolkit_path(self):
        """WSL2 dogfood 2026-12-30: configure.py silently fell back to /opt/cuda (an Arch path) and
        g++ died on cuda_runtime.h. The installer finds the toolkit and passes --cuda-path."""
        calls = []
        self.mgr.gpu_smoke = lambda *a, **k: None
        with self._linux():
            self.mgr.install_version("0.7.0", runner=FakeRunner(self._toolkit_runner(calls)))
        configure = next(c for c in calls if any("configure.py" in a for a in c))
        self.assertIn(f"--cuda-path={self.toolkit}", configure)

    def test_no_cuda_toolkit_fails_before_cloning_with_an_install_hint(self):
        """nvidia-smi (the WSL driver) is not a toolkit: without cuda_runtime.h, stop early."""
        (self.toolkit / "include" / "cuda_runtime.h").unlink()
        calls = []
        with self._linux(), mock.patch.object(type(self.mgr), "CUDA_ROOT_CANDIDATES", ()), \
                mock.patch("managers._cuda.shutil.which", return_value=None):
            with self.assertRaises(ManagerError) as cm:
                self.mgr.install_version("0.7.0", runner=FakeRunner(self._toolkit_runner(calls)))
        msg = str(cm.exception)
        self.assertIn("CUDA toolkit", msg)
        self.assertIn("CUDA_HOME", msg)
        self.assertFalse([c for c in calls if c[0] == "git"], "cloned despite no toolkit")

    def test_build_argv_pins_tag_and_models_flag(self):
        def recorder(cmd, **kw):
            if cmd[0] == "git" and cmd[1] == "rev-parse":
                return FakeResult(0, self.mgr.TAG_COMMITS["0.7.0"] + "\n", "")
            if cmd[0] == "git":
                src = Path(cmd[-1])
                (src / "build").mkdir(parents=True, exist_ok=True)
                for name in ("extensa", "extensa-test"):  # upstream's ninja builds both
                    (src / "build" / name).write_text("#!/bin/sh\nexit 0\n", encoding="utf-8")
                return FakeResult(0, "", "")
            if cmd[0] == "nvcc":
                return FakeResult(0, "release 13.0", "")
            return FakeResult(0, "ok", "")
        runner = FakeRunner(recorder)
        self.mgr.gpu_smoke = lambda *a, **k: None
        with self._linux():
            info = self.mgr.install_version("0.7.0", runner=runner)
        self.assertEqual(info.status, "complete")
        git_call = next(c for c in runner.calls if c[0] == "git")
        self.assertIn("--branch", git_call)
        self.assertEqual(git_call[git_call.index("--branch") + 1], "v0.7.0")
        self.assertIn("https://github.com/dialectmaterial/extensa.git", git_call)
        self.assertIn("--depth", git_call)  # shallow, like every source build here
        configure = next(c for c in runner.calls if any("configure.py" in a for a in c))
        self.assertIn("--models=qwen4_moe", configure)
        self.assertTrue(any(c[0] == "ninja" for c in runner.calls))
        self.assertTrue((self.root / "cuda-extensa-0.7.0" / "bin" / "extensa").exists())
        # The promote gate (gpu_smoke) runs bin/extensa-test — it must be staged too (QC 0.87.0).
        self.assertTrue((self.root / "cuda-extensa-0.7.0" / "bin" / "extensa-test").exists())

    def test_gpu_smoke_runs_extensa_test_not_torch(self):
        target = self.root / "cuda-extensa-0.7.0"
        (target / "bin").mkdir(parents=True)
        (target / "bin" / "extensa-test").write_text("#!/bin/sh\nexit 0\n", encoding="utf-8")
        runner = FakeRunner()
        self.mgr.gpu_smoke(target, runner)
        argv = " ".join(runner.calls[0])
        self.assertIn("extensa-test", argv)
        self.assertNotIn("torch", argv)

    def test_refuses_on_non_linux(self):
        if sys.platform == "linux":
            self.skipTest("refusal is only observable on a non-Linux host")
        with self.assertRaises(ManagerError) as cm:
            self.mgr.install_version("0.7.0", runner=FakeRunner())
        self.assertIn("Linux", str(cm.exception))

    def test_dry_run_plans_on_non_linux(self):
        # A dry run plans and builds nothing, so it must answer on the user's Mac too —
        # only a REAL build is Linux/WSL2-only. (install-backend.sh --dry-run verifies this.)
        info = self.mgr.install_version("0.7.0", dry_run=True, runner=FakeRunner())
        self.assertEqual(info.status, "dry_run")

    def _keys_dir(self) -> Path:
        # Never the real ~/.api_keys: every key test points LA_API_KEYS_DIR at the tmp tree.
        keys = Path(self.tmp.name) / "api_keys"
        os.environ["LA_API_KEYS_DIR"] = str(keys)
        self.addCleanup(os.environ.pop, "LA_API_KEYS_DIR", None)
        return keys

    def _install_stubbed(self, **kw):
        self.mgr._build = lambda *a, **k: None
        self.mgr.gpu_smoke = lambda *a, **k: None
        with self._linux():
            return self.mgr.install_version("0.7.0", cuda_version="12.8", runner=FakeRunner(), **kw)

    def test_install_creates_the_routing_credential_remote_keys_accepts(self):
        # Extensa is routed as a remote provider: dispatch reports "no key" until
        # ~/.api_keys/extensa exists. The install must leave one the REAL reader accepts.
        keys = self._keys_dir()
        self._install_stubbed()
        cred = keys / "extensa"
        self.assertTrue(cred.is_file() and not cred.is_symlink())
        self.assertEqual(cred.stat().st_mode & 0o777, 0o600)
        self.assertTrue(cred.read_text(encoding="utf-8").strip())
        proc = subprocess.run([str(ROOT / "bin" / "remote-keys.sh"), "--check", "extensa"],
                              capture_output=True, text=True, timeout=30,
                              env={**os.environ, "LA_API_KEYS_DIR": str(keys)})
        self.assertEqual(proc.returncode, 0, proc.stderr)

    def test_install_never_overwrites_an_existing_credential(self):
        keys = self._keys_dir()
        keys.mkdir(mode=0o700)
        (keys / "extensa").write_text("users-own-key\n", encoding="utf-8")
        self._install_stubbed()
        self.assertEqual((keys / "extensa").read_text(encoding="utf-8"), "users-own-key\n")

    def test_dry_run_writes_no_credential(self):
        keys = self._keys_dir()
        self.mgr.install_version("0.7.0", dry_run=True, runner=FakeRunner())
        self.assertFalse((keys / "extensa").exists())

    def test_installer_route_dry_runs_end_to_end(self):
        # The installer's legacy name (vllm-cuda) must survive the wrapper's alias map and
        # reach the manager as a clean dry run — the route install-backend.sh uses (Task 4
        # Step 4 verifies it by running; this pins the contract it depends on).
        proc = subprocess.run(
            [sys.executable, str(ROOT / "install" / "manage-cuda-backend.py"),
             "install", "vllm-cuda", "0.7.0", "--dry-run"],
            capture_output=True, text=True, timeout=180)
        self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
        self.assertIn("dry_run", proc.stdout + proc.stderr)

    def test_configure_runs_in_the_clone_dir(self):
        # 0.87.0 QC: nothing asserted the configure.py call's cwd — dropping it left the
        # suite green while a real build would run configure.py in the wrong directory.
        def recorder(cmd, **kw):
            if cmd[0] == "git" and cmd[1] == "rev-parse":
                return FakeResult(0, self.mgr.TAG_COMMITS["0.7.0"] + "\n", "")
            if cmd[0] == "git":
                src = Path(cmd[-1])
                (src / "build").mkdir(parents=True, exist_ok=True)
                for name in ("extensa", "extensa-test"):  # upstream's ninja builds both
                    (src / "build" / name).write_text("#!/bin/sh\nexit 0\n", encoding="utf-8")
                return FakeResult(0, "", "")
            if cmd[0] == "nvcc":
                return FakeResult(0, "release 13.0", "")
            return FakeResult(0, "ok", "")
        runner = FakeRunner(recorder)
        self.mgr.gpu_smoke = lambda *a, **k: None
        with self._linux():
            self.mgr.install_version("0.7.0", runner=runner)
        i_cfg = next(i for i, c in enumerate(runner.calls) if "configure.py" in c)
        i_git = next(i for i, c in enumerate(runner.calls) if c[0] == "git")
        clone_dir = Path(runner.calls[i_git][-1])
        self.assertEqual(runner.kwcalls[i_cfg].get("cwd"), str(clone_dir))

    def test_extensa_gpu_smoke_failure_raises(self):
        # 0.87.0 QC: gpu_smoke ignoring the returncode left the suite green — a failing
        # extensa-test must raise, never read as a pass.
        target = self.root / "cuda-extensa-0.7.0"
        (target / "bin").mkdir(parents=True)
        (target / "bin" / "extensa-test").write_text("#!/bin/sh\nexit 1\n", encoding="utf-8")
        runner = FakeRunner(lambda cmd: FakeResult(1, "", "segfault in draft pass"))
        with self.assertRaises(ManagerError) as cm:
            self.mgr.gpu_smoke(target, runner)
        self.assertIn("extensa-test", str(cm.exception))

    def test_extensa_failing_smoke_blocks_promote_and_leaves_pin_untouched(self):
        # The vllm promote-gate shape, replicated for the fifth CUDA manager (QC 0.87.0):
        # smoke ok during install, failing at promote -> ManagerError, live pin untouched.
        self.mgr._build = lambda *a, **k: None
        self.mgr.validate_environment = lambda v: {"version": v}
        smoke = {"ok": True}
        def maybe_bad_smoke(target, runner=None):
            if not smoke["ok"]:
                raise ManagerError("GPU smoke failed: no CUDA device visible")
        self.mgr.gpu_smoke = maybe_bad_smoke
        with self._linux():
            self.mgr.install_version("0.7.0", cuda_version="12.8", runner=FakeRunner())
        smoke["ok"] = False
        with self.assertRaises(ManagerError):
            self.mgr.promote_pins("0.7.0")
        live_text = (self.live / "config.local.sh").read_text()
        self.assertNotIn("cuda-extensa-0.7.0", live_text)

    def test_get_available_versions_strips_v_prefix(self):
        # 0.87.0 QC: the v-strip + tag filter had no test — the base's version_key sort
        # would crash on raw "v0.7.0" tags, so this contract is load-bearing.
        with mock.patch("managers._cuda._fetch_json",
                        return_value=[{"name": "v0.7.0"}, {"name": "v0.5.0"},
                                      {"name": "not-a-tag"}, {"name": "v0.6.0"}]):
            self.assertEqual(self.mgr.get_available_versions(), ["0.7.0", "0.6.0", "0.5.0"])

    def test_clone_head_must_match_the_pinned_commit(self):
        # Review finding F7 (0.93.1): upstream tags are movable — a moved v0.7.0 would
        # silently change the binary users run. The clone's HEAD is verified against the
        # pinned commit; a mismatch refuses and cleans up.
        def recorder(cmd, **kw):
            if cmd[0] == "git" and cmd[1] == "clone":
                src = Path(cmd[-1])
                (src / "build").mkdir(parents=True, exist_ok=True)
                for name in ("extensa", "extensa-test"):
                    (src / "build" / name).write_text("#!/bin/sh\nexit 0\n", encoding="utf-8")
                return FakeResult(0, "", "")
            if cmd[0] == "git" and cmd[1] == "rev-parse":
                return FakeResult(0, "0000000000000000000000000000000000000000\n", "")
            if cmd[0] == "nvcc":
                return FakeResult(0, "release 13.0", "")
            return FakeResult(0, "ok", "")
        runner = FakeRunner(recorder)
        self.mgr.gpu_smoke = lambda *a, **k: None
        with self._linux():
            with self.assertRaises(ManagerError) as cm:
                self.mgr.install_version("0.7.0", runner=runner)
        msg = str(cm.exception)
        self.assertIn("92f6e3e16e8af6758cc07abcc4ee8c4be9af86ac", msg)
        self.assertIn("moved", msg)
        self.assertFalse((self.root / "cuda-extensa-0.7.0").exists())


if __name__ == "__main__":
    unittest.main()
