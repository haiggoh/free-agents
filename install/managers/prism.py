#!/usr/bin/env python3
"""PrismML Backend Manager — plan 2026-12-14 M3: a manifest-lane engine for ternary GGUFs.

PrismML (upstream PrismML-Eng/llama.cpp, a llama.cpp fork) builds the quants/ternaries the
vanilla engine cannot read — the registry's capabilities read q1_0/q2_0_g64/pq2_0/ptq1_0/
hadamard/vision. Verified live 2026-12-17: the Atomic registry carries 10 releases, ALL with a
sha256-pinned macos-arm64 asset, and the approval gate is the same approved|candidate split the
llama.cpp manifest lane uses.

This manager is the engine half only: it installs/validates the binaries. The MODEL half
(Bonsai GGUFs — the on-disk ~/.models/Ternary-Bonsai-27B-mlx-2bit is MLX safetensors, not what
PrismML reads) and the serve wiring are recorded in the plan as the next units.

shortcut: this duplicates llama_cpp.py's T4 manifest lane instead of extracting a shared mixin,
to avoid refactoring a shipped, reviewed manager mid-release. Upgrade when the registry schema
changes again and once a third manifest backend joins: extract a ManifestSourceMixin
(fetch/select/download-verify/unpack/reuse-marker, per-class URL + asset pattern + target dir)
into install/managers/mixins/ and have both managers use it.
"""

from __future__ import annotations

import json
import os
import http.client
import re
import shutil
import tarfile
import urllib.error
import urllib.request
from pathlib import Path
from typing import Any

from .base import BackendInfo, BackendManager, ManagerError
from . import register_manager

MANIFEST_URL = ("https://raw.githubusercontent.com/AtomicBot-ai/atomic-chat-conf/main/"
                "backends/atomic-prism-manifest.json")
PLATFORM_ASSET_PATTERN = "llama-prism-*-bin-macos-arm64.tar.gz"
PIN_MARKER = ".pinned-sha256"  # same filename as the llama.cpp lane's marker (same contract)
UPSTREAM_REPO = "PrismML-Eng/llama.cpp"


@register_manager
class PrismManager(BackendManager):
    BACKEND_NAME = "prism"
    VENV_PREFIX = "prism"  # binary install, not venv
    PACKAGE_NAME = "prism"
    PYPI_URL = ""  # registry lane only (no PyPI distribution)
    VERSION_RE = re.compile(r"^b(\d+)$")  # prism builds: b12368 (the tag's prism- prefix and
    #                                        the -commit suffix are registry locators, not versions)
    PLATFORM_ASSET_PATTERN = PLATFORM_ASSET_PATTERN
    VERSION_OPS = ("remove",)  # promote arrives with the serve wiring; SUPPORTS_VENV_REMOVE: binary

    def version_key(self, value: str) -> tuple:
        match = self.VERSION_RE.fullmatch(value)
        if not match:
            raise ValueError(value)
        return (int(match.group(1)),)

    def install_target(self, version: str) -> Path:
        return self.home / ".local" / "prism" / version

    # ---- the registry (schema pinned; extra keys ignored, a missing ones-object fails loud)

    def fetch_manifest(self) -> dict:
        request = urllib.request.Request(
            MANIFEST_URL, headers={"Accept": "application/json",
                                    "User-Agent": "local-agents-backend-manager/1"})
        try:
            with urllib.request.urlopen(request, timeout=30.0) as response:
                manifest = json.load(response)
        except (urllib.error.URLError, OSError, json.JSONDecodeError) as exc:
            raise ManagerError(f"could not retrieve the PrismML manifest: {exc}") from exc
        if not isinstance(manifest, dict) or not isinstance(manifest.get("releases"), list):
            raise ManagerError("the PrismML manifest has no releases object")
        return manifest

    @staticmethod
    def _approved_macos_asset(release: dict) -> dict | None:
        # the release's pinned binary is its EXACT llama-prism-<build>-bin-macos-arm64 asset; a
        # stray pattern-match asset from another build never substitutes. The registry tags are
        # prism-<build>-<commit>, so the pattern's prism- prefix is stripped from the tag first.
        tag = str(release.get("tag", ""))
        wanted = PLATFORM_ASSET_PATTERN.replace("*", tag.removeprefix("prism-"))
        asset = next((a for a in release.get("assets", [])
                      if isinstance(a, dict) and a.get("name") == wanted), None)
        if asset is None or asset.get("validation") != "approved" or not asset.get("sha256"):
            return None
        return asset

    def _manifest_platform_asset(self, release: dict, tag: str) -> dict:
        asset = self._approved_macos_asset(release)
        if asset is None:
            raise ManagerError(
                f"no approved sha256-pinned macOS-ARM64 asset for {tag or 'release'} "
                f"in the PrismML manifest")
        return asset

    def get_manifest_versions(self, core_version: str | None = None) -> list[str]:
        """Versions with an approved macOS-ARM64 asset, newest first. core_version=None applies
        no gate: free-agents is not an Atomic Chat core (the same call the llama.cpp lane makes —
        its serve-flag compatibility is verified per pin), so the registry's min_core_version
        coupling to Atomic cores does not apply."""
        gate_re = re.compile(r"^\d+(?:\.\d+)*$")
        if core_version is not None and not gate_re.fullmatch(core_version):
            raise ManagerError(f"core_version {core_version!r} is not a dotted numeric version")
        found: list[str] = []
        for release in self.fetch_manifest()["releases"]:
            tag = str(release.get("tag", ""))
            match = re.fullmatch(r"prism-(b\d+)-[0-9a-f]+", tag)
            if not match:
                continue
            build = match.group(1)
            try:
                asset = self._manifest_platform_asset(release, tag)
            except ManagerError:
                continue
            if not asset:
                continue
            gate = str(release.get("min_core_version", "") or "")
            if core_version is not None and gate:
                # an empty/missing gate is UNCONSTRAINED — never a hidden release
                if not gate_re.fullmatch(gate):
                    continue  # a MALFORMED gate hides the release (fail closed)
                gate_key = [int(p) for p in gate.split(".")]
                core_key = [int(p) for p in core_version.split(".")]
                width = max(len(gate_key), len(core_key))
                gate_key += [0] * (width - len(gate_key))
                core_key += [0] * (width - len(core_key))
                if gate_key > core_key:
                    continue
            found.append(build)
        return sorted(set(found), key=self.version_key, reverse=True)

    def get_available_versions(self, include_prereleases: bool = False) -> list[str]:
        return self.get_manifest_versions()

    def get_latest_version(self, include_prereleases: bool = False) -> str:
        versions = self.get_manifest_versions()
        if not versions:
            raise ManagerError("PrismML manifest lists no approved macos-arm64 release")
        return versions[0]

    def get_installed_versions(self) -> list[str]:
        root = self.home / ".local" / "prism"
        if not root.is_dir():
            return []
        return sorted((p.name for p in root.iterdir()
                       if p.is_dir() and self.VERSION_RE.fullmatch(p.name)),
                      key=self.version_key, reverse=True)

    def get_packages_to_check(self) -> list[str]:
        return []  # a binary install: nothing on PyPI to audit

    def remove_version(self, version: str, *, yes: bool = False, repo: Path | None = None,
                       home: Path | None = None, dry_run: bool = False) -> None:
        """Remove one install directory — the real path this backend installs into
        (~/.local/prism/<version>), NOT the base's default ~/.venvs/prism-<version> (a path
        this backend never writes: the base's remove would report success while the directory
        stayed on disk and kept listing — review 0.87.4 finding 10, Critical)."""
        self.require_version(version)
        target = self.install_target(version)
        if not target.exists():
            raise ManagerError(f"prism {version} is not installed ({target} does not exist)")
        if dry_run:
            return None
        shutil.rmtree(target)

    # ---- install: the T4 manifest lane, prism constants

    def install_version(self, version: str, *, dry_run: bool = False, **_kw: Any) -> BackendInfo:
        self.require_version(version)
        manifest = self.fetch_manifest()
        matches = [r for r in manifest["releases"]
                   if re.fullmatch(rf"prism-{re.escape(version)}-[0-9a-f]+",
                                   str(r.get("tag", "")))]
        # a candidate release with the same build number must not shadow the approved one
        # (review 0.87.4 finding 1), and among several approved ones the NEWEST published
        # wins (finding 1 of the 0.88.3 round: "first in list order" can pick the older commit)
        release = next(iter(sorted(
            (r for r in matches if self._approved_macos_asset(r) is not None),
            key=lambda r: str(r.get("published_at", "")), reverse=True)), None)
        if release is None:
            newest = manifest["releases"][0].get("tag", "?") if manifest["releases"] else "?"
            raise ManagerError(f"PrismML {version!r} is not in the pinned manifest "
                               f"({len(manifest['releases'])} releases, newest {newest})")
        tag = str(release["tag"])
        asset = self._manifest_platform_asset(release, tag)
        url = f"{str(manifest.get('download_base', '')).rstrip('/')}/{tag}/{asset['name']}"
        expected_sha256 = str(asset["sha256"]).lower()
        target = self.install_target(version)
        if dry_run:
            return BackendInfo(
                name=self.BACKEND_NAME, version=version, path=str(target), status="dry_run",
                metadata={"method": "manifest", "upstream": UPSTREAM_REPO, "asset": asset["name"],
                          "capabilities": release.get("capabilities", []),
                          "sha256": expected_sha256, "url": url})

        target.parent.mkdir(parents=True, exist_ok=True)
        if target.exists():
            # an existing dir may hold other bytes; only the pin marker proves it is THIS asset
            marker = target / PIN_MARKER
            try:
                pinned = marker.read_text().strip().lower() if marker.is_file() else None
            except OSError as exc:
                raise ManagerError(
                    f"{target}: cannot read its {PIN_MARKER} ({exc}) - remove it and re-run "
                    f"to get the pinned bytes") from exc
            if pinned != expected_sha256:
                state = ("no marker" if pinned is None
                         else "an empty marker" if not pinned else f"found {pinned}")
                raise ManagerError(
                    f"{target} was not installed from this manifest's sha256 pin "
                    f"({expected_sha256}; {state}) - remove it and re-run to get the pinned bytes")
            return self.validate_environment(version)

        download = self.cache_root() / "downloads" / asset["name"]
        self._download(url, download, expected_sha256)
        try:
            self._extract_flatten(download, target)
            receipt = self.validate_environment(version)   # BEFORE the marker, so a failed
            (target / PIN_MARKER).write_text(expected_sha256 + "\n")  # validation cleans up
        except BaseException:
            # a failed install leaves nothing behind: no half-built dir, and never a marker
            # on bytes whose binary could not run (review 0.87.4 finding 2 — the wedge).
            # BaseException (not just Exception) so an interrupt also cleans — Ctrl-C mid-
            # extract otherwise leaves an unmarked dir; rmtree swallows OSErrors (an
            # unreadable subdir may survive; the retry then fails closed on the missing
            # marker, so the worst case is a loud retry, never a silent wedge).
            shutil.rmtree(target, ignore_errors=True)
            raise
        finally:
            download.unlink(missing_ok=True)
        return receipt

    def _download(self, url: str, dest: Path, expected_sha256: str) -> None:
        """Fetch url and verify sha256 BEFORE anything unpacks; a mismatch leaves nothing."""
        import hashlib
        dest.parent.mkdir(parents=True, exist_ok=True)
        digest = hashlib.sha256()
        tmp = dest.with_suffix(dest.suffix + ".part")
        try:
            request = urllib.request.Request(
                url, headers={"User-Agent": "local-agents-backend-manager/1"})
            with urllib.request.urlopen(request, timeout=120.0) as response, \
                    open(tmp, "wb") as handle:
                while True:
                    chunk = response.read(65536)
                    if not chunk:
                        break
                    digest.update(chunk)
                    handle.write(chunk)
        except (urllib.error.URLError, http.client.HTTPException, OSError) as exc:
            tmp.unlink(missing_ok=True)
            raise ManagerError(f"could not download {url}: {exc}") from exc
        if digest.hexdigest().lower() != expected_sha256:
            tmp.unlink(missing_ok=True)
            raise ManagerError(
                f"sha256 mismatch for {url}: expected {expected_sha256}, got "
                f"{digest.hexdigest().lower()} — the pinned bytes did not arrive, nothing "
                f"was unpacked")
        os.replace(tmp, dest)

    def _extract_flatten(self, archive: Path, target: Path) -> None:
        """Unpack the tarball and flatten the single nested llama-prism-*/ dir so the engine
        binaries land under target (the llama.cpp lane's convention). macOS quirks are
        normalized away (__MACOSX metadata, ./ prefixes), symlinks are preserved when their
        target stays inside the install, and each member carries its own mode (review 0.87.4
        findings 6-8)."""
        target.mkdir(parents=True, exist_ok=True)
        inside = target.resolve()
        with tarfile.open(archive) as tar:
            named: list[tuple[str, Any]] = []
            for member in tar.getmembers():
                name = member.name
                while name.startswith("./"):
                    name = name[2:]                       # a leading ./ must not read as a dir
                if name == "__MACOSX" or name.startswith("__MACOSX/"):
                    continue                              # AppleDouble metadata: not the bundle
                named.append((name, member))
            nested = sorted({n.split("/")[0] for n, _m in named if "/" in n})
            if len(nested) != 1:
                raise ManagerError(
                    f"unexpected PrismML archive layout for {archive.name}: expected exactly "
                    f"one nested dir, found {nested}")
            prefix = nested[0]
            pending: list[tuple[Any, str, str]] = []
            for name, member in named:
                if not name.startswith(f"{prefix}/"):
                    continue
                rel = name[len(prefix) + 1:]
                # zip-slip guard (review 0.87.4 finding 5): a member's post-prefix path may be
                # ABSOLUTE ("<prefix>//etc/..." -> "/etc/..." — Path(target) / "/etc" DISCARDS
                # target) or carry `..`; both are skipped, and the resolved destination must
                # still live inside the target.
                if not rel or rel.startswith("/") or ".." in Path(rel).parts:
                    continue
                out = target / rel
                if not out.resolve().is_relative_to(inside):
                    continue
                if member.issym():
                    link = member.linkname                   # dylib symlinks: preserved when
                    if link.startswith("/"):                 # they stay inside the install
                        continue                            # (an absolute target is an escape)
                    out.parent.mkdir(parents=True, exist_ok=True)
                    if not (out.parent / link).resolve().is_relative_to(inside):
                        continue
                    out.symlink_to(link)
                elif member.islnk():
                    # the tar's linkname carries the PREFIX; the on-disk layout is flattened,
                    # so strip it before resolving (0.88.3 finding 4 — the old raw match made
                    # every hardlink a silent drop). The link is DEFERRED to the second pass:
                    # its source may appear later in the member order.
                    pending.append((out, rel, member.linkname))
                elif member.isfile():
                    out.parent.mkdir(parents=True, exist_ok=True)
                    extracted = tar.extractfile(member)
                    if extracted is None:
                        continue
                    with open(out, "wb") as fh:            # streamed, not read() whole
                        shutil.copyfileobj(extracted, fh)
                    out.chmod(member.mode & 0o777)         # the tar's mode, not the umask
        for out, rel, linkname in pending:
            # the deferred hardlinks: the source (prefix-stripped) must exist inside the
            # install and the destination must stay contained
            src_rel = linkname
            if src_rel.startswith(f"{prefix}/"):
                src_rel = src_rel[len(prefix) + 1:]
            elif src_rel.startswith(prefix):
                src_rel = src_rel[len(prefix):].lstrip("/")
            src_file = target / src_rel
            if not src_rel or src_rel.startswith("/") or ".." in Path(src_rel).parts:
                continue
            if not (src_file.exists() and src_file.resolve().is_relative_to(inside)):
                continue
            out.parent.mkdir(parents=True, exist_ok=True)
            if not out.exists():
                os.link(src_file, out)
        for server in (target / "llama-server", target / "bin" / "llama-server"):
            if server.exists():
                server.chmod(0o755)

    def _server_binary(self, version: str) -> Path:
        # the upstream release packs them as <root>/bin/llama-server (mac-arm64 bundles do);
        # a flat <root>/llama-server is accepted so a layout surprise still resolves.
        target = self.install_target(version)
        return next((p for p in (target / "bin" / "llama-server", target / "llama-server")
                     if p.exists()), target / "bin" / "llama-server")

    def validate_environment(self, version: str) -> BackendInfo:
        server = self._server_binary(version)
        if not (server.exists() and os.access(server, os.X_OK)):
            raise ManagerError(f"llama-server not found in the prism install: {server}")
        self.run_command([str(server), "--version"], capture=True)
        # Hermetic: validation never touches the network (the dry-run already reports the
        # release's capabilities from the manifest fetch it just did).
        return BackendInfo(
            name=self.BACKEND_NAME, version=version, path=str(server.parent),
            status="validated", metadata={"binary": str(server)},
        )