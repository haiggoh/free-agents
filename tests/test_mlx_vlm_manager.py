#!/usr/bin/env python3
"""Tests for MlxVlmManager — plan 2026-12-14 M1-alt: a pip-based manager over upstream mlx-vlm.

The M1 gate verdict (2026-12-17, recorded in the plan): Atomic's PyInstaller bundle is
license-less (atomic-chat-conf has license: None) and NOT redistributable; upstream mlx-vlm
(Neywa-Labs/mlx-vlm) is MIT and ships mlx_vlm/server/ — so the manager installs the UPSTREAM
package into a versioned venv and validates `python -m mlx_vlm.server`.
"""

import sys
from pathlib import Path
from unittest.mock import MagicMock, PropertyMock, patch

sys.path.insert(0, str(Path(__file__).parent.parent / "install"))

import pytest

from managers import get_manager, get_manager_instance, list_managers
from managers.base import ManagerError
from managers.mlx_vlm import MlxVlmManager  # the import itself registers the manager


@pytest.fixture
def mgr(tmp_path):
    """`home` is a read-only property on BackendManager, so patch it on the CLASS."""
    m = MlxVlmManager()
    with patch.object(type(m), "home", new_callable=PropertyMock, return_value=tmp_path):
        yield m


def test_mlx_vlm_manager_registration():
    assert "mlx-vlm" in list_managers()
    mgr_class = get_manager("mlx-vlm")
    assert mgr_class.__name__ == "MlxVlmManager"
    mgr = get_manager_instance("mlx-vlm")
    assert mgr.BACKEND_NAME == "mlx-vlm"
    assert mgr.VENV_PREFIX == "mlx-vlm"


def test_mlx_vlm_targets_the_upstream_pypi_package():
    mgr = get_manager_instance("mlx-vlm")
    assert mgr.PACKAGE_NAME == "mlx-vlm"
    assert "pypi.org/pypi/mlx-vlm/json" in mgr.PYPI_URL
    for v in ("0.8.4", "v0.8.5", "0.8.5rc1", "0.9.0"):
        assert mgr.VERSION_RE.match(v), f"VERSION_RE must parse upstream tags like {v}"


def test_mlx_vlm_get_available_versions_from_mocked_pypi(mgr):
    releases = {"0.8.4": [{}], "0.8.5": [{}], "0.8.5rc1": [{}]}  # _fetch unwraps the envelope
    with patch.object(mgr, "_fetch_pypi_releases", return_value=releases):
        stable = mgr.get_available_versions()
        with_pre = mgr.get_available_versions(include_prereleases=True)
    assert "0.8.4" in stable and "0.8.5" in stable
    assert "0.8.5rc1" not in stable, "prereleases must not be offered by default"
    assert "0.8.5rc1" in with_pre


def test_mlx_vlm_get_latest_version(mgr):
    releases = {"0.8.4": [{}], "0.8.5": [{}]}
    with patch.object(mgr, "_fetch_pypi_releases", return_value=releases):
        assert mgr.get_latest_version() == "0.8.5"


def test_mlx_vlm_get_packages_to_check():
    mgr = get_manager_instance("mlx-vlm")
    assert mgr.get_packages_to_check() == ["mlx-vlm"]


def test_mlx_vlm_install_dry_run(mgr):
    info = mgr.install_version("0.8.5", dry_run=True)
    assert info.status == "dry_run"
    assert info.path == str(mgr.target_for("0.8.5"))


def test_mlx_vlm_install_creates_a_venv_and_pins_the_version(mgr):
    target = mgr.target_for("0.8.5")

    def fake_run(argv, **kw):
        if "-m" in argv and "venv" in argv:
            t = Path(argv[argv.index("venv") + 1])
            (t / "bin").mkdir(parents=True, exist_ok=True)
            (t / "bin" / "python").write_text("#!/bin/sh\n")
        return MagicMock(returncode=0, stdout="ok")

    with patch.object(mgr, "run_command", side_effect=fake_run) as run:
        info = mgr.install_version("0.8.5")
    argvs = [c.args[0] for c in run.call_args_list]
    venv_calls = [a for a in argvs if "-m" in a and "venv" in a]
    assert venv_calls and venv_calls[0][-1] == str(target), \
        f"the venv must be created at the versioned target, ran: {argvs}"
    pin = [a for a in argvs if any("mlx-vlm==" in x for x in a)]
    assert pin, f"install must pin the version on the command line, ran: {argvs}"
    assert "mlx-vlm==0.8.5" in pin[0]
    assert info.status == "validated"
    assert (mgr.receipt_path("0.8.5")).exists(), "a receipt must be written for health checks"


def test_mlx_vlm_reinstall_of_a_complete_venv_does_not_rebuild(mgr):
    target = mgr.target_for("0.8.5")
    (target / "bin").mkdir(parents=True)
    (target / "bin" / "python").write_text("#!/bin/sh\n")
    with patch.object(mgr, "run_command", return_value=MagicMock(returncode=0, stdout="ok")) as run, \
         patch.object(mgr, "validate_environment", return_value=MagicMock(metadata={})):
        info = mgr.install_version("0.8.5")
    venv_calls = [c.args[0] for c in run.call_args_list if "-m" in c.args[0] and "venv" in c.args[0]]
    assert not venv_calls, "an existing venv must not be rebuilt"
    assert info.metadata.get("result") == "already_complete"


def test_mlx_vlm_validate_runs_the_server_module(mgr):
    target = mgr.target_for("0.8.5")
    (target / "bin").mkdir(parents=True)
    (target / "bin" / "python").write_text("#!/bin/sh\n")
    with patch.object(mgr, "run_command", return_value="Usage: mlx-vlm serve") as run:
        info = mgr.validate_environment("0.8.5")
    argv = run.call_args.args[0]
    assert "-m" in argv and "mlx_vlm.server" in argv, f"validation must probe the server module: {argv}"
    assert info.status == "validated"
    assert info.metadata.get("python_module") == "mlx_vlm.server"


def test_mlx_vlm_validate_refuses_a_dead_venv(mgr):
    # a venv dir without a python must refuse with the PRECISE diagnosis (review contract:
    # "venv python not found: <path>", not the generic server-start failure the try/except
    # would emit) — the guard is load-bearing for the user's next action.
    mgr.target_for("0.8.5").mkdir(parents=True)
    with pytest.raises(ManagerError, match="venv python not found"):
        mgr.validate_environment("0.8.5")


def test_mlx_vlm_get_installed_versions_lists_its_venvs(mgr):
    for v in ("0.8.4", "0.8.5"):
        t = mgr.target_for(v)
        (t / "lib" / "python3.14" / "site-packages" / f"mlx_vlm-{v}.dist-info").mkdir(parents=True)
        (t / "pyvenv.cfg").write_text("[virtualenv]\n")
    assert set(mgr.get_installed_versions()) == {"0.8.4", "0.8.5"}
