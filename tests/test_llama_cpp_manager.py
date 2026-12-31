#!/usr/bin/env python3
"""Tests for LlamaCppManager."""

import sys
from pathlib import Path
from unittest.mock import MagicMock, PropertyMock, patch

# Add install directory to path
sys.path.insert(0, str(Path(__file__).parent.parent / "install"))

import pytest

from managers import get_manager, get_manager_instance, list_managers
from managers.llama_cpp import LlamaCppManager


def test_llama_cpp_manager_registration():
    """Test that LlamaCppManager is registered."""
    assert "llama-cpp" in list_managers()
    mgr_class = get_manager("llama-cpp")
    assert mgr_class is LlamaCppManager
    mgr = get_manager_instance("llama-cpp")
    assert isinstance(mgr, LlamaCppManager)
    assert mgr.BACKEND_NAME == "llama-cpp"
    assert mgr.VENV_PREFIX == "llama-cpp"


def test_llama_cpp_get_installed_versions():
    """Test get_installed_versions returns a list."""
    mgr = LlamaCppManager()
    with patch('subprocess.run') as mock_run:
        mock_run.return_value = MagicMock(returncode=0, stdout="llama.cpp b5000\n")
        versions = mgr.get_installed_versions()
        assert isinstance(versions, list)


def test_llama_cpp_get_available_versions():
    """Only releases carrying the CURRENT asset pattern are listed — an old .zip-named
    release or an assetless v-tag must not be advertised as installable (the listing
    and the installer filter on the same PLATFORM_ASSET_PATTERN)."""
    mgr = LlamaCppManager()
    releases = [
        {"tag_name": "b13304", "prerelease": True, "assets": [{"name": "llama-b13304-bin-macos-arm64.tar.gz"}]},
        {"tag_name": "b5000", "prerelease": False, "assets": [{"name": "llama-b5000-macos-arm64.zip"}]},
        {"tag_name": "v1.1.1", "prerelease": False, "assets": [{"name": "nightly-tag.txt"}]},
    ]
    with patch("urllib.request.urlopen") as mock_urlopen, patch("json.load", return_value=releases):
        mock_response = MagicMock()
        mock_response.__enter__.return_value = mock_response
        mock_urlopen.return_value = mock_response
        versions = mgr.get_available_versions()
    assert versions == ["13304"], versions


def test_llama_cpp_get_packages_to_check():
    """Test get_packages_to_check returns expected packages."""
    mgr = LlamaCppManager()
    packages = mgr.get_packages_to_check()
    assert packages == ["llama-cpp"]


def test_llama_cpp_package_source():
    """Test package source is github_binary."""
    mgr = LlamaCppManager()
    assert mgr.get_package_source("llama-cpp") == "github_binary"


def test_llama_cpp_version_key():
    """Test version_key correctly parses and sorts versions."""
    mgr = LlamaCppManager()
    versions = ["b5000", "b4900", "b4800", "b4700"]
    sorted_versions = sorted(versions, key=mgr.version_key, reverse=True)
    # Should sort by build number descending
    assert sorted_versions == ["b5000", "b4900", "b4800", "b4700"]


def test_llama_cpp_class_attributes():
    """Test that class attributes are correctly set."""
    mgr = LlamaCppManager()
    assert mgr.BACKEND_NAME == "llama-cpp"
    assert mgr.VENV_PREFIX == "llama-cpp"
    assert mgr.DEFAULT_VERSION == "b13171"
    assert mgr.PACKAGE_NAME == "llama-cpp"
    assert mgr.PYPI_URL == ""


def test_llama_cpp_version_key_invalid():
    """Test version_key raises ValueError for invalid versions."""
    mgr = LlamaCppManager()
    with pytest.raises(ValueError):
        mgr.version_key("invalid")


def test_llama_cpp_require_version():
    """Test require_version validates and returns version."""
    mgr = LlamaCppManager()
    assert mgr.require_version("b5000") == "b5000"
    assert mgr.require_version("b4900") == "b4900"

    with pytest.raises(Exception):  # ManagerError
        mgr.require_version("invalid")


def test_llama_cpp_valid_versions():
    """Test valid_versions filters correctly."""
    mgr = LlamaCppManager()
    # Use version format that VERSION_RE expects (no 'b' prefix for the key, or with 'b')
    # The llama.cpp releases on GitHub use tags like "b5000", but the regex expects "5000" or "b5000"
    releases = {}
    for ver in ["5000", "4900", "4800"]:
        releases[ver] = [{"yanked": False}]
    releases["4700"] = [{"yanked": True}]

    versions = mgr.valid_versions(releases, include_prereleases=False)
    assert "5000" in versions or "b5000" in versions
    assert "4700" not in versions  # yanked


if __name__ == "__main__":
    pytest.main([__file__, "-v"])

# --- a Homebrew install is preferred over the GitHub unpack (user decision 2026-10-26) --------
# The manager DETECTS a brew install (get_installed_versions reads `brew list --versions`) but
# install_version() has only ever fetched a GitHub release into ~/.local/llama-cpp/<version>/.
# Two copies could therefore coexist, and `brew upgrade llama.cpp` silently did nothing for the
# backend free-agents actually resolves. The user asked for the brew install to be preferred.


def _brew_ok(stdout="llama.cpp 0.7.0\n"):
    return MagicMock(returncode=0, stdout=stdout, stderr="")


def _brew_absent():
    return MagicMock(returncode=1, stdout="", stderr="No available formula")


@pytest.fixture
def mgr(tmp_path):
    """`home` is a read-only property on BackendManager, so patch it on the CLASS."""
    m = LlamaCppManager()
    with patch.object(type(m), "home", new_callable=PropertyMock, return_value=tmp_path):
        yield m


def test_a_brew_install_is_used_when_brew_has_the_formula(mgr):
    """A machine with brew llama.cpp must not download a GitHub release."""
    with patch("subprocess.run", return_value=_brew_ok()) as run, \
         patch.object(mgr, "validate_environment", return_value=MagicMock()):
        mgr.install_version("0.7.0", dry_run=False)
    argv = [c.args[0] for c in run.call_args_list][0]
    assert "brew" in argv, argv
    assert any("llama.cpp" == a for a in argv), argv
    assert not any("github" in str(a) or "huggingface" in str(a) for a in argv), (
        f"a GitHub fetch must not run when brew can provide it: {argv}")


def test_the_brew_route_targets_the_brew_prefix_not_a_local_unpack(mgr):
    with patch("subprocess.run", return_value=_brew_ok()), \
         patch.object(mgr, "validate_environment", return_value=MagicMock()):
        info = mgr.install_version("0.7.0", dry_run=True)
    assert ".local/llama-cpp/" not in str(info.path), (
        f"the dry run still promised the GitHub unpack path: {info.path}")
    assert info.metadata.get("method") == "homebrew", info.metadata


def test_no_brew_keeps_the_github_route(mgr):
    """The fallback must survive: a user may want a revision brew does not carry."""
    # Stub the manager's own probe rather than subprocess globally: a blanket stub also breaks
    # whatever the download path shells out to, which is not what this test is about.
    with patch.object(mgr, "brew_available", return_value=None), \
         patch.object(type(mgr), "_download_and_extract") as dl, \
         patch.object(mgr, "validate_environment", return_value=MagicMock()):
        mgr.install_version("b9999", dry_run=False)
    assert dl.called, "without brew, the GitHub release must still be fetched"
    target = self_target(mgr, "b9999")
    assert str(target) in str(dl.call_args[0][0]) or target in dl.call_args[0], dl.call_args


def self_target(mgr, version):
    return mgr.home / ".local" / "llama-cpp" / version


def test_validation_accepts_a_github_unpack_when_brew_is_absent(mgr, tmp_path):
    """A machine that installed via GitHub must still validate — preferring brew must not orphan it."""
    t = self_target(mgr, "b1")
    t.mkdir(parents=True)
    (t / "llama-server").write_text("#!/bin/sh\n")
    (t / "llama-server").chmod(0o755)
    with patch.object(mgr, "brew_available", return_value=None), \
         patch.object(mgr, "run_command", return_value=MagicMock(stdout="version: b1\n")):
        info = mgr.validate_environment("b1")
    assert str(t) == info.path, info.path


def test_validation_prefers_the_brew_prefix_when_brew_has_it(mgr, tmp_path):
    """With brew present AND an unpack present, brew wins — the user's stated preference."""
    t = self_target(mgr, "b1")
    t.mkdir(parents=True)
    (t / "llama-server").write_text("#!/bin/sh\n")
    (t / "llama-server").chmod(0o755)
    with patch.object(mgr, "brew_available", return_value="0.7.0"), \
         patch.object(mgr, "run_command", return_value=MagicMock(stdout="version: 0.7.0\n")):
        info = mgr.validate_environment("b1")
    assert info.path == str(mgr.brew_prefix()), info.path
    assert str(t) not in info.path, "the unpack must not win when brew is available"


def test_effective_version_names_what_the_route_installs(mgr):
    """A dry run must not claim b5000 into a Homebrew prefix holding 0.7.0."""
    with patch.object(mgr, "brew_available", return_value="0.7.0"):
        assert mgr.effective_version("b5000") == "0.7.0"
    with patch.object(mgr, "brew_available", return_value=None):
        assert mgr.effective_version("b5000") == "b5000"


def test_the_cli_dry_run_reports_the_effective_version(mgr):
    """The same fact through install-backend.sh: version and target must agree."""
    import json, subprocess, sys
    env = {"PATH": "/usr/bin:/bin", "HOME": "/tmp"}
    r = subprocess.run([sys.executable, "install/manage-backend.py", "--backend", "llama-cpp",
                        "--dry-run", "install", "b5000"],
                       capture_output=True, text=True, cwd=str(Path(__file__).resolve().parents[1]),
                       env=dict(__import__("os").environ, **env))
    # brew may be absent in the harness's PATH; either answer is fine, but they must not disagree.
    if r.returncode == 0 and r.stdout.strip():
        d = json.loads(r.stdout)
        if d["target"] == "/opt/homebrew/bin":
            assert d["version"] == "0.7.0", f"version/target disagree: {d}"


def test_prerelease_b_tags_with_new_asset_names_are_listed():
    """ggml-org flags every b-tag prerelease and names assets llama-bN-bin-macos-arm64.tar.gz."""
    import io, json
    from install.managers import llama_cpp as lc
    body = json.dumps([
        {"tag_name": "b13304", "prerelease": True, "assets": [{"name": "llama-b13304-bin-macos-arm64.tar.gz"}]},
        {"tag_name": "v1.1.1", "prerelease": False, "assets": [{"name": "nightly-tag.txt"}]},
    ]).encode()
    with patch.object(lc.urllib.request, "urlopen", return_value=io.BytesIO(body)):
        assert lc.LlamaCppManager.__new__(lc.LlamaCppManager).get_available_versions() == ["13304"]


def test_version_re_accepts_v_prefix_and_asset_pattern_matches_new_name():
    import fnmatch
    from install.managers import llama_cpp as lc
    assert lc.VERSION_RE.fullmatch("1.1.1") and lc.VERSION_RE.fullmatch("b13171")
    assert fnmatch.fnmatch("llama-b13171-bin-macos-arm64.tar.gz", lc.PLATFORM_ASSET_PATTERN)


# --- pins for the 2026-12-15 review of the asset-sourcing change (step-5 validator, StepFun) ---

def _release_json(assets):
    import json
    return json.dumps({"assets": [{"name": n, "browser_download_url": u} for n, u in assets]}).encode()


def _nested_tarball(path, build="b9999"):
    """A real tar.gz shaped like the upstream asset: everything nested under llama-b{build}/."""
    import tarfile
    nested = f"llama-{build}"
    root = Path(path).parent / f"src-{build}"
    (root / nested).mkdir(parents=True)
    (root / nested / "llama-server").write_text("#!/bin/sh\n")
    with tarfile.open(path, "w:gz") as tf:
        tf.add(root / nested, arcname=nested)
    return str(path)


def test_tag_url_keeps_the_versions_own_prefix(mgr, tmp_path):
    """b13171 and bare 13171 both request tag b13171; v1.1.1 requests v1.1.1 (never bv1.1.1/b1.1.1)."""
    import io
    from install.managers import llama_cpp as lc
    from managers.base import ManagerError
    seen = []
    def fake_urlopen(req, timeout=None):
        seen.append(req.full_url)
        return io.BytesIO(_release_json([]))  # assetless release: raises ManagerError after the URL
    with patch.object(lc.urllib.request, "urlopen", side_effect=fake_urlopen):
        for version, want in [("b13171", "/tags/b13171"), ("13171", "/tags/b13171"), ("v1.1.1", "/tags/v1.1.1")]:
            seen.clear()
            with pytest.raises(ManagerError):
                mgr._download_and_extract(version, tmp_path / version)
            assert seen and seen[0].endswith(want), (version, seen)


def test_unknown_tag_raises_managererror_not_raw_http_error(mgr, tmp_path):
    import urllib.error
    from install.managers import llama_cpp as lc
    from managers.base import ManagerError
    def fake_urlopen(req, timeout=None):
        import email.message
        raise urllib.error.HTTPError(req.full_url, 404, "Not Found", email.message.Message(), None)
    with patch.object(lc.urllib.request, "urlopen", side_effect=fake_urlopen):
        with pytest.raises(ManagerError, match="not found"):
            mgr._download_and_extract("v9.9.9", tmp_path / "v9.9.9")


def test_flatten_of_real_nested_tarball(mgr, tmp_path):
    """Delivery-shaped pin: a real llama-bN/-nested tar.gz lands as target/llama-server."""
    import io, shutil
    from install.managers import llama_cpp as lc
    tar = _nested_tarball(tmp_path / "asset.tar.gz", build="b9999")
    release = _release_json([("llama-b9999-bin-macos-arm64.tar.gz", "https://x/asset")])
    target = tmp_path / "b9999"
    with patch.object(lc.urllib.request, "urlopen", return_value=io.BytesIO(release)), \
         patch.object(lc.urllib.request, "urlretrieve", side_effect=lambda url, fname: shutil.copy(tar, fname)):
        mgr._download_and_extract("b9999", target)
    assert (target / "llama-server").exists()
    assert not (target / "llama-b9999").exists()


def test_failed_download_leaves_no_poisoned_target(mgr, tmp_path):
    """A network drop mid-download must remove the partial target dir (install_version treats
    any existing target as installed) instead of poisoning every later install."""
    import io
    from install.managers import llama_cpp as lc
    target = tmp_path / "b9999"
    release = _release_json([("llama-b9999-bin-macos-arm64.tar.gz", "https://x/asset")])
    def boom(url, fname):
        target.mkdir(parents=True)
        (target / "partial").write_text("x")
        raise OSError("network drop")
    with patch.object(lc.urllib.request, "urlopen", return_value=io.BytesIO(release)), \
         patch.object(lc.urllib.request, "urlretrieve", side_effect=boom):
        with pytest.raises(OSError):
            mgr._download_and_extract("b9999", target)
    assert not target.exists(), "half-extracted target dir would poison every later install"


def test_exact_build_asset_preferred_over_other_pattern_matches(mgr, tmp_path):
    import io, shutil
    from install.managers import llama_cpp as lc
    tar = _nested_tarball(tmp_path / "asset.tar.gz", build="b9999")
    release = _release_json([
        ("llama-b9998-bin-macos-arm64.tar.gz", "https://x/9998"),
        ("llama-b9999-bin-macos-arm64.tar.gz", "https://x/9999"),
    ])
    chosen = {}
    def fake_retrieve(url, fname):
        chosen["url"] = url
        shutil.copy(tar, fname)
    with patch.object(lc.urllib.request, "urlopen", return_value=io.BytesIO(release)), \
         patch.object(lc.urllib.request, "urlretrieve", side_effect=fake_retrieve):
        mgr._download_and_extract("b9999", tmp_path / "b9999")
    assert chosen["url"] == "https://x/9999", chosen


def test_get_installed_versions_accepts_bare_numeric_dirs(mgr, tmp_path):
    """A dir created from a stripped listed version ("13171") must be reported too."""
    with patch("subprocess.run", return_value=_brew_absent()):
        (mgr.home / ".local" / "llama-cpp" / "13171").mkdir(parents=True)
        (mgr.home / ".local" / "llama-cpp" / "b9999").mkdir(parents=True)
        versions = mgr.get_installed_versions()
    assert "13171" in versions and "b9999" in versions, versions


# --- T4: pinned-manifest mode (plan 2026-12-14 §2; live registry fetched 2026-12-16) ---------
# LA_LLAMACPP_SOURCE=manifest switches listing AND install to Atomic Chat's public mirror
# (backends/llamacpp-upstream-releases.json): assets re-hosted at download_base/<tag>/<name>,
# each sha256-pinned, validation in {approved, candidate}. Only APPROVED macOS-ARM64 assets
# install; candidate assets, wrong-platform assets and an invalid source env fail closed.

import io as _io
import json as _json
import os as _os
import shutil as _shutil


def _manifest_fixture(real_sha=None):
    """Shape mirrors the live registry (14 b-builds, gates 0.0.0-0.25.5, two validation
    states); four releases here cover the filter axes: approved+platform, candidate-only,
    wrong-platform, older gate."""
    return {
        "schema_version": 1,
        "download_base": "https://mirror.example/download",
        "releases": [
            {"tag": "b13171", "min_core_version": "0.25.5", "assets": [
                {"name": "llama-b13171-bin-macos-arm64.tar.gz",
                 "sha256": real_sha or "a" * 64, "validation": "approved"}]},
            {"tag": "b13132", "min_core_version": "0.24.16", "assets": [
                {"name": "llama-b13132-bin-macos-arm64.tar.gz",
                 "sha256": "b" * 64, "validation": "candidate"}]},
            {"tag": "b12973", "min_core_version": "0.24.15", "assets": [
                {"name": "llama-b12973-bin-ubuntu-arm64.tar.gz",
                 "sha256": "c" * 64, "validation": "approved"}]},
            {"tag": "b12887", "min_core_version": "0.24.1", "assets": [
                {"name": "llama-b12887-bin-macos-arm64.tar.gz",
                 "sha256": "d" * 64, "validation": "approved"}]},
            {"tag": "b12722", "min_core_version": "0.24.0", "assets": [
                {"name": "llama-b12722-bin-macos-arm64.tar.gz",
                 "sha256": "f" * 64, "validation": "approved"}]},
        ],
    }


def _manifest_response(fixture):
    return _io.BytesIO(_json.dumps(fixture).encode())


def test_manifest_mode_lists_approved_platform_versions_only(mgr):
    """The mirror listing keeps the ggml lane's contract: stripped tags, newest first — and
    only releases with an APPROVED macOS-ARM64 asset (candidate fails closed)."""
    from install.managers import llama_cpp as lc
    with patch.dict(_os.environ, {"LA_LLAMACPP_SOURCE": "manifest"}), \
         patch.object(lc.urllib.request, "urlopen", return_value=_manifest_response(_manifest_fixture())):
        assert mgr.get_available_versions() == ["13171", "12887", "12722"]


def test_manifest_core_gate_hides_releases_above_a_given_core(mgr):
    """The gate models an Atomic-core version. free-agents passes none by default (its
    compatibility evidence is the per-pin flag diff), so every approved platform release
    lists; a caller that models a core gets fail-closed filtering above its version."""
    from install.managers import llama_cpp as lc
    with patch.object(lc.urllib.request, "urlopen",
                      side_effect=lambda *a, **k: _manifest_response(_manifest_fixture())):
        assert mgr.get_manifest_versions(core_version="0.24.16") == ["12887", "12722"]
        assert mgr.get_manifest_versions() == ["13171", "12887", "12722"]


def test_an_invalid_source_env_fails_loudly(mgr):
    """An explicit LA_LLAMACPP_SOURCE that is neither route aborts — never a silent github fallback."""
    from managers.base import ManagerError
    with patch.dict(_os.environ, {"LA_LLAMACPP_SOURCE": "manifest-typo"}):
        with pytest.raises(ManagerError, match="LA_LLAMACPP_SOURCE"):
            mgr.get_available_versions()
        with pytest.raises(ManagerError, match="LA_LLAMACPP_SOURCE"):
            mgr.install_version("b13171", dry_run=True)


def test_manifest_fetch_failure_raises_managererror(mgr):
    """Fail closed: an unreachable manifest is an error, never an empty listing."""
    from install.managers import llama_cpp as lc
    from managers.base import ManagerError
    with patch.dict(_os.environ, {"LA_LLAMACPP_SOURCE": "manifest"}), \
         patch.object(lc.urllib.request, "urlopen", side_effect=OSError("dns down")):
        with pytest.raises(ManagerError, match="manifest"):
            mgr.get_available_versions()


def _sha256_of(path):
    import hashlib
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def test_manifest_dry_run_reports_the_pinned_asset(mgr):
    from install.managers import llama_cpp as lc
    with patch.dict(_os.environ, {"LA_LLAMACPP_SOURCE": "manifest"}), \
         patch.object(lc.urllib.request, "urlopen", return_value=_manifest_response(_manifest_fixture())), \
         patch.object(mgr, "brew_available", return_value=None):
        info = mgr.install_version("b13171", dry_run=True)
    assert info.status == "dry_run"
    assert info.metadata.get("method") == "manifest", info.metadata
    assert info.metadata.get("asset") == "llama-b13171-bin-macos-arm64.tar.gz", info.metadata
    assert info.metadata.get("sha256") == "a" * 64, info.metadata
    assert info.metadata.get("url") == \
        "https://mirror.example/download/b13171/llama-b13171-bin-macos-arm64.tar.gz", info.metadata


def test_manifest_install_verifies_sha256_and_lands_llama_server(mgr, tmp_path):
    """Delivery-shaped pin: the mirrored tarball downloads, its bytes are checked against the
    manifest's sha256 pin, and target/llama-server exists after the flatten."""
    from install.managers import llama_cpp as lc
    tar = _nested_tarball(tmp_path / "asset.tar.gz", build="b13171")
    fixture = _manifest_fixture(real_sha=_sha256_of(tar))
    seen = []
    def retrieve(url, fname):
        seen.append(url)
        _shutil.copy(tar, fname)
    with patch.dict(_os.environ, {"LA_LLAMACPP_SOURCE": "manifest"}), \
         patch.object(lc.urllib.request, "urlopen", return_value=_manifest_response(fixture)), \
         patch.object(lc.urllib.request, "urlretrieve", side_effect=retrieve), \
         patch.object(mgr, "brew_available", return_value=None), \
         patch.object(mgr, "run_command", return_value=MagicMock(stdout="version: b13171\n")):
        mgr.install_version("b13171")
    assert seen == ["https://mirror.example/download/b13171/llama-b13171-bin-macos-arm64.tar.gz"], seen
    assert (mgr.home / ".local" / "llama-cpp" / "b13171" / "llama-server").exists()


def test_manifest_install_refuses_a_sha256_mismatch_and_leaves_no_target(mgr, tmp_path):
    """A pin that cannot match the real bytes aborts before unpack, and the failed run must
    not poison the target (install_version treats any existing target as installed)."""
    from install.managers import llama_cpp as lc
    from managers.base import ManagerError
    tar = _nested_tarball(tmp_path / "asset.tar.gz", build="b13171")
    fixture = _manifest_fixture(real_sha="e" * 64)
    target = mgr.home / ".local" / "llama-cpp" / "b13171"
    with patch.dict(_os.environ, {"LA_LLAMACPP_SOURCE": "manifest"}), \
         patch.object(lc.urllib.request, "urlopen", return_value=_manifest_response(fixture)), \
         patch.object(lc.urllib.request, "urlretrieve", side_effect=lambda u, f: _shutil.copy(tar, f)), \
         patch.object(mgr, "brew_available", return_value=None):
        with pytest.raises(ManagerError, match="sha256"):
            mgr.install_version("b13171")
    assert not target.exists(), "a sha-mismatched download must not leave a half-installed target"


def test_manifest_install_bypasses_a_brew_install(mgr, tmp_path):
    """Manifest mode is chosen for byte-parity with the pinned asset — a present brew formula
    (which installs its own version) must not silently take over the request."""
    from install.managers import llama_cpp as lc
    tar = _nested_tarball(tmp_path / "asset.tar.gz", build="b13171")
    fixture = _manifest_fixture(real_sha=_sha256_of(tar))
    seen = []
    def retrieve(url, fname):
        seen.append(url)
        _shutil.copy(tar, fname)
    with patch.dict(_os.environ, {"LA_LLAMACPP_SOURCE": "manifest"}), \
         patch.object(lc.urllib.request, "urlopen", return_value=_manifest_response(fixture)), \
         patch.object(lc.urllib.request, "urlretrieve", side_effect=retrieve), \
         patch.object(mgr, "brew_available", return_value="0.7.0"), \
         patch.object(mgr, "run_command", return_value=MagicMock(stdout="version: b13171\n")):
        info = mgr.install_version("b13171")
    assert seen and "mirror.example" in seen[0], "the mirror download must run even when brew has the formula"
    assert (mgr.home / ".local" / "llama-cpp" / "b13171" / "llama-server").exists()
    assert info.path == str(mgr.home / ".local" / "llama-cpp" / "b13171"), (
        f"validation must describe the pinned bytes, not brew's binary: {info.path}")


def test_manifest_validate_uses_the_unpacked_binary_even_when_brew_has_llama_cpp(mgr, tmp_path):
    """In manifest mode validation must describe the pinned bytes — the brew binary is not
    those bytes, so the brew-first preference is suspended for this lane."""
    t = self_target(mgr, "b13171")
    t.mkdir(parents=True)
    (t / "llama-server").write_text("#!/bin/sh\n")
    (t / "llama-server").chmod(0o755)
    with patch.dict(_os.environ, {"LA_LLAMACPP_SOURCE": "manifest"}), \
         patch.object(mgr, "brew_available", return_value="0.7.0"), \
         patch.object(mgr, "run_command", return_value=MagicMock(stdout="version: b13171\n")):
        info = mgr.validate_environment("b13171")
    assert info.path == str(t), info.path


def test_manifest_listing_ignores_a_stray_approved_asset_when_the_build_asset_is_candidate(mgr):
    """The release's pinned binary is the exact-name asset. A stray pattern-match asset from
    another build (misfiled, approved) must never be listed or installed for this release."""
    from install.managers import llama_cpp as lc
    from managers.base import ManagerError
    fixture = _manifest_fixture()
    fixture["releases"][1]["assets"].append(  # b13132: the exact-name asset stays candidate
        {"name": "llama-b12019-bin-macos-arm64.tar.gz", "sha256": "9" * 64,
         "validation": "approved"})
    with patch.object(lc.urllib.request, "urlopen",
                      side_effect=lambda *a, **k: _manifest_response(fixture)):
        assert "13132" not in mgr.get_manifest_versions()
    with patch.dict(_os.environ, {"LA_LLAMACPP_SOURCE": "manifest"}), \
         patch.object(lc.urllib.request, "urlopen",
                      side_effect=lambda *a, **k: _manifest_response(fixture)), \
         patch.object(lc.urllib.request, "urlretrieve") as retrieve, \
         patch.object(mgr, "brew_available", return_value=None):
        with pytest.raises(ManagerError, match="approved"):
            mgr.install_version("b13132")
    assert not retrieve.called, "a candidate build asset must be refused before any download"


def test_manifest_core_gate_rejects_an_invalid_core_version_before_any_release(mgr):
    """The caller's core_version is validated up front: an invalid one raises even when every
    release would otherwise be skipped (fail closed on an explicit override)."""
    from install.managers import llama_cpp as lc
    from managers.base import ManagerError
    fixture = _manifest_fixture()
    # only releases that are skipped BEFORE the core_version check: a candidate build asset
    # and a wrong-platform release — so pre-fix code returns [] instead of raising
    fixture["releases"] = [r for r in fixture["releases"] if r["tag"] in ("b13132", "b12973")]
    with patch.object(lc.urllib.request, "urlopen",
                      side_effect=lambda *a, **k: _manifest_response(fixture)):
        with pytest.raises(ManagerError, match="core_version"):
            mgr.get_manifest_versions(core_version="0.24-beta")


def test_manifest_core_gate_pads_short_core_versions(mgr):
    """0.24 must satisfy a 0.24.0 gate — tuple comparison zero-padded — instead of hiding it
    as (0, 24) < (0, 24, 0)."""
    from install.managers import llama_cpp as lc
    with patch.object(lc.urllib.request, "urlopen",
                      side_effect=lambda *a, **k: _manifest_response(_manifest_fixture())):
        assert "12722" in mgr.get_manifest_versions(core_version="0.24")
        assert "12887" not in mgr.get_manifest_versions(core_version="0.24")


def test_manifest_sha256_pin_is_case_insensitive(mgr, tmp_path):
    """Hex digests compare case-insensitively: an uppercase pin on the same bytes installs."""
    from install.managers import llama_cpp as lc
    tar = _nested_tarball(tmp_path / "asset.tar.gz", build="b13171")
    fixture = _manifest_fixture(real_sha=_sha256_of(tar).upper())
    with patch.dict(_os.environ, {"LA_LLAMACPP_SOURCE": "manifest"}), \
         patch.object(lc.urllib.request, "urlopen", return_value=_manifest_response(fixture)), \
         patch.object(lc.urllib.request, "urlretrieve",
                      side_effect=lambda u, f: _shutil.copy(tar, f)), \
         patch.object(mgr, "brew_available", return_value=None), \
         patch.object(mgr, "run_command", return_value=MagicMock(stdout="version: b13171\n")):
        mgr.install_version("b13171")
    assert (mgr.home / ".local" / "llama-cpp" / "b13171" / "llama-server").exists()


def test_a_wrong_layout_archive_leaves_no_poisoned_target(mgr, tmp_path):
    """Unpack succeeds but the archive layout is wrong: the run must fail AND remove the
    extracted target (install_version treats any existing target as installed)."""
    import tarfile
    from install.managers import llama_cpp as lc
    from managers.base import ManagerError
    src = tmp_path / "src-b9999"
    for build in ("llama-b9999", "llama-b8888"):
        (src / build).mkdir(parents=True)
        (src / build / "llama-server").write_text("#!/bin/sh\n")
    tar = str(tmp_path / "asset.tar.gz")
    with tarfile.open(tar, "w:gz") as tf:
        tf.add(src / "llama-b9999", arcname="llama-b9999")
        tf.add(src / "llama-b8888", arcname="llama-b8888")
    release = _release_json([("llama-b9999-bin-macos-arm64.tar.gz", "https://x/asset")])
    target = tmp_path / "b9999"
    with patch.object(lc.urllib.request, "urlopen", return_value=_io.BytesIO(release)), \
         patch.object(lc.urllib.request, "urlretrieve",
                      side_effect=lambda u, f: _shutil.copy(tar, f)):
        with pytest.raises(ManagerError, match="layout"):
            mgr._download_and_extract("b9999", target)
    assert not target.exists(), "a wrong-layout extract must not poison the target"


def test_manifest_install_refuses_a_release_with_only_a_candidate_asset(mgr):
    """`candidate` is the registry's not-yet-vetted state — the manifest lane must not install
    it, at the asset-pick level either, and must attempt no download."""
    from install.managers import llama_cpp as lc
    from managers.base import ManagerError
    with patch.dict(_os.environ, {"LA_LLAMACPP_SOURCE": "manifest"}), \
         patch.object(lc.urllib.request, "urlopen",
                      side_effect=lambda *a, **k: _manifest_response(_manifest_fixture())), \
         patch.object(lc.urllib.request, "urlretrieve") as retrieve, \
         patch.object(mgr, "brew_available", return_value=None):
        with pytest.raises(ManagerError, match="approved"):
            mgr.install_version("b13132")
    assert not retrieve.called, "a candidate-only release must be refused before any download"


def test_the_shipped_cli_dry_run_reports_the_manifest_lane(tmp_path, capsys):
    """Playbook rule 3 (reachability): the path the user runs — manage-backend.py — must plan
    the manifest lane when it is selected. With brew present (deterministically patched), a
    pre-manifest-aware planner would report brew's version and /opt/homebrew/bin instead of
    the unpack target the manifest install really uses."""
    import runpy
    from install.managers import llama_cpp as lc
    manifest_file = tmp_path / "manifest.json"
    manifest_file.write_text(_json.dumps(_manifest_fixture()))
    argv = ["manage-backend.py", "--backend", "llama-cpp", "--dry-run", "install", "b13171"]
    with patch.dict(_os.environ, {"LA_LLAMACPP_SOURCE": "manifest"}), \
         patch.object(lc, "MANIFEST_URL", manifest_file.as_uri()), \
         patch.object(sys, "argv", argv), \
         patch.object(lc.LlamaCppManager, "brew_available", return_value="0.7.0"):
        with pytest.raises(SystemExit) as exc:
            runpy.run_path(str(Path(__file__).resolve().parents[1] / "install" / "manage-backend.py"),
                           run_name="__main__")
    assert exc.value.code in (0, None), exc.value.code
    out = _json.loads(capsys.readouterr().out)
    assert out["target"].endswith(".local/llama-cpp/b13171"), out
    assert out["version"] == "b13171", out


# --- review fix: an existing target is only a manifest install if it carries its sha pin ------
# (probe 2026-12-17: a github-lane dir holding arbitrary bytes returned status=validated in the
# manifest lane because `if target.exists()` never re-checked what produced it.)

def _stub_server(target):
    target.mkdir(parents=True)
    srv = target / "llama-server"
    srv.write_text("#!/bin/sh\necho not-the-pinned-bytes\n")
    srv.chmod(0o755)


def _manifest_reinstall(mgr, fixture):
    from install.managers import llama_cpp as lc
    with patch.dict(_os.environ, {"LA_LLAMACPP_SOURCE": "manifest"}), \
         patch.object(lc.urllib.request, "urlopen", return_value=_manifest_response(fixture)), \
         patch.object(lc.urllib.request, "urlretrieve", side_effect=AssertionError("must not download")), \
         patch.object(mgr, "brew_available", return_value=None), \
         patch.object(mgr, "run_command", return_value=MagicMock(stdout="version: b13171\n")):
        return mgr.install_version("b13171")


def test_manifest_lane_refuses_an_existing_dir_with_no_pin_marker(mgr):
    from managers.base import ManagerError
    target = mgr.home / ".local" / "llama-cpp" / "b13171"
    _stub_server(target)  # e.g. left by the github lane: ggml-org bytes, not the mirror's
    with pytest.raises(ManagerError, match="b13171"):
        _manifest_reinstall(mgr, _manifest_fixture())


def test_manifest_lane_refuses_an_existing_dir_pinned_to_a_different_sha(mgr):
    from managers.base import ManagerError
    target = mgr.home / ".local" / "llama-cpp" / "b13171"
    _stub_server(target)
    (target / ".pinned-sha256").write_text("e" * 64)
    with pytest.raises(ManagerError, match="sha256"):
        _manifest_reinstall(mgr, _manifest_fixture())  # manifest pins "a"*64


def test_manifest_lane_refuses_an_empty_marker_without_claiming_no_marker(mgr):
    # review 0.86.3 finding 6: an empty marker file used to report "found no marker",
    # sending the user hunting for a file that exists.
    from managers.base import ManagerError
    target = mgr.home / ".local" / "llama-cpp" / "b13171"
    _stub_server(target)
    (target / ".pinned-sha256").write_text("   \n")
    with pytest.raises(ManagerError, match="empty marker"):
        _manifest_reinstall(mgr, _manifest_fixture())


def test_manifest_lane_refuses_on_an_unreadable_marker_as_manager_error(mgr):
    # review 0.86.3 finding 6: read_text() on an unreadable marker raised a raw OSError;
    # callers matching ManagerError (the documented refusal contract) missed it.
    from managers.base import ManagerError
    target = mgr.home / ".local" / "llama-cpp" / "b13171"
    _stub_server(target)
    marker = target / ".pinned-sha256"
    marker.write_text("a" * 64 + "\n")
    marker.chmod(0o000)
    try:
        with pytest.raises(ManagerError, match="cannot read"):
            _manifest_reinstall(mgr, _manifest_fixture())
    finally:
        marker.chmod(0o644)


def test_manifest_install_writes_the_pin_and_a_second_install_reuses_it(mgr, tmp_path):
    from install.managers import llama_cpp as lc
    tar = _nested_tarball(tmp_path / "asset.tar.gz", build="b13171")
    fixture = _manifest_fixture(real_sha=_sha256_of(tar))
    with patch.dict(_os.environ, {"LA_LLAMACPP_SOURCE": "manifest"}), \
         patch.object(lc.urllib.request, "urlopen", return_value=_manifest_response(fixture)), \
         patch.object(lc.urllib.request, "urlretrieve", side_effect=lambda u, f: _shutil.copy(tar, f)), \
         patch.object(mgr, "brew_available", return_value=None), \
         patch.object(mgr, "run_command", return_value=MagicMock(stdout="version: b13171\n")):
        mgr.install_version("b13171")
    target = mgr.home / ".local" / "llama-cpp" / "b13171"
    assert (target / ".pinned-sha256").read_text().strip() == _sha256_of(tar)
    info = _manifest_reinstall(mgr, _manifest_fixture(real_sha=_sha256_of(tar)))
    assert info.status == "validated"
