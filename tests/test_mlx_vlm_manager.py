#!/usr/bin/env python3
"""Tests for MlxVlmManager — plan 2026-12-14 M1-alt: a pip-based manager over upstream mlx-vlm.

The M1 gate verdict (2026-12-17, recorded in the plan): Atomic's PyInstaller bundle is
license-less (atomic-chat-conf has license: None) and NOT redistributable; upstream mlx-vlm
(Neywa-Labs/mlx-vlm, formerly Blaizzy/mlx-vlm — GitHub redirects) is MIT and packages
mlx_vlm.server as a console script with fastapi/uvicorn in the CORE requirements — so the
manager installs the UPSTREAM package into a versioned venv and validates
`python -m mlx_vlm.server`.
"""

import json
import subprocess
import sys
from pathlib import Path
from unittest.mock import MagicMock, PropertyMock, patch

sys.path.insert(0, str(Path(__file__).parent.parent / "install"))

import pytest

from managers import get_manager, get_manager_instance, list_managers
from managers.base import ManagerError, home_relative_pin
from managers.mlx_vlm import MlxVlmManager  # the import itself registers the manager


@pytest.fixture
def mgr(tmp_path):
    """`home` is a read-only property on BackendManager, so patch it on the CLASS."""
    m = MlxVlmManager()
    with patch.object(type(m), "home", new_callable=PropertyMock, return_value=tmp_path):
        yield m


def fake_run_creating_venv(argv, **kw):
    """run_command stand-in: the `-m venv` call materialises a shim python + server script."""
    if "-m" in argv and "venv" in argv:
        t = Path(argv[argv.index("venv") + 1])
        (t / "bin").mkdir(parents=True, exist_ok=True)
        py = t / "bin" / "python"
        py.write_text("#!/bin/sh\nexit 0\n")
        py.chmod(0o755)
        srv = t / "bin" / "mlx_vlm.server"
        srv.write_text("#!/bin/sh\nexit 0\n")
        srv.chmod(0o755)
        return MagicMock(returncode=0, stdout="")
    return MagicMock(returncode=0, stdout="ok")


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
    with patch.object(mgr, "run_command", side_effect=fake_run_creating_venv) as run:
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


def test_mlx_vlm_receipt_schema_is_complete(mgr):
    # review 0.87.1 finding 2: the receipt must carry the backend id + a timestamp so
    # cross-backend inspection tools can parse it like any sibling's
    with patch.object(mgr, "run_command", side_effect=fake_run_creating_venv):
        mgr.install_version("0.8.5")
    receipt = json.loads(mgr.receipt_path("0.8.5").read_text())
    assert receipt["backend"] == "mlx-vlm"
    assert receipt["version"] == "0.8.5"
    assert receipt["method"] == "pip"
    assert receipt["package"] == "mlx-vlm"
    assert receipt["installed_at"].endswith("Z"), "the timestamp must be UTC"


def test_mlx_vlm_reinstall_of_a_complete_venv_does_not_rebuild(mgr):
    # review 0.87.1 finding 10: the reuse path is tested END-TO-END — validate runs for real
    # (run_command mocked only at the subprocess seam), never mocked away itself
    target = mgr.target_for("0.8.5")
    (target / "bin").mkdir(parents=True)
    py = target / "bin" / "python"
    py.write_text("#!/bin/sh\nexit 0\n")
    py.chmod(0o755)
    srv = target / "bin" / "mlx_vlm.server"
    srv.write_text("#!/bin/sh\nexit 0\n")
    srv.chmod(0o755)
    with patch.object(mgr, "run_command", return_value=MagicMock(returncode=0, stdout="ok")) as run:
        info = mgr.install_version("0.8.5")
    venv_creations = [c.args[0] for c in run.call_args_list
                      if "-m" in c.args[0] and "venv" in c.args[0]]
    assert not venv_creations, "an existing venv must not be rebuilt"
    assert info.status == "validated"
    assert info.metadata.get("result") == "already_complete"
    assert (mgr.receipt_path("0.8.5")).exists(), "the reuse path refreshes the receipt (finding 7)"


def test_mlx_vlm_refresh_deps_forces_the_pinned_version(mgr):
    target = mgr.target_for("0.8.5")
    (target / "bin").mkdir(parents=True)
    py = target / "bin" / "python"
    py.write_text("#!/bin/sh\nexit 0\n")
    py.chmod(0o755)
    srv = target / "bin" / "mlx_vlm.server"
    srv.write_text("#!/bin/sh\nexit 0\n")
    srv.chmod(0o755)
    with patch.object(mgr, "run_command", return_value=MagicMock(returncode=0, stdout="ok")) as run:
        mgr.install_version("0.8.5", refresh_deps=True)
    pip_calls = [c.args[0] for c in run.call_args_list if "-m" in c.args[0] and "pip" in c.args[0]]
    assert any("--force-reinstall" in a and "mlx-vlm==0.8.5" in a for a in pip_calls), \
        f"refresh_deps must force the pinned version, ran: {pip_calls}"


def test_mlx_vlm_validate_runs_the_server_module(mgr):
    target = mgr.target_for("0.8.5")
    (target / "bin").mkdir(parents=True)
    (target / "bin" / "python").write_text("#!/bin/sh\n")
    with patch.object(mgr, "run_command", return_value=MagicMock(returncode=0)) as run:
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


def test_mlx_vlm_validate_failure_names_the_cause(mgr):
    # review 0.87.1 finding 9: a failing server start must surface the captured stderr
    # (ModuleNotFoundError vs a crash are different remedies), never swallow it
    target = mgr.target_for("0.8.5")
    (target / "bin").mkdir(parents=True)
    (target / "bin" / "python").write_text("#!/bin/sh\n")
    err = subprocess.CalledProcessError(1, "cmd")
    err.stderr = "ModuleNotFoundError: No module named 'uvicorn'"
    with patch.object(mgr, "run_command", side_effect=err):
        with pytest.raises(ManagerError, match="No module named 'uvicorn'"):
            mgr.validate_environment("0.8.5")


def test_mlx_vlm_failed_pip_leaves_no_half_built_venv(mgr):
    # review 0.87.1 finding 4 (Critical): a failed pip must clean the venv — the reuse path
    # would otherwise refuse forever against the half-built directory (the wedged venv)
    def pip_fails(argv, **kw):
        if "-m" in argv and "venv" in argv:
            t = Path(argv[argv.index("venv") + 1])
            (t / "bin").mkdir(parents=True, exist_ok=True)
            (t / "bin" / "python").write_text("#!/bin/sh\nexit 0\n")
            return MagicMock(returncode=0, stdout="")
        raise RuntimeError("command failed with exit 1")

    with patch.object(mgr, "run_command", side_effect=pip_fails):
        with pytest.raises(RuntimeError):
            mgr.install_version("0.8.5")
    assert not mgr.target_for("0.8.5").exists(), "a failed install must clean its venv"


def test_mlx_vlm_broken_symlink_refuses_with_remedy(mgr):
    # review 0.87.1 finding 6: is_symlink() is True while exists() is False — the reuse path
    # must refuse with the remedy instead of "validating" into a dead link
    target = mgr.target_for("0.8.5")
    target.parent.mkdir(parents=True, exist_ok=True)
    target.symlink_to(target.parent / "missing-target")  # points nowhere; not a version string
    with pytest.raises(ManagerError, match="broken symlink"):
        mgr.install_version("0.8.5")


def test_mlx_vlm_refuses_non_apple_silicon_hosts(mgr):
    # review 0.87.1 finding 3: mlx wheels ship arm64-darwin only; a real install elsewhere
    # dies inside pip with no wheels and a half-built venv. dry-run stays informational.
    with patch("managers.mlx_vlm.platform.system", return_value="Linux"), \
         patch("managers.mlx_vlm.platform.machine", return_value="x86_64"):
        with pytest.raises(ManagerError, match="Apple Silicon"):
            mgr.install_version("0.8.5")
        assert mgr.install_version("0.8.5", dry_run=True).status == "dry_run"


def _fake_healthy_venv(mgr, version):
    t = mgr.target_for(version)
    (t / "lib" / "python3.14" / "site-packages" / f"mlx_vlm-{version}.dist-info").mkdir(parents=True)
    (t / "bin").mkdir(parents=True, exist_ok=True)
    (t / "pyvenv.cfg").write_text("[virtualenv]\n")
    py = t / "bin" / "python"
    py.write_text("#!/bin/sh\nexit 0\n")
    py.chmod(0o755)
    srv = t / "bin" / "mlx_vlm.server"
    srv.write_text("#!/bin/sh\nexit 0\n")
    srv.chmod(0o755)
    return t


def test_mlx_vlm_get_installed_versions_lists_its_venvs(mgr):
    _fake_healthy_venv(mgr, "0.8.4")
    _fake_healthy_venv(mgr, "0.8.5")
    assert set(mgr.get_installed_versions()) == {"0.8.4", "0.8.5"}


def test_mlx_vlm_incomplete_or_broken_venv_is_not_listed(mgr):
    # review 0.87.1 finding 1: a corrupt/incomplete venv is not an installed version — it must
    # not reach list/update flows as if it worked
    incomplete = mgr.target_for("0.8.3")
    incomplete.mkdir(parents=True)
    (incomplete / "pyvenv.cfg").write_text("[virtualenv]\n")
    broken = _fake_healthy_venv(mgr, "0.8.4")
    (broken / "bin" / "python").unlink()  # the keg-deleted interpreter shape
    (broken / "bin" / "python").symlink_to("/nonexistent/interpreter")
    assert mgr.get_installed_versions() == [], "broken/incomplete venvs must not be listed"


def test_mlx_vlm_promote_dry_run_plans_the_pin_without_writing(mgr):
    target = mgr.target_for("0.8.5")
    with patch.object(mgr, "validate_environment", return_value=MagicMock()), \
         patch.object(mgr, "normalize_before_pin", return_value=None), \
         patch.object(mgr, "resolve_target", return_value=target), \
         patch.object(mgr, "set_live_config_var",
                      return_value={"result": "dry_run", "changed": []}) as setter:
        mgr.promote_pins("0.8.5", dry_run=True)
    assert setter.call_args.args[0] == "LA_MLX_VLM_VENV"
    # the pin is the venv ROOT (the launcher resolves bin/ under it — a bin/bin/ pin was the
    # review's Critical: the lane could never launch)
    assert setter.call_args.args[1] == home_relative_pin(target, mgr.home)
    assert setter.call_args.args[1].startswith("$HOME/"), "the pin is portable"
    assert setter.call_args.kwargs["dry_run"] is True


def test_mlx_vlm_promote_writes_the_live_pin_with_a_loader_validator(mgr):
    # the REAL pin carries validate(): a subprocess that re-loads the launcher's config and
    # proves LA_MLX_VLM_VENV resolves to THIS venv's bin and the console script runs
    target = mgr.target_for("0.8.5")
    with patch.object(mgr, "validate_environment", return_value=MagicMock()), \
         patch.object(mgr, "normalize_before_pin", return_value=None), \
         patch.object(mgr, "resolve_target", return_value=target), \
         patch.object(mgr, "set_live_config_var",
                      return_value={"result": "promoted"}) as setter:
        mgr.promote_pins("0.8.5")
    assert setter.call_args.args[0] == "LA_MLX_VLM_VENV"
    assert setter.call_args.args[1].startswith("$HOME/"), "the pin must be portable"
    assert callable(setter.call_args.kwargs.get("validate"))
    assert "promote-mlx-vlm-0.8.5" in setter.call_args.kwargs.get("purpose", "")


def test_mlx_vlm_promote_validate_rejects_a_mismatched_resolution(mgr):
    target = mgr.target_for("0.8.5")
    captured = {}

    def capture_setter(name, value, *, purpose, validate=None, dry_run=False):
        captured["name"], captured["validate"] = name, validate
        return {name: value}

    with patch.object(mgr, "validate_environment", return_value=MagicMock()), \
         patch.object(mgr, "normalize_before_pin", return_value=None), \
         patch.object(mgr, "resolve_target", return_value=target), \
         patch.object(mgr, "set_live_config_var", side_effect=capture_setter):
        mgr.promote_pins("0.8.5")
    with patch("managers.mlx_vlm.subprocess.run",
               return_value=MagicMock(returncode=0, stdout="/elsewhere/bin\n", stderr="")):
        with pytest.raises(ManagerError, match="resolves LA_MLX_VLM_VENV"):
            captured["validate"]()


def test_mlx_vlm_version_ops_declares_promote_remove_repair():
    # repair: the branch's remedy names it, so it must exist; no snapshot (nothing to snapshot
    # between identical venvs yet); keep-one pairs with KEEP_ONE_BACKENDS (the lane must keep its
    # promoted venv — removing the only one leaves a stale pin with no target).
    mgr = get_manager_instance("mlx-vlm")
    assert mgr.VERSION_OPS == ("promote", "remove", "repair")
    assert mgr.REMOVE_KEEPS_ONE is True


def test_mlx_vlm_promote_validate_rejects_a_unhealthy_binary(mgr):
    # review finding 11: the validator's OTHER refusal — a healthy resolution whose console
    # script still cannot run (the keg-deleted interpreter shape) — must refuse too
    target = mgr.target_for("0.8.5")
    captured = {}

    def capture_setter(name, value, *, purpose, validate=None, dry_run=False):
        captured["validate"] = validate
        return {name: value}

    with patch.object(mgr, "validate_environment", return_value=MagicMock()), \
         patch.object(mgr, "normalize_before_pin", return_value=None), \
         patch.object(mgr, "resolve_target", return_value=target), \
         patch.object(mgr, "set_live_config_var", side_effect=capture_setter):
        mgr.promote_pins("0.8.5")
    with patch("managers.mlx_vlm.subprocess.run",
               return_value=MagicMock(returncode=1, stdout=f"{target}\n",
                                      stderr="interpreter is gone")):
        with pytest.raises(ManagerError, match="cannot run"):
            captured["validate"]()
