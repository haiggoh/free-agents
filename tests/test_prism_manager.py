#!/usr/bin/env python3
"""Tests for PrismManager — plan 2026-12-14 M3: a manifest-lane engine for ternary/quantized GGUFs.

PrismML (upstream PrismML-Eng/llama.cpp — a llama.cpp fork) ships macos-arm64 assets in the
Atomic registry (verified live 2026-12-17: 10 releases, all with macos-arm64, sha256-pinned,
validation approved|candidate). The manager mirrors llama_cpp's T4 manifest lane: exact-tag
asset, approved-only, sha256 verified BEFORE unpack, pin marker on the install dir.
"""

import io
import json
import sys
import tarfile
from pathlib import Path
from unittest.mock import MagicMock, PropertyMock, patch

sys.path.insert(0, str(Path(__file__).parent.parent / "install"))

import pytest

from managers import get_manager, get_manager_instance, list_managers
from managers.base import ManagerError
from managers.prism import PrismManager


@pytest.fixture
def mgr(tmp_path):
    m = PrismManager()
    with patch.object(type(m), "home", new_callable=PropertyMock, return_value=tmp_path):
        yield m


def _manifest(newest_build="b12368", sha="a" * 64, validation="approved"):
    tag = f"prism-{newest_build}-cefef7c"
    return {
        "download_base": "https://example.invalid/prism",
        "releases": [
            {"tag": tag, "commit": "cefef7c", "published_at": "2026-12-10T15:06:53Z",
             "min_core_version": "0.25.5",
             "capabilities": ["q1_0", "pq2_0"],
             "assets": [{"backend": "macos-arm64",
                         "name": f"llama-{tag}-bin-macos-arm64.tar.gz",
                         "size": 13480696, "sha256": sha, "validation": validation}]},
        ],
    }


def test_prism_manager_registration():
    assert "prism" in list_managers()
    assert get_manager("prism") is PrismManager
    mgr = get_manager_instance("prism")
    assert mgr.BACKEND_NAME == "prism"
    assert "llama-prism" in mgr.PLATFORM_ASSET_PATTERN


def test_prism_manifest_versions_latest_approved_asset(mgr):
    with patch.object(mgr, "fetch_manifest", return_value=_manifest()):
        versions = mgr.get_manifest_versions()
    assert versions == ["b12368"], versions


def test_prism_candidate_assets_are_not_listed(mgr):
    with patch.object(mgr, "fetch_manifest", return_value=_manifest(validation="candidate")):
        assert mgr.get_manifest_versions() == [], "candidate assets must not be offered"


def test_prism_install_dry_run_reports_the_pinned_asset(mgr):
    with patch.object(mgr, "fetch_manifest", return_value=_manifest()):
        info = mgr.install_version("b12368", dry_run=True)
    assert info.status == "dry_run"
    assert info.metadata["asset"] == "llama-prism-b12368-cefef7c-bin-macos-arm64.tar.gz"
    assert info.metadata["sha256"] == "a" * 64
    assert "example.invalid/prism" in info.metadata["url"]


def test_prism_install_verifies_sha256_before_unpack(mgr):
    target = mgr.install_target("b12368")
    sha = _sha256_of(b"prism-bytes")

    # the transport, not the verifier: the REAL _download runs (sha256 + tmp + rename), so the
    # mismatch case exercises the actual refusal instead of a mock's silence
    class _Resp:
        def __init__(self, data):
            self._data = io.BytesIO(data)

        def read(self, size=-1):
            return self._data.read(size)

        def __enter__(self):
            return self

        def __exit__(self, *exc):
            return False

    def transport(request, timeout=None):
        return _Resp(b"prism-bytes")

    def fake_extract(archive, target):   # the real one creates the target tree
        Path(target).mkdir(parents=True, exist_ok=True)
        (Path(target) / "bin").mkdir(exist_ok=True)
        (Path(target) / "bin" / "llama-server").write_text("#!/bin/sh\n")
        return True

    manifest = _manifest(sha=sha)
    with patch.object(mgr, "fetch_manifest", return_value=manifest), \
         patch("managers.prism.urllib.request.urlopen", side_effect=transport), \
         patch.object(mgr, "_extract_flatten", side_effect=fake_extract) as ex, \
         patch.object(mgr, "validate_environment", return_value=MagicMock()):
        mgr.install_version("b12368")
    assert ex.call_count == 1, "a verified sha256 must unpack"
    assert (target / ".pinned-sha256").exists(), "the pin marker must be written"

    # a MISMATCHED sha must refuse before ANY unpack, and leave no half-built install
    mangled = dict(manifest)
    mangled["releases"] = [dict(manifest["releases"][0],
                                assets=[dict(manifest["releases"][0]["assets"][0],
                                             sha256="b" * 64)])]
    import shutil as _shutil
    _shutil.rmtree(target, ignore_errors=True)
    with patch.object(mgr, "fetch_manifest", return_value=mangled), \
         patch("managers.prism.urllib.request.urlopen", side_effect=transport), \
         patch.object(mgr, "_extract_flatten", side_effect=fake_extract) as ex2, \
         patch.object(mgr, "validate_environment", return_value=MagicMock()):
        with pytest.raises(ManagerError, match="sha256"):
            mgr.install_version("b12368")
    assert ex2.call_count == 0, "a sha mismatch must refuse BEFORE unpack"
    assert not target.exists(), "a refused install leaves no directory behind"


def test_prism_reuse_requires_the_pin_marker(mgr):
    target = mgr.install_target("b12368")
    (target / "bin").mkdir(parents=True)
    (target / "bin" / "llama-server").write_text("#!/bin/sh\n")
    with patch.object(mgr, "fetch_manifest", return_value=_manifest(sha="a" * 64)), \
         patch.object(mgr, "validate_environment", return_value=MagicMock()) as val:
        with pytest.raises(ManagerError, match="was not installed from this manifest"):
            mgr.install_version("b12368")
    assert val.call_count == 0


def test_prism_validate_runs_the_fork_binary(mgr):
    target = mgr.install_target("b12368")
    (target / "bin").mkdir(parents=True)
    server = target / "bin" / "llama-server"
    server.write_text("#!/bin/sh\n")
    server.chmod(0o755)
    with patch.object(mgr, "run_command", return_value=MagicMock(stdout="version: b12368")) as run:
        info = mgr.validate_environment("b12368")
    argv = run.call_args.args[0]
    assert str(target / "bin" / "llama-server") in argv[0]


def _sha256_of(data: bytes) -> str:
    import hashlib
    return hashlib.sha256(data).hexdigest()

def test_prism_extract_skips_path_traversal(mgr, tmp_path):
    # review 0.87.4 finding 5 (Critical): a member whose post-prefix path is ABSOLUTE or carries
    # `..` escapes target — `Path(target) / "/abs"` discards target, so a compromised tarball
    # could overwrite arbitrary files (zip-slip)
    archive = tmp_path / "attack.tar.gz"
    canary_abs = tmp_path / "evil-absolute"
    canary_dots = tmp_path / "evil-dots"

    def add(tar, name, data=b"x"):
        info = tarfile.TarInfo(name=name)
        info.size = len(data)
        tar.addfile(info, __import__("io").BytesIO(data))

    with tarfile.open(archive, "w:gz") as tar:
        add(tar, "llama-prism-b12368-cefef7c/bin/llama-server", b"#!/bin/sh\n")
        add(tar, f"llama-prism-b12368-cefef7c//{canary_abs}")
        add(tar, "llama-prism-b12368-cefef7c/../../evil-dots")

    target = mgr.install_target("b12368")
    mgr._extract_flatten(archive, target)
    assert (target / "bin" / "llama-server").exists(), "the legitimate member still lands"
    assert not canary_abs.exists(), "an absolute post-prefix member must be skipped"
    assert not canary_dots.exists(), "a dot-dot member must be skipped"


def test_prism_remove_version_removes_the_real_install_dir(mgr):
    # review 0.87.4 finding 10 (Critical): VERSION_OPS declares "remove", but the base's
    # default remove_version rmtrees ~/.venvs/prism-<v> — a path this backend never installs
    # into, so `manage-backend remove prism ...` would silently no-op while the listing kept
    # showing the version
    target = mgr.install_target("b12368")
    (target / "bin").mkdir(parents=True)
    (target / "bin" / "llama-server").write_text("#!/bin/sh\n")
    mgr.remove_version("b12368")
    assert not target.exists(), "remove must delete the real install dir"
    assert mgr.get_installed_versions() == [], "a removed version must no longer list"


def test_prism_remove_version_refuses_an_absent_version(mgr):
    from managers.base import ManagerError as _Err

    with pytest.raises(_Err, match="not installed"):
        mgr.remove_version("b99999")
