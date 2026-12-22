"""VenvMixin - Virtual environment management utilities.

This mixin provides common virtual environment operations shared across
backend managers that use Python virtual environments.
"""

from __future__ import annotations

import os
import shutil
import subprocess
import sys
from pathlib import Path
from typing import Any, Optional

from .._common import receipt_freeze, venv_health


class VenvMixin:
    """Mixin providing virtual environment management utilities.

    This mixin encapsulates common virtual environment operations
    shared across backend managers that use Python virtual environments.
    """

    VENV_PREFIX: str = ""
    BACKEND_NAME: str = ""
    _home: Path

    @property
    def home(self) -> Path:
        """Home directory for this manager."""
        return self._home

    @property
    def venv_root(self) -> Path:
        """Root for NEW versioned venvs: the free-agents XDG root (0.50.0,
        free-agents-move-backend). Discovery scans this AND the legacy ~/.venvs."""
        from ..base import backends_root
        return backends_root(self.home)

    def target_for(self, version: str) -> Path:
        """Get the target path for a specific version (the XDG root, 0.50.0)."""
        self.require_version(version)
        return self.venv_root / f"{self.VENV_PREFIX}-{version}"

    def cache_root(self) -> Path:
        """Cache directory for this backend."""
        return self.home / ".cache" / "local-agents" / f"{self.BACKEND_NAME}-runtime-manager"

    def receipt_path(self, version: str) -> Path:
        """Get the receipt path for a specific version."""
        return self.cache_root() / "receipts" / f"{self.VENV_PREFIX}-{version}.json"

    def choose_python(self, explicit: Optional[str] = None) -> Path:
        """Choose a Python interpreter with venv support.

        Args:
            explicit: Explicitly requested Python path

        Returns:
            Path to Python executable

        Raises:
            RuntimeError: If no suitable Python is found
        """
        candidates: list[str] = []
        if explicit:
            candidates.append(explicit)
        if os.environ.get("LA_BASE_PYTHON"):
            candidates.append(os.environ["LA_BASE_PYTHON"])
        candidates.extend([sys.executable, "/opt/homebrew/bin/python3.12", "python3.12", "python3"])

        seen: set[str] = set()
        for candidate in candidates:
            resolved = candidate
            if "/" not in candidate:
                which_result = shutil.which(candidate)
                if which_result:
                    resolved = which_result
                else:
                    continue
            path = Path(resolved).expanduser().resolve()
            if str(path) in seen or not os.access(path, os.X_OK):
                continue
            seen.add(str(path))
            if subprocess.run([str(path), "-c", "import venv"], capture_output=True).returncode == 0:
                return path
        raise RuntimeError("no Python with the stdlib venv module was found; pass --python")

    def run_command(
        self,
        command: list[str],
        *,
        capture: bool = False,
        log: Optional[Path] = None,
        cwd: Optional[Path] = None,
    ) -> subprocess.CompletedProcess[str]:
        """Run a command with optional logging.

        Args:
            command: Command and arguments
            capture: Capture output instead of streaming
            log: Optional log file path
            cwd: Working directory

        Returns:
            CompletedProcess result
        """
        import shlex
        if log is None:
            return subprocess.run(command, check=True, text=True, capture_output=capture, cwd=cwd)

        log.parent.mkdir(parents=True, exist_ok=True)
        with log.open("a", encoding="utf-8") as handle:
            handle.write("$ " + shlex.join(command) + "\n")
            handle.flush()
            process = subprocess.run(
                command, text=True, stdout=handle, stderr=subprocess.STDOUT, cwd=cwd,
            )
        if process.returncode:
            raise RuntimeError(f"command failed with exit {process.returncode}; see {log}")
        return process

    def sha256_file(self, path: Path) -> str:
        """Compute SHA256 hash of a file."""
        import hashlib
        digest = hashlib.sha256()
        with path.open("rb") as handle:
            for block in iter(lambda: handle.read(1024 * 1024), b""):
                digest.update(block)
        return digest.hexdigest()

    def atomic_json(self, path: Path, payload: dict[str, Any]) -> None:
        """Write JSON atomically."""
        import tempfile
        path.parent.mkdir(parents=True, exist_ok=True)
        fd, name = tempfile.mkstemp(prefix=path.name + ".", dir=path.parent)
        temporary = Path(name)
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as handle:
                import json
                json.dump(payload, handle, indent=2, sort_keys=True)
                handle.write("\n")
                handle.flush()
                os.fsync(handle.fileno())
            os.chmod(temporary, 0o600)
            os.replace(temporary, path)
        finally:
            temporary.unlink(missing_ok=True)

    def locked_requirements(self, version: str) -> Optional[list[str]]:
        """The pip freeze the receipt can rebuild `version` from, or None (one rule: receipt_freeze)."""
        import json
        path = self.receipt_path(version)
        if not path.is_file():
            return None
        try:
            payload = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            return None
        return receipt_freeze(payload, version, self.PACKAGE_NAME)

    def installed_versions(self) -> list[tuple[str, Path, str]]:
        """List installed versioned environments. 0.50.0: scans the XDG root AND the
        legacy ~/.venvs (nothing installed breaks); a version in both reports the NEW root.

        Returns:
            List of (version, path, status) tuples
        """
        from ..base import discovery_roots
        entries: dict[str, tuple[str, Path, str]] = {}
        for root in discovery_roots(self.home):               # new root first
            if not root.is_dir():
                continue
            for path in root.glob(f"{self.VENV_PREFIX}-*"):
                if path.is_symlink() or not path.is_dir():
                    continue
                version = path.name.removeprefix(f"{self.VENV_PREFIX}-")
                if not self.VERSION_RE.fullmatch(version):
                    continue
                # broken dominates completeness: a dead base interpreter is "broken" even when the
                # backend's own marker file is missing (mlx-vlm judges bin/mlx_vlm.server, which a
                # dead venv also lacks — pinned by test_venv_health "dead is broken not incomplete").
                health = venv_health(path, self.BACKEND_NAME)
                state = health.state if (health.state == "broken" or self._is_complete(path)) else "incomplete"
                entries.setdefault(version, (version, path, state))   # new root wins
        return sorted(entries.values(), key=lambda item: self.version_key(item[0]), reverse=True)

    def _is_complete(self, path: Path) -> bool:
        """Check if environment is complete (override for backend-specific checks)."""
        binary = path / "bin" / self.BACKEND_NAME
        return binary.is_file() and os.access(binary, os.X_OK)

    def get_installed_version_infos(self) -> list:
        """Get BackendInfo for all installed versions."""
        from ..base import BackendInfo
        infos = []
        for version, path, status in self.installed_versions():
            metadata = {}
            if status == "complete":
                try:
                    validated = self.validate_environment(version)
                    status = "validated"
                    metadata = validated.metadata
                except Exception:
                    status = "error"
            infos.append(BackendInfo(
                name=self.BACKEND_NAME,
                version=version,
                path=str(path),
                status=status,
                metadata=metadata,
            ))
        return infos