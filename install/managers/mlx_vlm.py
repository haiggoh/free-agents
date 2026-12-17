#!/usr/bin/env python3
"""mlx-vlm Backend Manager (plan 2026-12-14 M1-alt).

Installs UPSTREAM mlx-vlm (MIT, Neywa-Labs/mlx-vlm) into a versioned venv and validates its
serving module (`python -m mlx_vlm.server` — the OpenAI/Anthropic-compatible server).

The Atomic Chat PyInstaller bundle is deliberately NOT a channel here: atomic-chat-conf is
public but license-less (M1 gate verdict, 2026-12-17 — GitHub license: None, no LICENSE assets
on the mlxvlm releases), so its wrapper code is all-rights-reserved and not redistributable.
This manager exists because the base project resolved cleanly instead — the plan's M1-alt
route. Caveats to carry until the serve wiring lands: the config-vocabulary lane (serve=mlx_vlm)
and promote-pins are NOT wired yet (vllm_mlx.promote_pins is the precedent); mlx-vlm's
audio/TTS extras are separate pip extras, not installed by default.
"""

from __future__ import annotations

import re

from .base import BackendInfo, BackendManager, ManagerError
from . import register_manager

PYPI_URL = "https://pypi.org/pypi/mlx-vlm/json"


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
    VERSION_OPS = ("remove",)  # promote/pin wiring arrives with the serve step

    SERVER_MODULE = "mlx_vlm.server"

    def get_installed_versions(self) -> list[str]:
        return [v for v, _path, _state in self.installed_versions()]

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
        target = self.target_for(version)
        if dry_run:
            return BackendInfo(
                name=self.BACKEND_NAME, version=version, path=str(target),
                status="dry_run",
                metadata={"method": "pip", "python_module": self.SERVER_MODULE},
            )

        target.parent.mkdir(parents=True, exist_ok=True)
        if target.exists() or target.is_symlink():
            receipt = self.validate_environment(version)
            receipt.metadata["result"] = "already_complete"
            return receipt

        base_python = self.choose_python(python)
        self.run_command([str(base_python), "-m", "venv", str(target)])
        venv_python = target / "bin" / "python"
        self.run_command([str(venv_python), "-m", "pip", "install", f"mlx-vlm=={version}"])
        self.atomic_json(self.receipt_path(version), {
            "version": version,
            "method": "pip",
            "package": self.PACKAGE_NAME,
            "python": str(base_python),
            "venv": str(target),
            "python_module": self.SERVER_MODULE,
        })
        return self.validate_environment(version)

    def validate_environment(self, version: str) -> BackendInfo:
        """The venv is valid when its python can start the server module: a venv without the
        package (interrupted pip, wrong python) must refuse, naming the venv."""
        target = self.target_for(version)
        venv_python = target / "bin" / "python"
        if not venv_python.exists():
            raise ManagerError(f"mlx-vlm venv python not found: {venv_python}")
        try:
            self.run_command([str(venv_python), "-m", self.SERVER_MODULE, "--help"], capture=True)
        except Exception as exc:
            raise ManagerError(
                f"mlx_vlm.server failed to start from {target}: {exc}") from exc
        return BackendInfo(
            name=self.BACKEND_NAME, version=version, path=str(target), status="validated",
            metadata={"method": "pip", "python_module": self.SERVER_MODULE, "venv": str(target)},
        )
