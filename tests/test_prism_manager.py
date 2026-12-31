#!/usr/bin/env python3
"""Tests for PrismManager — plan 2026-12-14 M3: a manifest-lane engine for ternary/quantized GGUFs.

PrismML (upstream PrismML-Eng/llama.cpp — a llama.cpp fork) ships macos-arm64 assets in the
Atomic registry (verified live 2026-12-17: 10 releases, all with macos-arm64, sha256-pinned,
validation approved|candidate). The manager mirrors llama_cpp's T4 manifest lane: exact-tag
asset, approved-only, sha256 verified BEFORE unpack, pin marker on the install dir.
"""

import io
import json
import os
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


def test_prism_install_skips_a_candidate_shadow_of_the_same_build(mgr):
    # review 0.87.4 finding 1 (High): a candidate release with the same build number, listed
    # FIRST, must not shadow the approved one — a version the listing offers must install
    tag_c = "prism-b12368-aaaa1111"
    tag_a = "prism-b12368-bbbb2222"
    manifest = {"download_base": "https://example.invalid/prism", "releases": [
        {"tag": tag_c, "assets": [{"backend": "macos-arm64",
                                   "name": f"llama-{tag_c}-bin-macos-arm64.tar.gz",
                                   "size": 1, "sha256": "c" * 64, "validation": "candidate"}]},
        {"tag": tag_a, "assets": [{"backend": "macos-arm64",
                                   "name": f"llama-{tag_a}-bin-macos-arm64.tar.gz",
                                   "size": 1, "sha256": "a" * 64, "validation": "approved"}]},
    ]}
    seen_urls = []

    def fake_download(url, dest, expected_sha256=None):
        seen_urls.append(url)
        Path(dest).parent.mkdir(parents=True, exist_ok=True)
        Path(dest).write_bytes(b"prism-bytes")

    def fake_extract(archive, target):
        Path(target).mkdir(parents=True, exist_ok=True)
        (target / "bin").mkdir(exist_ok=True)
        (target / "bin" / "llama-server").write_text("#!/bin/sh\n")
        return True

    with patch.object(mgr, "fetch_manifest", return_value=manifest), \
         patch.object(mgr, "_download", side_effect=fake_download), \
         patch.object(mgr, "_extract_flatten", side_effect=fake_extract), \
         patch.object(mgr, "validate_environment", return_value=MagicMock()):
        mgr.install_version("b12368")
    assert seen_urls and "bbbb2222" in seen_urls[0], \
        f"the install must use the APPROVED release's asset, downloaded: {seen_urls}"


def test_prism_validation_failure_cleans_the_install(mgr):
    # review 0.87.4 finding 2 (High): the marker must not be written before validation — a
    # failed validation must leave no directory that the reuse path would trust forever
    target = mgr.install_target("b12368")
    manifest = _manifest(sha="a" * 64)

    def fake_download(url, dest, expected_sha256=None):
        Path(dest).parent.mkdir(parents=True, exist_ok=True)
        Path(dest).write_bytes(b"prism-bytes")

    def fake_extract(archive, target):
        Path(target).mkdir(parents=True, exist_ok=True)
        (target / "bin").mkdir(exist_ok=True)
        (target / "bin" / "llama-server").write_text("#!/bin/sh\n")
        return True

    with patch.object(mgr, "fetch_manifest", return_value=manifest), \
         patch.object(mgr, "_download", side_effect=fake_download), \
         patch.object(mgr, "_extract_flatten", side_effect=fake_extract), \
         patch.object(mgr, "validate_environment",
                      side_effect=ManagerError("binary cannot run")):
        with pytest.raises(ManagerError):
            mgr.install_version("b12368")
    assert not target.exists(), "a failed validation must clean the install (no poisoned marker)"


def _member(tar, name, data=b"x", mode=0o644):
    import io as _io
    info = tarfile.TarInfo(name=name)
    info.size = len(data)
    info.mode = mode
    tar.addfile(info, _io.BytesIO(data))


def _symlink_member(tar, name, linkname):
    info = tarfile.TarInfo(name=name)
    info.type = tarfile.SYMTYPE
    info.linkname = linkname
    tar.addfile(info)


def test_prism_extract_preserves_symlinks_and_skips_escaping_ones(mgr, tmp_path):
    # review 0.87.4 finding 6 (High): macOS bundles carry dylib symlinks — isfile()-only
    # extraction drops them and the binary dies at dyld load. An ABSOLUTE link target is an
    # escape vector and must be skipped.
    archive = tmp_path / "bundle.tar.gz"
    with tarfile.open(archive, "w:gz") as tar:
        _member(tar, "llama-prism-b12368-cefef7c/bin/llama-server", b"#!/bin/sh\n", mode=0o755)
        _member(tar, "llama-prism-b12368-cefef7c/bin/libggml.dylib", b"dylib-bytes")
        _symlink_member(tar, "llama-prism-b12368-cefef7c/bin/libggml-metal.dylib",
                        "libggml.dylib")                       # relative: keep
        _symlink_member(tar, "llama-prism-b12368-cefef7c/bin/evil.dylib",
                        "/etc/evil-target")                    # absolute: skip
    target = mgr.install_target("b12368")
    mgr._extract_flatten(archive, target)
    assert (target / "bin" / "llama-server").exists()
    assert (target / "bin" / "libggml.dylib").exists()
    metal = target / "bin" / "libggml-metal.dylib"
    assert metal.is_symlink() and os.readlink(metal) == "libggml.dylib", \
        "the relative dylib symlink must be preserved"
    assert not (target / "bin" / "evil.dylib").exists(), "an absolute link target must be skipped"


def test_prism_extract_tolerates_macosx_and_dot_slash(mgr, tmp_path):
    # review 0.87.4 finding 7 (High): __MACOSX metadata dirs and a leading ./ must not break
    # the single-nested-dir flatten assumption
    archive = tmp_path / "macosx.tar.gz"
    with tarfile.open(archive, "w:gz") as tar:
        _member(tar, "__MACOSX/._llama-prism-b12368-cefef7c", b"junk")
        _member(tar, "./llama-prism-b12368-cefef7c/bin/llama-server", b"#!/bin/sh\n", mode=0o755)
    target = mgr.install_target("b12368")
    mgr._extract_flatten(archive, target)
    assert (target / "bin" / "llama-server").exists(), "the ./ prefix must flatten correctly"


def test_prism_extract_preserves_exec_bits(mgr, tmp_path):
    # review 0.87.4 finding 8 (Medium): tar members carry their own mode — ancillary CLI
    # binaries (llama-cli, llama-bench) must stay executable, not drop to the umask default
    archive = tmp_path / "modes.tar.gz"
    with tarfile.open(archive, "w:gz") as tar:
        _member(tar, "llama-prism-b12368-cefef7c/bin/llama-server", b"#!/bin/sh\n", mode=0o755)
        _member(tar, "llama-prism-b12368-cefef7c/bin/llama-cli", b"#!/bin/sh\n", mode=0o755)
    target = mgr.install_target("b12368")
    mgr._extract_flatten(archive, target)
    for name in ("llama-server", "llama-cli"):
        assert os.access(target / "bin" / name, os.X_OK), f"{name} must stay executable"


def test_prism_download_cleans_the_part_file_on_a_truncated_read(mgr, tmp_path):
    # review 0.87.4 finding 3 (Medium): an interrupted stream raises http.client
    # exceptions that are neither URLError nor OSError — the .part file must still be
    # cleaned and the error wrapped
    import http.client as _hc

    class TruncatedResp:
        def __enter__(self):
            return self

        def __exit__(self, *exc):
            return False

        def read(self, size=-1):
            raise _hc.IncompleteRead(b"partial")

    with patch("managers.prism.urllib.request.urlopen", return_value=TruncatedResp()):
        with pytest.raises(ManagerError, match="could not download"):
            mgr._download("https://example.invalid/x.tar.gz", tmp_path / "x.tar.gz",
                          "a" * 64)
    assert not (tmp_path / "x.tar.gz.part").exists(), "the .part file must be cleaned"


def test_prism_an_unconstrained_release_survives_a_core_gate(mgr):
    # review 0.87.4 finding 4 (Medium): a release with NO min_core_version is unconstrained —
    # it must not be dropped when a core_version is passed
    manifest = _manifest()
    del manifest["releases"][0]["min_core_version"]
    with patch.object(mgr, "fetch_manifest", return_value=manifest):
        assert mgr.get_manifest_versions(core_version="0.26.0") == ["b12368"]


def _hardlink_member(tar, name, linkname):
    info = tarfile.TarInfo(name=name)
    info.type = tarfile.LNKTYPE
    info.linkname = linkname
    tar.addfile(info)


def test_prism_extract_links_hardlinks_to_the_flattened_source(mgr, tmp_path):
    # review 0.88.3 finding 4 (Medium): a hardlink member's linkname carries the tar's
    # PREFIX while the on-disk layout is flattened — matching the raw linkname drops the
    # hardlink silently
    archive = tmp_path / "hard.tar.gz"
    prefix = "llama-prism-b12368-cefef7c"
    with tarfile.open(archive, "w:gz") as tar:
        _member(tar, f"{prefix}/bin/libggml.dylib", b"dylib-bytes")
        _hardlink_member(tar, f"{prefix}/bin/libggml-base.dylib", f"{prefix}/bin/libggml.dylib")
    target = mgr.install_target("b12368")
    mgr._extract_flatten(archive, target)
    linked = target / "bin" / "libggml-base.dylib"
    assert linked.exists(), "the hardlink must resolve to the FLATTENED source"
    assert linked.read_bytes() == b"dylib-bytes"


def test_prism_extract_keeps_data_files_non_executable(mgr, tmp_path):
    # review finding 5(ii): the exec-bits claim must anchor against a chmod-everything
    # mutation — a 0o644 member must NOT become executable
    archive = tmp_path / "mixed.tar.gz"
    with tarfile.open(archive, "w:gz") as tar:
        _member(tar, "llama-prism-b12368-cefef7c/bin/llama-server", b"#!/bin/sh\n", mode=0o755)
        _member(tar, "llama-prism-b12368-cefef7c/README.md", b"docs\n", mode=0o644)
    target = mgr.install_target("b12368")
    mgr._extract_flatten(archive, target)
    assert os.access(target / "bin" / "llama-server", os.X_OK)
    assert not os.access(target / "README.md", os.X_OK), \
        "a 0o644 data member must keep the tar's mode, not be chmod +x"


def test_prism_extract_resolves_a_symlink_to_symlink_chain(mgr, tmp_path):
    # review finding 5(iii): libC → libB → libA chains must resolve with every link inside
    prefix = "llama-prism-b12368-cefef7c"
    archive = tmp_path / "chain.tar.gz"
    with tarfile.open(archive, "w:gz") as tar:
        _member(tar, f"{prefix}/bin/libA.dylib", b"real-bytes")
        _symlink_member(tar, f"{prefix}/bin/libB.dylib", "libA.dylib")
        _symlink_member(tar, f"{prefix}/bin/libC.dylib", "libB.dylib")   # symlink to a symlink
    target = mgr.install_target("b12368")
    mgr._extract_flatten(archive, target)
    assert (target / "bin" / "libC.dylib").is_symlink()
    assert (target / "bin" / "libC.dylib").read_text() == "real-bytes", \
        "the chain must resolve through to the real file"


def test_prism_install_prefers_the_newest_approved_of_two_same_build_releases(mgr):
    # review finding 1 (Low): within one build, "first approved in list order" can install the
    # OLDER approved commit — the selection should prefer the newest published
    tag_old = "prism-b12368-aaaa1111"
    tag_new = "prism-b12368-bbbb2222"
    manifest = {"download_base": "https://example.invalid/prism", "releases": [
        {"tag": tag_old, "published_at": "2026-12-01T00:00:00Z",
         "assets": [{"backend": "macos-arm64", "name": f"llama-{tag_old}-bin-macos-arm64.tar.gz",
                     "size": 1, "sha256": "a" * 64, "validation": "approved"}]},
        {"tag": tag_new, "published_at": "2026-12-09T00:00:00Z",
         "assets": [{"backend": "macos-arm64", "name": f"llama-{tag_new}-bin-macos-arm64.tar.gz",
                     "size": 1, "sha256": "b" * 64, "validation": "approved"}]},
    ]}
    seen = []

    def fake_download(url, dest, expected_sha256=None):
        seen.append(url)
        Path(dest).parent.mkdir(parents=True, exist_ok=True)
        Path(dest).write_bytes(b"prism-bytes")

    with patch.object(mgr, "fetch_manifest", return_value=manifest), \
         patch.object(mgr, "_download", side_effect=fake_download), \
         patch.object(mgr, "_extract_flatten",
                      side_effect=lambda a, t: _fake_extract(a, t)), \
         patch.object(mgr, "validate_environment", return_value=MagicMock()):
        mgr.install_version("b12368")
    assert seen and "bbbb2222" in seen[0], f"the NEWEST approved release must win: {seen}"


def _fake_extract(archive, target):
    Path(target).mkdir(parents=True, exist_ok=True)
    (target / "bin").mkdir(exist_ok=True)
    (target / "bin" / "llama-server").write_text("#!/bin/sh\n")
    return True
