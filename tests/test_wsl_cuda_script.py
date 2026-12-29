"""install/setup-wsl-cuda.ps1 — the Task 7 Windows bootstrap (review findings F1-F4 + F8).

Behavioural tests run the REAL script under PowerShell with fake `wsl` / `nvidia-smi` shims on
PATH that log every call, so what the script would send to WSL is asserted, not read off the
source. They need pwsh: found via FA_PWSH (set-but-invalid FAILS loudly), then PATH, then the
user-level install at ~/.local/share/powershell-*/pwsh; absent -> those tests skip. The
source-text tests always run. No Windows host is involved: these prove the script's logic, not
that WSL/CUDA install on a real laptop (that is Task 7).
"""

from __future__ import annotations

import glob
import os
import re
import shutil
import stat
import subprocess
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
PS1 = ROOT / "install" / "setup-wsl-cuda.ps1"
SRC = PS1.read_text(encoding="utf-8")
BASE = "https://developer.download.nvidia.com/compute/cuda/repos/wsl-ubuntu"


def _find_pwsh() -> str | None:
    override = os.environ.get("FA_PWSH")
    if override:
        if not (os.path.isfile(override) and os.access(override, os.X_OK)):
            raise AssertionError(f"FA_PWSH is set but not an executable file: {override}")
        return override
    found = shutil.which("pwsh")
    if found:
        return found
    local = sorted(glob.glob(os.path.expanduser("~/.local/share/powershell-*/pwsh")))
    return local[-1] if local else None


PWSH = _find_pwsh()

SHIM_WSL = r"""#!/bin/bash
# fake wsl: log every call, answer only the probes the script makes
{ printf 'wsl'; for a in "$@"; do printf ' [%s]' "$a"; done; printf '\n'; } >> "${SHIM_LOG:?}"
case "$1" in
  --status) exit "${SHIM_WSL_STATUS:-0}" ;;
  -l) echo Ubuntu; exit 0 ;;
  --install) exit 0 ;;
esac
cmd="${@: -1}"
case "$cmd" in
  *"command -v nvcc"*)
    # the script resolves nvcc by PATH or the toolkit's standard location; SHIM_HAS_NVCC=yes|no
    # forces the answer, auto models "installed but off the non-login PATH" via SHIM_CUDA_PATH
    case "${SHIM_HAS_NVCC:-auto}" in
      yes) echo /usr/bin/nvcc ;;
      no) : ;;
      auto) if [ "${SHIM_CUDA_PATH:-no}" = "yes" ] && [[ "$cmd" == *"/usr/local/cuda"* ]]; then
              echo /usr/local/cuda/bin/nvcc
            fi ;;
    esac ;;
  *"/etc/os-release"*) printf '%s' "${SHIM_DISTRO:-ubuntu}" ;;
  *"uname -r"*) echo "${SHIM_KERNEL:-5.15.167.4-microsoft-standard-WSL2}" ;;
  *"nvcc --version"*) echo "Cuda compilation tools, release 13.0, V13.0.48" ;;
  *"&& printf"*) echo "ninja-build g++ pkg-config liburing-dev libpcre2-dev git" ;;  # receipt: present
  *"dpkg -s"*) printf '%s' "${SHIM_MISSING:-}" ;;                                   # probe: missing
  *) exit "${SHIM_APT_EXIT:-0}" ;;
esac
"""
SHIM_SMI = ('#!/bin/bash\necho "NVIDIA GeForce RTX 5070 Laptop GPU, ${SHIM_DRIVER:-590.10}"\n'
            '[ -n "${SHIM_DRIVER2:-}" ] && echo "NVIDIA GeForce RTX 4060 Laptop, ${SHIM_DRIVER2}"\n'
            'exit 0\n')


def run_ps1(*args: str, **env: str):
    """Run the script under pwsh with shims first on PATH -> (CompletedProcess, [wsl call lines])."""
    assert PWSH
    with tempfile.TemporaryDirectory() as d:
        shim = Path(d) / "bin"
        shim.mkdir()
        for name, body in (("wsl", SHIM_WSL), ("wsl.exe", SHIM_WSL),
                           ("nvidia-smi", SHIM_SMI), ("nvidia-smi.exe", SHIM_SMI)):
            f = shim / name
            f.write_text(body)
            f.chmod(f.stat().st_mode | stat.S_IXUSR)
        log = Path(d) / "wsl.log"
        log.touch()
        e = {**os.environ, "OS": "Windows_NT", "PATH": f"{shim}{os.pathsep}{os.environ['PATH']}",
             "SHIM_LOG": str(log), **env}
        r = subprocess.run([PWSH, "-NoProfile", "-NonInteractive", "-File", str(PS1), *args],
                           capture_output=True, text=True, env=e, timeout=120)
        return r, log.read_text().splitlines()


def out(r: subprocess.CompletedProcess) -> str:
    return (r.stdout or "") + (r.stderr or "")


class SourceText(unittest.TestCase):
    """Always run (no pwsh needed)."""

    def test_default_toolkit_is_13_x_for_blackwell_f1(self) -> None:
        m = re.search(r'\[string\]\$CudaPackage\s*=\s*"(cuda-toolkit-[0-9]+-[0-9]+)"', SRC)
        assert m is not None, "-CudaPackage default not found"
        self.assertTrue(m.group(1).startswith("cuda-toolkit-13-"), m.group(1))

    def test_no_invoke_expression_f4(self) -> None:
        self.assertNotRegex(SRC, r"(?i)\bInvoke-Expression\b|\biex\b")

    def test_cuda_package_is_validated_at_the_parameter_f4(self) -> None:
        self.assertRegex(SRC, r"\[ValidatePattern\([^)]*\)\]\s*\[string\]\$CudaPackage")

    def test_nvidia_repo_urls_are_the_real_ones_f8(self) -> None:
        self.assertIn(f"{BASE}/x86_64/cuda-keyring_1.1-1_all.deb", SRC)
        self.assertNotIn(f"{BASE}/keyring", SRC)        # answers 301, not a key file
        self.assertNotIn(f"{BASE} .", SRC)              # flat-repo root: no index there (404)


@unittest.skipUnless(PWSH, "pwsh not found (set FA_PWSH or install PowerShell user-level)")
class Behaviour(unittest.TestCase):
    def test_help_exits_0_and_touches_nothing(self) -> None:
        r, calls = run_ps1("-Help")
        self.assertEqual(r.returncode, 0, out(r))
        self.assertIn("setup-wsl-cuda", out(r))
        self.assertEqual(calls, [])

    def test_dry_run_plans_the_13_x_toolkit_and_the_real_urls(self) -> None:
        r, calls = run_ps1("-DryRun", SHIM_HAS_NVCC="no", SHIM_DRIVER="590.10")
        self.assertEqual(r.returncode, 0, out(r))
        o = out(r)
        self.assertIn("cuda-toolkit-13-0", o)
        self.assertNotIn("cuda-toolkit-12-8", o)
        self.assertIn(f"{BASE}/x86_64/cuda-keyring_1.1-1_all.deb", o)
        self.assertNotIn(f"{BASE}/keyring", o)
        self.assertFalse([c for c in calls if "apt-get" in c or "dpkg -i" in c],
                         f"a dry run must not install anything: {calls}")

    # ---- F2: driver gate -------------------------------------------------------------
    def test_old_driver_blocks_before_any_install_f2(self) -> None:
        r, calls = run_ps1(SHIM_DRIVER="572.16", SHIM_HAS_NVCC="no")
        self.assertEqual(r.returncode, 1, out(r))
        self.assertIn("580", out(r))
        self.assertIn("nvidia.com/drivers", out(r))
        self.assertFalse([c for c in calls if "apt-get" in c or "wget" in c],
                         f"gate must precede every mutation: {calls}")

    def test_driver_exactly_at_the_floor_passes_f2(self) -> None:
        r, _ = run_ps1("-DryRun", SHIM_DRIVER="580.00", SHIM_HAS_NVCC="no")
        self.assertEqual(r.returncode, 0, out(r))

    def test_unparsable_driver_is_a_failure_not_a_pass_f2(self) -> None:
        r, _ = run_ps1("-DryRun", SHIM_DRIVER="garbage", SHIM_HAS_NVCC="no")
        self.assertEqual(r.returncode, 1, out(r))

    def test_floor_follows_the_toolkit_12_8_needs_570_f2(self) -> None:
        r, _ = run_ps1("-DryRun", "-CudaPackage", "cuda-toolkit-12-8", SHIM_DRIVER="572.16",
                       SHIM_HAS_NVCC="no")
        self.assertEqual(r.returncode, 0, out(r))
        r2, _ = run_ps1("-DryRun", "-CudaPackage", "cuda-toolkit-12-8", SHIM_DRIVER="560.00",
                        SHIM_HAS_NVCC="no")
        self.assertEqual(r2.returncode, 1, out(r2))

    def test_multi_gpu_first_line_decides_the_floor_f2(self) -> None:
        # review finding 5: [0]->[-1] must not stay green — the FIRST GPU line decides
        r, _ = run_ps1("-DryRun", SHIM_DRIVER="590.10", SHIM_DRIVER2="400.00", SHIM_HAS_NVCC="no")
        self.assertEqual(r.returncode, 0, out(r))
        r2, _ = run_ps1("-DryRun", SHIM_DRIVER="400.00", SHIM_DRIVER2="590.10", SHIM_HAS_NVCC="no")
        self.assertEqual(r2.returncode, 1, out(r2))

    # ---- F6: Ubuntu + WSL2 gate (the CUDA repo this script adds is wsl-ubuntu-only) ----
    def test_non_ubuntu_distro_refuses_f6(self) -> None:
        r, calls = run_ps1("-DryRun", SHIM_DISTRO="debian", SHIM_HAS_NVCC="no")
        self.assertEqual(r.returncode, 1, out(r))
        self.assertIn("Ubuntu", out(r))
        self.assertFalse([c for c in calls if "apt-get" in c],
                         f"the gate must precede every mutation: {calls}")

    def test_wsl1_kernel_refuses_f6(self) -> None:
        r, _ = run_ps1("-DryRun", SHIM_KERNEL="4.4.0-19041-Microsoft", SHIM_HAS_NVCC="no")
        self.assertEqual(r.returncode, 1, out(r))
        self.assertIn("WSL2", out(r))

    def test_ubuntu_wsl2_flows_through_f6(self) -> None:
        r, _ = run_ps1("-DryRun", SHIM_HAS_NVCC="no")
        self.assertEqual(r.returncode, 0, out(r))

    def test_no_wsl_with_an_old_driver_is_refused_before_the_wsl_install_f2(self) -> None:
        # review finding 1: the driver gate must precede the wsl --install mutation
        r, calls = run_ps1(SHIM_WSL_STATUS="1", SHIM_DRIVER="572.16", SHIM_HAS_NVCC="no")
        self.assertEqual(r.returncode, 1, out(r))
        self.assertIn("580", out(r))
        self.assertEqual(calls, [], f"driver gate must precede every wsl call: {calls}")

    # ---- F3: dry run -----------------------------------------------------------------
    def test_dry_run_with_wsl_missing_plans_the_install_and_exits_0_f3(self) -> None:
        r, calls = run_ps1("-DryRun", SHIM_WSL_STATUS="1")
        self.assertEqual(r.returncode, 0, out(r))
        self.assertIn("[DRY-RUN] would run: wsl --install", out(r))
        self.assertFalse([c for c in calls if "--install" in c], f"dry run installed WSL: {calls}")

    def test_missing_prerequisites_install_as_root_in_one_chained_call(self) -> None:
        # review findings 4+6: the branch was dead in the suite, and update must not be
        # maskable by a semicolon — one root bash -c chains apt-get update && install
        r, calls = run_ps1(SHIM_HAS_NVCC="yes", SHIM_MISSING="liburing-dev", SHIM_DRIVER="590.10")
        self.assertEqual(r.returncode, 0, out(r))
        inst = [c for c in calls if "apt-get install" in c and "liburing-dev" in c]
        self.assertEqual(len(inst), 1, f"expected exactly one install call: {calls}")
        self.assertIn("[-u] [root]", inst[0], inst)
        self.assertIn("apt-get update &&", inst[0], inst)
        self.assertIn("apt-get install -y liburing-dev", inst[0], inst)

    # ---- F5: nvcc off the non-login PATH ---------------------------------------------
    def test_toolkit_at_the_standard_path_is_not_reinstalled_f5(self) -> None:
        # F5: after an install nvcc lives at /usr/local/cuda*/bin/nvcc but is NOT on the
        # non-login PATH a bare `wsl -- bash -c` gets — the probe must find it there, or
        # every re-run re-downloads the multi-GB toolkit and the receipt says MISSING
        r, calls = run_ps1(SHIM_HAS_NVCC="auto", SHIM_CUDA_PATH="yes", SHIM_DRIVER="590.10")
        self.assertEqual(r.returncode, 0, out(r))
        self.assertIn("CUDA toolkit already present inside WSL", out(r))
        self.assertIn("release 13.0", out(r))  # the version is resolved via the found path
        self.assertIn("/usr/local/cuda/bin", out(r))  # and the script says where it sits
        self.assertFalse([c for c in calls if "apt-get" in c or "wget" in c or "dpkg -i" in c],
                         f"re-ran the toolkit install: {calls}")

    # ---- F4: injection ---------------------------------------------------------------
    def test_hostile_cuda_package_never_reaches_wsl_f4(self) -> None:
        for bad in ("x; rm -rf /", "a b", "x'y", "$(id)", "-y", ""):
            with self.subTest(bad=bad):
                r, calls = run_ps1("-CudaPackage", bad, SHIM_HAS_NVCC="no")
                self.assertNotEqual(r.returncode, 0, out(r))
                self.assertEqual(calls, [], f"{bad!r} reached wsl: {calls}")

    # ---- the real run: what is actually sent to WSL, in order ---------------------------
    def test_real_run_sends_keyring_then_update_then_the_13_x_toolkit_f1_f8(self) -> None:
        r, calls = run_ps1(SHIM_HAS_NVCC="no", SHIM_DRIVER="590.10")
        self.assertEqual(r.returncode, 0, out(r))
        # mutating steps only — the read-only probes (command -v nvcc, dpkg -s, nvcc --version) run unprivileged
        steps = [c for c in calls if any(k in c for k in ("apt-get", "wget", "dpkg -i"))]
        joined = "\n".join(steps)
        i_key = joined.find("cuda-keyring_1.1-1_all.deb")
        i_dpkg = joined.find("dpkg -i")
        i_inst = joined.find("cuda-toolkit-13-0")
        self.assertTrue(0 <= i_key < i_dpkg < i_inst, joined)
        self.assertTrue(all("[-u] [root]" in c for c in steps), steps)  # every install step is root-in-WSL


if __name__ == "__main__":
    unittest.main()
