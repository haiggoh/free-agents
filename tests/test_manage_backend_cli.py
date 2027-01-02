#!/usr/bin/env python3
"""Tests for manage-backend.py CLI."""

import sys
import subprocess
from pathlib import Path

# Add install directory to path
sys.path.insert(0, str(Path(__file__).parent.parent / "install"))


def run_cli(*args):
    """Run manage-backend.py CLI and return (exit_code, stdout, stderr)."""
    cmd = [sys.executable, str(Path(__file__).parent.parent / "install" / "manage-backend.py")] + list(args)
    result = subprocess.run(cmd, capture_output=True, text=True)
    return result.returncode, result.stdout, result.stderr


def test_cli_help():
    """Test --help output."""
    exit_code, stdout, stderr = run_cli("--help")
    assert exit_code == 0
    # Help output includes the description in stdout
    assert "rapid-mlx" in stdout
    assert "vllm-mlx" in stdout
    assert "omlx" in stdout
    assert "llama-cpp" in stdout
    assert "litellm" in stdout


def test_cli_list_backends():
    """Test list command."""
    exit_code, stdout, stderr = run_cli("--backend", "rapid-mlx", "list")
    assert exit_code == 0


import os as _os
import pytest as _pytest

# These two call PyPI for real (measured 60 s and 180 s on a slow network). The suite is otherwise
# offline; set FA_NETWORK_TESTS=1 to run them.
_network = _pytest.mark.skipif(_os.environ.get("FA_NETWORK_TESTS") != "1",
                               reason="network test; set FA_NETWORK_TESTS=1")


@_network
def test_cli_releases():
    """Test releases command."""
    exit_code, stdout, stderr = run_cli("--backend", "rapid-mlx", "releases", "--limit", "5")
    assert exit_code == 0


@_network
def test_cli_check_updates():
    """Test check-updates command."""
    exit_code, stdout, stderr = run_cli("--backend", "rapid-mlx", "check-updates")
    # The command requires network, so it may fail with ManagerError but should not crash
    assert exit_code in (0, 2)


def test_cli_info():
    """Test info command requires version."""
    exit_code, stdout, stderr = run_cli("--backend", "rapid-mlx", "info")
    # info command requires a version argument
    assert exit_code == 2

    # Test with a version that doesn't exist (should fail gracefully)
    exit_code, stdout, stderr = run_cli("--backend", "rapid-mlx", "info", "0.15.3")
    # Should either succeed (if installed) or fail with ManagerError
    assert exit_code in (0, 2)


def test_cli_promote_defaults_repo_to_script_repository():
    """0.41.0 bug (user report: Rapid-MLX would not update in the backend manager): promote
    without --repo died with "Repository required for pin promotion" although --help promises
    "default: script repository" — nothing wired the default, get_manager_instance passed no
    repo and the install subparser had no --repo at all. The picker's install+promote (the
    only update route in the backend manager UI) therefore left pin_update "pending" forever
    and the launcher kept running the pinned old version. Dry-run reads the real pin surfaces
    of this repo and writes nothing."""
    exit_code, stdout, stderr = run_cli("--dry-run", "--backend", "rapid-mlx", "promote", "0.16.1")
    combined = stdout + stderr
    assert "Repository required for pin promotion" not in combined
    assert exit_code == 0, f"promote --dry-run failed: {stderr or stdout}"


# test_tracked_repo_clean_refuses_non_git_dir_with_remedy was retired in 0.49.0: promotion no
# longer writes the repo, so a non-checkout (the installed plugin copy) is SUPPORTED, not refused.
# Successor: tests/test_live_config_promotion.py::test_promote_works_on_a_copy_without_git.


if __name__ == "__main__":
    import pytest
    pytest.main([__file__, "-v"])

def test_install_without_version_and_without_tty_takes_latest_stable(monkeypatch, capsys):
    """WSL2 dogfood 2026-12-29: `curl … | bash` gives install-backend.sh a pipe on stdin, so
    `install --backend cuda-extensa` with no version died 'interactive selection needs a TTY'.
    No TTY now means the documented default (latest stable), never an abort."""
    import argparse
    import importlib.util
    import io
    import json
    spec = importlib.util.spec_from_file_location(
        "manage_backend_cli", Path(__file__).parent.parent / "install" / "manage-backend.py")
    mb = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mb)

    class FakeMgr:
        BACKEND_NAME = "cuda-extensa"
        def get_available_versions(self, include_prereleases=False):
            return ["0.9.1", "0.9.0", "0.8.2"]
        def installed_versions(self):
            return []
        def require_version(self, v):
            pass
        def locked_requirements(self, v):
            return None
        def target_for(self, v):
            return Path("/nonexistent") / v

    monkeypatch.setattr(mb, "_require_backend", lambda args: FakeMgr())
    monkeypatch.setattr(sys, "stdin", io.StringIO(""))   # a pipe, not a TTY
    args = argparse.Namespace(version=None, pre=False, dry_run=True, refresh_deps=False)
    assert mb.cmd_install(args) == 0
    cap = capsys.readouterr()
    assert json.loads(cap.out)["version"] == "0.9.1", "stdout stays pure JSON (QC 2026-12-29)"
    assert "latest cuda-extensa release, 0.9.1" in cap.err


def test_install_without_tty_takes_the_tested_pin_when_the_manager_declares_one(monkeypatch, capsys):
    """WSL2 dogfood 2027-01-02: the unattended installer built cuda-extensa 1.2.0 (latest) while
    only 0.7.0 is tested and commit-pinned (TAG_COMMITS). A manager that sets UNATTENDED_PIN
    installs its DEFAULT_VERSION without a TTY; the interactive list still offers every release."""
    import argparse
    import importlib.util
    import io
    import json
    spec = importlib.util.spec_from_file_location(
        "manage_backend_cli", Path(__file__).parent.parent / "install" / "manage-backend.py")
    mb = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mb)

    class PinnedMgr:
        BACKEND_NAME = "cuda-extensa"
        DEFAULT_VERSION = "0.7.0"
        UNATTENDED_PIN = True
        def get_available_versions(self, include_prereleases=False):
            return ["1.2.0", "1.1.0", "0.7.0"]
        def installed_versions(self):
            return []
        def require_version(self, v):
            pass
        def locked_requirements(self, v):
            return None
        def target_for(self, v):
            return Path("/nonexistent") / v

    monkeypatch.setattr(mb, "_require_backend", lambda args: PinnedMgr())
    monkeypatch.setattr(sys, "stdin", io.StringIO(""))   # a pipe, not a TTY
    args = argparse.Namespace(version=None, pre=False, dry_run=True, refresh_deps=False)
    assert mb.cmd_install(args) == 0
    cap = capsys.readouterr()
    assert json.loads(cap.out)["version"] == "0.7.0"
    assert "tested cuda-extensa release, 0.7.0" in cap.err

    # The REAL manager must carry the pin, or the logic above never reaches the extensa route.
    sys.path.insert(0, str(Path(__file__).parent.parent / "install"))
    from managers._cuda import CudaExtensaManager
    assert CudaExtensaManager.UNATTENDED_PIN is True
    assert CudaExtensaManager.DEFAULT_VERSION in CudaExtensaManager.TAG_COMMITS, \
        "the unattended pin must be a commit-verified tag"
