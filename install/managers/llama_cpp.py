#!/usr/bin/env python3
"""llama.cpp Backend Manager.

Manages llama.cpp binary installation via ggml-org GitHub releases, or — with
LA_LLAMACPP_SOURCE=manifest — Atomic Chat's sha256-pinned public mirror for byte-parity.
"""

from __future__ import annotations

import fnmatch
import json
import os
import re
import shutil
import subprocess
import urllib.error
import urllib.request
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from .base import BackendInfo, BackendManager, ManagerError
from . import register_manager

GITHUB_REPO = "ggml-org/llama.cpp"
GITHUB_API_URL = f"https://api.github.com/repos/{GITHUB_REPO}/releases"
VERSION_RE = re.compile(r"^[bv]?(\d+)(?:\.(\d+))?(?:\.(\d+))?$")

# Apple Silicon optimized builds
# Verified 2026-12-15: ggml-org b-tags ship llama-b{N}-bin-macos-arm64.tar.gz (nested llama-b{N}/ dir);
# the semver v-tags (v1.1.1) carry no binaries, and every b-tag is flagged prerelease on GitHub.
PLATFORM_ASSET_PATTERN = "llama-b*-bin-macos-arm64.tar.gz"

# Pinned-manifest lane (plan 2026-12-14 §2): Atomic Chat's public registry mirrors ggml-org
# builds and sha256-pins each asset — installing from it gives byte-parity with the binary
# Atomic Chat actually serves. Verified live 2026-12-16: 14 b-builds, gates 0.0.0-0.25.5,
# validation in {approved, candidate}; a mirror asset URL is download_base/<tag>/<asset-name>.
MANIFEST_URL = ("https://raw.githubusercontent.com/AtomicBot-ai/atomic-chat-conf/main/"
                "backends/llamacpp-upstream-releases.json")
SOURCE_ENV_VAR = "LA_LLAMACPP_SOURCE"  # github (default) | manifest
PIN_MARKER = ".pinned-sha256"  # written into a manifest-lane install after its sha256 verified


@register_manager
class LlamaCppManager(BackendManager):
    BACKEND_NAME = "llama-cpp"
    VENV_PREFIX = "llama-cpp"  # Binary installation, not venv
    DEFAULT_VERSION = "b13171"  # build Atomic Chat approved (flag-diff verified 2026-12-14)
    PACKAGE_NAME = "llama-cpp"
    PYPI_URL = ""  # Not on PyPI
    VERSION_RE = re.compile(r"^[bv]?(\d+)(?:\.(\d+))?(?:\.(\d+))?$")

    def version_key(self, value: str) -> tuple[int, int, int, int, str, int]:
        """Parse version into sortable key compatible with base class."""
        # llama.cpp uses build numbers like b5000, b4900, etc.
        match = VERSION_RE.fullmatch(value)
        if not match:
            # Try base class format
            base_version_re = re.compile(r"^(\d+)\.(\d+)\.(\d+)(?:([a-zA-Z]+)(\d+))?$")
            match = base_version_re.fullmatch(value)
            if not match:
                raise ValueError(value)
            major, minor, patch, label, serial = match.groups()
            return (
                int(major), int(minor), int(patch),
                1 if label is None else 0, label or "", int(serial or 0),
            )
        # Handle build numbers like 5000, 4900 (single number) or 5.0.0, 4.9.0
        groups = match.groups()
        major = int(groups[0])
        minor = int(groups[1]) if groups[1] is not None else 0
        patch = int(groups[2]) if groups[2] is not None else 0
        return (major, minor, patch, 1, "", 0)

    def get_installed_versions(self) -> list[str]:
        versions = []
        install_dir = self.home / ".local" / "llama-cpp"
        if install_dir.exists():
            for path in install_dir.iterdir():
                # b13171 and the bare "13171" a listing hands out are the same install
                if path.is_dir() and VERSION_RE.fullmatch(path.name):
                    versions.append(path.name)

        # Check for brew installation
        try:
            result = subprocess.run(["brew", "list", "--versions", "llama.cpp"], capture_output=True, text=True)
            if result.returncode == 0:
                for line in result.stdout.strip().split('\n'):
                    parts = line.split()
                    if len(parts) >= 2:
                        versions.append(parts[1])
        except Exception:
            pass

        return sorted(set(versions), key=self.version_key, reverse=True)

    def get_available_versions(self, include_prereleases: bool = False) -> list[str]:
        # include_prereleases is no longer consulted: every b-tag is prerelease:true upstream,
        # so filtering on it would list nothing (verified 2026-12-15). Kept for API compatibility.
        if self._source() == "manifest":
            return self.get_manifest_versions()
        try:
            request = urllib.request.Request(
                GITHUB_API_URL,
                headers={"Accept": "application/vnd.github+json", "User-Agent": "local-agents-backend-manager/1"},
            )
            with urllib.request.urlopen(request, timeout=15.0) as response:
                releases = json.load(response)
            result = []
            for rel in releases:
                tag = rel.get("tag_name", "").lstrip('bv')
                if VERSION_RE.fullmatch(tag):
                    # List only releases the installer can actually fetch — the same pattern, so
                    # an old .zip-named release can never be advertised and then fail at install.
                    assets = rel.get("assets", [])
                    if any(fnmatch.fnmatch(a.get("name", ""), PLATFORM_ASSET_PATTERN) for a in assets):
                        result.append(tag)
            return sorted(result, key=self.version_key, reverse=True)
        except Exception as exc:
            raise ManagerError(f"could not retrieve llama.cpp releases: {exc}") from exc

    def get_latest_version(self, include_prereleases: bool = False) -> str:
        versions = self.get_available_versions(include_prereleases)
        if not versions:
            raise ManagerError("No available llama.cpp versions")
        return versions[0]

    def valid_versions(self, releases: dict[str, Any], include_prereleases: bool = False) -> list[str]:
        """Filter and sort valid versions using llama.cpp version regex."""
        result: list[str] = []
        for version, files in releases.items():
            match = self.VERSION_RE.fullmatch(version)
            if not match:
                continue
            if not isinstance(files, list) or not files:
                continue
            if all(isinstance(item, dict) and item.get("yanked", False) for item in files):
                continue
            result.append(version)
        return sorted(result, key=self.version_key, reverse=True)

    def get_packages_to_check(self) -> list[str]:
        return ["llama-cpp"]  # Binary, not PyPI

    def get_package_source(self, package: str) -> str:
        return "github_binary"

    def _get_latest_package_version(self, package: str) -> str:
        return self.get_latest_version()

    def brew_available(self) -> str | None:
        """The version brew has installed for llama.cpp, or None (no brew, or no formula).

        The manager has READ this for `get_installed_versions` since the beginning; install and
        validate now read it too, so a brew install is one code path rather than a second copy.
        """
        try:
            result = subprocess.run(["brew", "list", "--versions", "llama.cpp"],
                                    capture_output=True, text=True, timeout=60)
        except (OSError, subprocess.TimeoutExpired):
            return None
        if result.returncode != 0:
            return None
        parts = result.stdout.split()
        return parts[1] if len(parts) >= 2 and parts[1] else None

    def effective_version(self, version: str) -> str:
        """brew installs the formula's own version, not the one requested — say so, so a dry run
        cannot claim b5000 into a Homebrew prefix that holds 0.7.0. The manifest lane bypasses
        brew entirely, so there the requested version is the truth."""
        if self._source() == "manifest":
            return version
        return self.brew_available() or version

    def brew_prefix(self) -> Path:
        """Where brew's llama.cpp binaries live — resolved, not guessed."""
        for candidate in ("/opt/homebrew/bin/llama-server", "/usr/local/bin/llama-server"):
            p = Path(candidate)
            if p.exists():
                return p.parent
        return Path("/opt/homebrew/bin")

    def target_for(self, version: str, home: Path | None = None) -> Path:
        """The brew prefix when brew can provide it, else the historical GitHub unpack path.

        Without this, `--dry-run` claimed `~/.local/llama-cpp/<version>` for a machine whose
        llama.cpp comes from Homebrew — a directory that is then never created. The manifest
        lane always unpacks (it exists for byte-parity, bypassing brew), so it always plans
        the unpack dir.
        """
        if self._source() == "manifest":
            return self.home / ".local" / "llama-cpp" / version
        return self.brew_prefix() if self.brew_available() else self.home / ".local" / "llama-cpp" / version

    def install_version(
        self,
        version: str,
        *,
        python: str | None = None,
        refresh_deps: bool = False,
        dry_run: bool = False,
    ) -> BackendInfo:
        # The pinned-manifest lane comes first: it exists for byte-parity with the pinned
        # asset, which a brew install (the formula's own version) would silently defeat.
        if self._source() == "manifest":
            return self._install_from_manifest(version, dry_run=dry_run)
        # Preferred route (user decision 2026-10-26): let Homebrew install/upgrade, so
        # `brew upgrade llama.cpp` and this manager can never describe two different copies.
        brew_version = self.brew_available()
        if brew_version:
            if dry_run:
                return BackendInfo(
                    name=self.BACKEND_NAME, version=brew_version, path=str(self.brew_prefix()),
                    status="dry_run", metadata={"method": "homebrew", "formula": "llama.cpp"})
            self.run_command(["brew", "install", "llama.cpp"])
            return self.validate_environment(brew_version)

        target = self.home / ".local" / "llama-cpp" / version
        if dry_run:
            return BackendInfo(
                name=self.BACKEND_NAME,
                version=version,
                path=str(target),
                status="dry_run",
                metadata={"method": "github_binary"}
            )

        target.parent.mkdir(parents=True, exist_ok=True)
        if target.exists():
            return self.validate_environment(version)

        # Download and extract binary
        self._download_and_extract(version, target)

        return self.validate_environment(version)

    def _download_and_extract(self, version: str, target: Path) -> None:
        # Get release info. The tag is the version as given when it carries a prefix (b-builds,
        # and v-tags), else a b-build: b13171 and 13171 request b13171, v1.1.1 requests v1.1.1
        # and never bv1.1.1 / b1.1.1.
        tag = version if version[:1] in ("b", "v") else f"b{version}"
        request = urllib.request.Request(
            f"https://api.github.com/repos/{GITHUB_REPO}/releases/tags/{tag}",
            headers={"Accept": "application/vnd.github+json"},
        )
        try:
            with urllib.request.urlopen(request, timeout=30.0) as response:
                release = json.load(response)
        except urllib.error.HTTPError as exc:
            raise ManagerError(
                f"llama.cpp release {tag!r} not found on GitHub (HTTP {exc.code}) - "
                f"v-tags ship no binaries; use a b-build like {self.DEFAULT_VERSION}"
            ) from exc

        # Find macOS ARM64 asset. The exact llama-b{N}-bin-... name is preferred, so a re-uploaded
        # or extra-pattern asset on the same release can never be downloaded by mistake.
        wanted = PLATFORM_ASSET_PATTERN.replace("*", version.lstrip("bv"))
        asset_url = None
        for asset in release.get("assets", []):
            name = asset.get("name", "")
            if name == wanted:
                asset_url = asset.get("browser_download_url")
                break
            if asset_url is None and fnmatch.fnmatch(name, PLATFORM_ASSET_PATTERN):
                asset_url = asset.get("browser_download_url")

        if not asset_url:
            raise ManagerError(f"No macOS ARM64 asset found for llama.cpp {version}")

        self._download_extract_flatten(asset_url, target, version=version)

    def _download_extract_flatten(self, asset_url: str, target: Path, *, version: str = "",
                                  expected_sha256: str | None = None) -> None:
        """Download asset_url into target and flatten so target/llama-server exists. A failed
        run — download, sha256 mismatch, unpack OR layout — must leave neither a half-extracted
        target dir (install_version treats any existing target as installed) nor a leaked temp
        file. expected_sha256 pins the bytes when the source carries a manifest; hex digests
        compare case-insensitively."""
        import tempfile
        tmp_name = None
        try:
            with tempfile.NamedTemporaryFile(suffix=".tar.gz", delete=False) as tmp:
                tmp_name = tmp.name
            urllib.request.urlretrieve(asset_url, tmp_name)
            if expected_sha256 is not None:
                actual = self.sha256_file(Path(tmp_name))
                if actual.lower() != expected_sha256.lower():
                    raise ManagerError(
                        f"llama.cpp asset sha256 mismatch: expected {expected_sha256}, got {actual} "
                        f"- refusing to install {asset_url}")
            shutil.unpack_archive(tmp_name, target)

            # The tarball nests everything in llama-b{N}/; flatten so target/llama-server
            # exists. INSIDE the try: a wrong-layout extract must clean up like a failed
            # download — install_version treats any existing target as installed.
            nested = [d for d in target.iterdir() if d.is_dir() and d.name.startswith("llama-b")]
            if not (target / "llama-server").exists():
                if len(nested) != 1:
                    raise ManagerError(
                        f"unexpected archive layout for llama.cpp {version or target.name}: "
                        f"expected exactly one nested llama-b*/ dir, found {[d.name for d in nested]}"
                    )
                for item in nested[0].iterdir():
                    shutil.move(str(item), target / item.name)
                nested[0].rmdir()

            # Ensure llama-server is executable
            server = target / "llama-server"
            if server.exists():
                server.chmod(0o755)
            if expected_sha256 is not None:  # install-time provenance, not a re-hash of today's bytes
                (target / PIN_MARKER).write_text(expected_sha256.lower() + "\n")
        except Exception:
            shutil.rmtree(target, ignore_errors=True)
            raise
        finally:
            if tmp_name is not None:
                os.unlink(tmp_name)

    # ---- Pinned-manifest lane (LA_LLAMACPP_SOURCE=manifest; plan 2026-12-14 §2) ----

    def _source(self) -> str:
        """The configured release lane. A set-but-unknown value aborts — never a silent
        fallthrough to github (explicit overrides fail loudly)."""
        source = os.environ.get(SOURCE_ENV_VAR, "github")
        if source not in ("github", "manifest"):
            raise ManagerError(f"{SOURCE_ENV_VAR}={source!r} is not one of: github, manifest")
        return source

    def fetch_manifest(self) -> dict:
        """Fetch and parse Atomic's pinned release manifest; fail closed on anything malformed."""
        request = urllib.request.Request(
            MANIFEST_URL,
            headers={"Accept": "application/json", "User-Agent": "local-agents-backend-manager/1"},
        )
        try:
            with urllib.request.urlopen(request, timeout=15.0) as response:
                manifest = json.load(response)
        except (OSError, ValueError) as exc:
            raise ManagerError(f"could not retrieve the llama.cpp pinned manifest: {exc}") from exc
        if not isinstance(manifest, dict) or not isinstance(manifest.get("releases"), list):
            raise ManagerError("llama.cpp pinned manifest is malformed: no releases list")
        return manifest

    def manifest_release(self, version: str, manifest: dict | None = None) -> dict | None:
        """The manifest entry for `version` (b-prefix agnostic), or None."""
        if manifest is None:
            manifest = self.fetch_manifest()
        want = version.lstrip("bv")
        for release in manifest["releases"]:
            if release.get("tag", "").lstrip("bv") == want:
                return release
        return None

    @staticmethod
    def _manifest_platform_asset(release: dict) -> dict:
        """The release's pinned macOS-ARM64 asset: the EXACT llama-b{N}-bin-macos-arm64 name,
        and ONLY an approved, sha256-pinned one. A stray pattern-match asset from another
        build (even approved) never substitutes, and `candidate` fails closed."""
        tag = release.get("tag", "")
        wanted = PLATFORM_ASSET_PATTERN.replace("*", tag.lstrip("bv"))
        asset = next((a for a in release.get("assets", [])
                      if isinstance(a, dict) and a.get("name") == wanted), None)
        if asset is None or asset.get("validation") != "approved" or not asset.get("sha256"):
            raise ManagerError(f"no approved sha256-pinned macOS-ARM64 asset for {tag or 'release'} "
                               f"in the pinned manifest")
        return asset

    def get_manifest_versions(self, core_version: str | None = None) -> list[str]:
        """Versions in the pinned manifest with an approved macOS-ARM64 asset, newest first.

        core_version=None (the default) applies no core gate: free-agents is not an Atomic
        Chat core — its serve-flag compatibility is verified per pin (plan 2026-12-14 §1) —
        so the registry's min_core_version coupling to Atomic cores does not apply. A caller
        that models a core passes its version; releases gated above it are hidden, and an
        unparseable gate hides the release rather than guessing (fail closed)."""
        gate_re = re.compile(r"^\d+(?:\.\d+)*$")
        if core_version is not None and not gate_re.fullmatch(core_version):
            raise ManagerError(f"core_version {core_version!r} is not a dotted numeric version")
        found = []
        for release in self.fetch_manifest()["releases"]:
            # The release's pinned binary is its EXACT llama-b{N}-bin-macos-arm64 asset; a
            # stray pattern-match asset from another build (even approved) never substitutes.
            wanted = PLATFORM_ASSET_PATTERN.replace("*", release.get("tag", "").lstrip("bv"))
            exact = next((a for a in release.get("assets", [])
                          if isinstance(a, dict) and a.get("name") == wanted), None)
            if exact is None or exact.get("validation") != "approved" or not exact.get("sha256"):
                continue
            gate = str(release.get("min_core_version", ""))
            if core_version is not None:
                if not gate_re.fullmatch(gate):
                    continue
                # zero-pad so 0.24 satisfies a 0.24.0 gate ((0, 24) < (0, 24, 0) would hide it)
                gate_key = [int(p) for p in gate.split(".")]
                core_key = [int(p) for p in core_version.split(".")]
                width = max(len(gate_key), len(core_key))
                gate_key += [0] * (width - len(gate_key))
                core_key += [0] * (width - len(core_key))
                if gate_key > core_key:
                    continue
            tag = release.get("tag", "").lstrip("bv")
            if VERSION_RE.fullmatch(tag):
                found.append(tag)
        return sorted(set(found), key=self.version_key, reverse=True)

    def _install_from_manifest(self, version: str, *, dry_run: bool = False) -> BackendInfo:
        """Install `version` from the pinned mirror (download_base/<tag>/<asset>), sha256
        verified against the manifest before unpack. Brew is deliberately bypassed: the lane
        exists for byte-parity with the pinned asset, and the formula installs its own version."""
        manifest = self.fetch_manifest()
        release = self.manifest_release(version, manifest)
        if release is None:
            newest = manifest["releases"][0].get("tag", "?") if manifest["releases"] else "?"
            raise ManagerError(f"llama.cpp {version!r} is not in the pinned manifest "
                               f"({len(manifest['releases'])} releases, newest {newest})")
        asset = self._manifest_platform_asset(release)
        url = f"{str(manifest.get('download_base', '')).rstrip('/')}/{release['tag']}/{asset['name']}"
        target = self.home / ".local" / "llama-cpp" / version
        if dry_run:
            return BackendInfo(
                name=self.BACKEND_NAME, version=version, path=str(target), status="dry_run",
                metadata={"method": "manifest", "asset": asset["name"],
                          "sha256": asset["sha256"], "url": url})
        target.parent.mkdir(parents=True, exist_ok=True)
        if target.exists():
            # An existing dir may hold github-lane (ggml-org) bytes; only the pin marker proves
            # it is this manifest's asset. Unmarked/mismatched: refuse, never silently "validate".
            marker = target / PIN_MARKER
            try:
                pinned = marker.read_text().strip().lower() if marker.is_file() else None
            except OSError as exc:
                raise ManagerError(
                    f"{target}: cannot read its {PIN_MARKER} ({exc}) - remove it and re-run "
                    f"to get the pinned bytes")
            if pinned != asset["sha256"].lower():
                state = ("no marker" if pinned is None
                         else "an empty marker" if not pinned else f"found {pinned}")
                raise ManagerError(
                    f"{target} was not installed from this manifest's sha256 pin "
                    f"({asset['sha256']}; {state}) - remove it and re-run "
                    f"to get the pinned bytes")
            return self.validate_environment(version)
        self._download_extract_flatten(url, target, version=version, expected_sha256=asset["sha256"])
        return self.validate_environment(version)

    def _validate_candidates(self, version: str) -> list[Path]:
        """Where llama-server may legitimately live, brew first (the user's preference), then the
        historical GitHub unpack. Both must validate: a machine that already installed via GitHub
        has a working binary, and preferring brew must not orphan it. The manifest lane validates
        ONLY its own unpack: it exists for byte-parity, and brew's binary is not those bytes."""
        if self._source() == "manifest":
            return [self.home / ".local" / "llama-cpp" / version / "llama-server"]
        out = []
        if self.brew_available():
            out.append(self.brew_prefix() / "llama-server")
        out.append(self.home / ".local" / "llama-cpp" / version / "llama-server")
        return out

    def validate_environment(self, version: str) -> BackendInfo:
        server = next((p for p in self._validate_candidates(version)
                       if p.exists() and os.access(p, os.X_OK)), None)
        if server is None:
            raise ManagerError(
                f"llama-server not found or not executable in: "
                f"{', '.join(str(p) for p in self._validate_candidates(version))}")

        result = self.run_command([str(server), "--version"], capture=True)

        return BackendInfo(
            name=self.BACKEND_NAME,
            version=version,
            path=str(server.parent),
            status="validated",
            metadata={
                "binary_path": str(server),
                "version_output": result.stdout.strip(),
                "validated_at": datetime.now(timezone.utc).isoformat(),
            }
        )

    # Helper methods
    def cache_root(self) -> Path:
        return self.home / ".cache" / "local-agents" / "llama-cpp-manager"