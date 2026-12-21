#!/usr/bin/env python3
"""mlx-vlm Backend Manager (plan 2026-12-14 M1-alt).

Installs UPSTREAM mlx-vlm (MIT) into a versioned venv and validates its serving module
(`python -m mlx_vlm.server --help`). The upstream repo is Neywa-Labs/mlx-vlm — formerly
Blaizzy/mlx-vlm (GitHub redirects; author Prince Canuma) — where `mlx_vlm.server` is a packaged
console-script entry point whose web stack (fastapi/uvicorn/starlette) ships in the CORE
requirements, so the probe works on a bare install. The server package carries anthropic.py —
an Anthropic-Messages endpoint alongside the OpenAI one.

Why a pip manager and not Atomic Chat's PyInstaller bundle (the M1 license gate verdict,
2026-12-17, primary sources): atomic-chat-conf is public but license-less (GitHub license:
None, no LICENSE assets on either mlxvlm release), so its wrapper is all-rights-reserved and
not redistributable. This is the plan's M1-alt route.

Probe scope: `--help` proves the module imports and parses args; it does NOT prove serving
end-to-end (model load, Metal runtime) — that is the serve-wiring unit's job. mlx wheels are
Apple-Silicon-only: a non-darwin/arm64 host refuses before any venv is created (dry-run stays
informational everywhere).
"""

from __future__ import annotations

import platform
import re
import shutil
import subprocess
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from .base import BackendInfo, BackendManager, ManagerError, home_relative_pin
from . import register_manager

PYPI_URL = "https://pypi.org/pypi/mlx-vlm/json"
SERVER_SCRIPT = "mlx_vlm.server"  # the console script the wheel installs into venv/bin


@register_manager
class MlxVlmManager(BackendManager):
    BACKEND_NAME = "mlx-vlm"
    VENV_PREFIX = "mlx-vlm"
    DEFAULT_VERSION = "0.8.5"  # upstream current at M1-alt build time (2026-12-17)
    PACKAGE_NAME = "mlx-vlm"
    PYPI_URL = PYPI_URL
    VERSION_RE = re.compile(r"^v?(\d+)\.(\d+)\.(\d+)(?:([a-zA-Z]+)(\d+))?$")
    PYTHON_MAX = (3, 14)  # kept with the other venv backends; never a 3.15 venv
    SUPPORTS_VENV_REMOVE = True
    VERSION_OPS = ("promote", "remove", "repair")  # no snapshot: nothing to snapshot between identical venvs yet
    REMOVE_KEEPS_ONE = True  # the promoted lane must keep its one venv (KEEP_ONE_BACKENDS pair)

    SERVER_MODULE = "mlx_vlm.server"

    def _is_complete(self, path: Path) -> bool:
        # the wheel's console scripts are mlx_vlm.server/chat/generate... — there is NO
        # bin/mlx-vlm, so the base's completeness check must look at the server script
        return (path / "bin" / SERVER_SCRIPT).is_file()

    def get_installed_versions(self) -> list[str]:
        # only venvs judged COMPLETE — and judged on the SERVER script, not bin/mlx-vlm (which
        # the wheel never installs): a corrupt/incomplete venv is not an installed version and
        # must not pollute the list/update flows (review 0.87.1 finding 1)
        from ._common import venv_health

        out: list[str] = []
        for version, path, _state in self.installed_versions():
            if self._is_complete(path) and venv_health(path, SERVER_SCRIPT).state == "complete":
                out.append(version)
        return out

    def get_available_versions(self, include_prereleases: bool = False) -> list[str]:
        return self.valid_versions(self._fetch_pypi_releases(), include_prereleases)

    def get_latest_version(self, include_prereleases: bool = False) -> str:
        versions = self.get_available_versions(include_prereleases)
        if not versions:
            raise ManagerError("mlx-vlm: PyPI lists no usable releases")
        return max(versions, key=self.version_key)

    def get_packages_to_check(self) -> list[str]:
        return ["mlx-vlm"]

    def install_version(
        self,
        version: str,
        *,
        python: str | None = None,
        refresh_deps: bool = False,
        dry_run: bool = False,
        **kwargs,
    ) -> BackendInfo:
        if dry_run:
            target = self.target_for(version)
            return BackendInfo(
                name=self.BACKEND_NAME, version=version, path=str(target),
                status="dry_run",
                metadata={"method": "pip", "python_module": self.SERVER_MODULE},
            )
        if platform.system() != "Darwin" or platform.machine() != "arm64":
            # mlx wheels ship arm64-darwin only; a real install elsewhere dies inside pip with
            # no wheels and a half-built venv — refuse before anything is created
            raise ManagerError(
                f"mlx-vlm requires Apple Silicon macOS (mlx wheels ship arm64-only); "
                f"this host is {platform.system()}/{platform.machine()}")

        target = self.target_for(version)
        target.parent.mkdir(parents=True, exist_ok=True)
        if target.is_symlink() and not target.exists():
            raise ManagerError(
                f"{target} is a broken symlink - remove it and re-run the install")
        if target.exists():
            return self._install_into_existing(version, target, refresh_deps=refresh_deps)
        try:
            base_python = self.choose_python(python)
            self.run_command([str(base_python), "-m", "venv", str(target)])
            self.run_command([str(target / "bin" / "python"), "-m", "pip", "install",
                              f"mlx-vlm=={version}"])
        except Exception:
            # a failed install must not leave a half-built venv behind: the reuse path would
            # otherwise refuse forever (review 0.87.1 finding 4 — the wedged venv)
            shutil.rmtree(target, ignore_errors=True)
            raise
        self.atomic_json(self.receipt_path(version), self._receipt(version, target))
        return self.validate_environment(version)

    def _install_into_existing(self, version: str, target: Path, *,
                               refresh_deps: bool) -> BackendInfo:
        """Reuse path: validate the venv we did not build here and ALWAYS refresh the receipt
        (a healthy venv with a lost receipt must self-heal — review 0.87.1 finding 7). With
        refresh_deps=True the package is forced to the pinned version inside the existing venv
        instead of returning already_complete."""
        venv_python = target / "bin" / "python"
        if not venv_python.exists():
            raise ManagerError(f"mlx-vlm venv python not found: {venv_python}")
        if refresh_deps:
            self.run_command([str(venv_python), "-m", "pip", "install", "--upgrade",
                              "--force-reinstall", f"mlx-vlm=={version}"])
        self.atomic_json(self.receipt_path(version), self._receipt(version, target))
        receipt = self.validate_environment(version)
        if not refresh_deps:
            receipt.metadata["result"] = "already_complete"
        return receipt

    def promote_pins(self, version: str, *, dry_run: bool = False) -> dict[str, Any]:
        """Point the mlx-vlm lane at this version: LA_MLX_VLM_VENV="<venv root>" in the LIVE
        config only (the vllm-mlx LA_VENV precedent), validated by RE-LOADING the launcher's
        config in a subprocess — a pin that does not load is not a pin. Portable home-relative
        value, rollback by the base's atomic write on a failed validate."""
        self.require_version(version)
        if not dry_run:
            self.validate_environment(version)
            # 0.51.0: never pin onto a patch-keg venv (after validate, so a dead venv still
            # fails with the rollback error) — the same guard the MLX siblings carry.
            self.normalize_before_pin(version)
        repo = Path(getattr(self, "_repo", None) or Path(__file__).resolve().parents[2])
        root = self.resolve_target(version)
        expected = str(root)   # the pin is the venv ROOT; the launcher resolves bin/ under it

        def validate() -> None:
            probe = subprocess.run(
                ["bash", "-c", 'source "$1" >/dev/null 2>&1; la_load_config >/dev/null 2>&1; '
                 'printf "%s\\n" "$LA_MLX_VLM_VENV"; '
                 'la_backend_bin_health "$LA_MLX_VLM_VENV/bin/mlx_vlm.server"',
                 "_", str(repo / "config" / "config-lib.sh")],
                capture_output=True, text=True, cwd=repo, timeout=60)
            got = (probe.stdout.splitlines() or [""])[0]
            if got != expected:
                raise ManagerError(
                    f"after promotion the launcher resolves LA_MLX_VLM_VENV={got or '<empty>'}, "
                    f"not {expected}")
            if probe.returncode != 0:
                raise ManagerError(f"promoted mlx-vlm cannot run: {probe.stderr.strip()}")

        return self.set_live_config_var("LA_MLX_VLM_VENV", home_relative_pin(root, self.home),
                                        purpose=f"promote-mlx-vlm-{version}",
                                        validate=validate, dry_run=dry_run)

    def _receipt(self, version: str, target: Path) -> dict[str, Any]:
        return {"backend": self.BACKEND_NAME, "version": version,
                "package": self.PACKAGE_NAME, "method": "pip",
                "python_module": self.SERVER_MODULE, "venv": str(target),
                "installed_at": datetime.now(timezone.utc).isoformat().replace("+00:00", "Z")}

    def validate_environment(self, version: str) -> BackendInfo:
        """The venv is valid when its python can start the server module: a venv without the
        package (interrupted pip, wrong python) must refuse, naming the venv and the cause."""
        target = self.target_for(version)
        venv_python = target / "bin" / "python"
        if not venv_python.exists():
            raise ManagerError(f"mlx-vlm venv python not found: {venv_python}")
        try:
            self.run_command([str(venv_python), "-m", self.SERVER_MODULE, "--help"], capture=True)
        except Exception as exc:
            detail = (getattr(exc, "stderr", "") or str(exc)).strip()
            raise ManagerError(
                f"mlx_vlm.server failed to start from {target}: {detail} - remove the venv and "
                f"re-run the install to rebuild it") from exc
        return BackendInfo(
            name=self.BACKEND_NAME, version=version, path=str(target), status="validated",
            metadata={"method": "pip", "python_module": self.SERVER_MODULE, "venv": str(target)},
        )
