#!/usr/bin/env python3
"""Code-insights dedupe: `_get_latest_package_version` was copied verbatim into
litellm/rapid_mlx/vllm_mlx while BackendManager declared it abstract. Pins the
behavior before/after the pull-up into the shared base.

Run: ~/.local/bin/pytest tests/test_manager_version_lookup_dedupe.py -q
"""

import sys
import urllib.error
from pathlib import Path
from unittest.mock import MagicMock, patch

sys.path.insert(0, str(Path(__file__).parent.parent / "install"))

import pytest  # noqa: E402

from managers.base import BackendManager, ManagerError  # noqa: E402
from managers.litellm import LitellmManager  # noqa: E402
from managers.rapid_mlx import RapidMLXManager  # noqa: E402
from managers.vllm_mlx import VLLMMLXManager  # noqa: E402

MANAGERS = (LitellmManager, RapidMLXManager, VLLMMLXManager)


def _pypi_response(version: str):
    payload = ('{"info": {"version": "%s"}}' % version).encode()
    cm = MagicMock()
    cm.__enter__.return_value.read.return_value = payload
    return cm


def test_base_defines_the_shared_lookup_concretely():
    """After the pull-up the base carries the implementation, not an abstract stub."""
    meth = BackendManager.__dict__.get("_get_latest_package_version")
    assert meth is not None, "BackendManager must define the method itself (not inherit it)"
    assert not getattr(meth, "__isabstractmethod__", False), (
        "BackendManager._get_latest_package_version must not stay abstract — the "
        "implementation moved up from the three subclasses"
    )


@pytest.mark.parametrize("manager_cls", MANAGERS)
def test_version_is_read_from_the_pypi_payload(manager_cls):
    with patch("urllib.request.urlopen", return_value=_pypi_response("9.9.9")):
        assert manager_cls()._get_latest_package_version("some-pkg") == "9.9.9"


@pytest.mark.parametrize("manager_cls", MANAGERS)
def test_network_failure_raises_manager_error(manager_cls):
    with patch("urllib.request.urlopen", side_effect=urllib.error.URLError("boom")):
        with pytest.raises(ManagerError, match="could not retrieve"):
            manager_cls()._get_latest_package_version("some-pkg")


@pytest.mark.parametrize("manager_cls", MANAGERS)
def test_managers_resolve_to_the_base_lookup(manager_cls):
    """The dedupe: all three managers share the base's function — no local copies."""
    assert manager_cls._get_latest_package_version is BackendManager._get_latest_package_version


# --- Group B: version_key (omlx / vllm_mlx shared the identical body) -----------

from managers.omlx import OMLXManager  # noqa: E402
from managers.vllm_mlx import VLLMMLXManager  # noqa: E402

VK_MANAGERS = (OMLXManager, VLLMMLXManager)


def test_base_defines_version_key_concretely():
    meth = BackendManager.__dict__.get("version_key")
    assert meth is not None, "BackendManager must define version_key itself"
    assert not getattr(meth, "__isabstractmethod__", False)


@pytest.mark.parametrize("manager_cls", VK_MANAGERS)
@pytest.mark.parametrize("value,expected", [
    ("1.2.3", (1, 2, 3, 1, "", 0)),
    ("v1.2.3", (1, 2, 3, 1, "", 0)),
    ("1.2.3-rc1", (1, 2, 3, 1, "", 0)),      # VERSION_RE suffix branch
    ("1.2.3rc4", (1, 2, 3, 0, "rc", 4)),      # base-format fallback branch
])
def test_version_key_parsing(manager_cls, value, expected):
    assert manager_cls().version_key(value) == expected


@pytest.mark.parametrize("manager_cls", VK_MANAGERS)
def test_version_key_rejects_garbage(manager_cls):
    with pytest.raises(ValueError):
        manager_cls().version_key("not-a-version")


@pytest.mark.parametrize("manager_cls", VK_MANAGERS)
def test_managers_resolve_version_key_to_base(manager_cls):
    assert manager_cls.version_key is BackendManager.version_key


# --- Group C: choose_python stub overrides (llama_cpp / omlx) ---------------------
# Both carried the identical "not used, but required by base" stub; base never calls
# self.choose_python internally, so deleting the stubs is zero-behavior-change.

from managers.llama_cpp import LlamaCppManager  # noqa: E402

CP_MANAGERS = (LlamaCppManager, OMLXManager)


@pytest.mark.parametrize("manager_cls", CP_MANAGERS)
def test_managers_resolve_choose_python_to_base(manager_cls):
    assert manager_cls.choose_python is BackendManager.choose_python