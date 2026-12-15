#!/usr/bin/env python3
"""Code-insights dedupe: remote_provider_core.py redefined the registry's Provider
class (plus key/auth_headers/config_present/...). After the dedupe both modules
share ONE class owned by remote_provider_registry.

Run: ~/.local/bin/pytest tests/test_provider_shared_dedupe.py -q
"""

import importlib.util
import sys
from pathlib import Path

BIN = Path(__file__).parent.parent / "bin"
sys.path.insert(0, str(BIN))


def _load_script(name: str):
    spec = importlib.util.spec_from_file_location(name.replace("-", "_"), BIN / f"{name}.py")
    assert spec is not None and spec.loader is not None
    mod = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = mod  # register BEFORE exec so `from X import ...` inside reuses this instance
    spec.loader.exec_module(mod)
    return mod


registry = _load_script("remote_provider_registry")
core = _load_script("remote_provider_core")


def test_both_modules_share_one_provider_class():
    assert core.Provider is registry.Provider, (
        "remote_provider_core must re-export the registry's Provider, not redefine it"
    )


def _provider(**kw):
    base = dict(id="testprov", display="Test", tier="free", base_url="https://x.test",
                chat_path="/chat/completions", models_path="/models", key_env="LA_TEST_KEY")
    base.update(kw)
    return registry.Provider(**base)


def test_key_read_from_env_then_keyfile(tmp_path, monkeypatch):
    monkeypatch.setenv("LA_TEST_KEY", " env-key ")
    assert _provider().key() == "env-key"
    monkeypatch.delenv("LA_TEST_KEY")
    monkeypatch.setenv("LA_API_KEYS_DIR", str(tmp_path))
    (tmp_path / "testprov").write_text("file-key\n")
    assert _provider().key() == "file-key"
    (tmp_path / "testprov").unlink()
    assert _provider().key() == ""


def test_auth_headers_and_config_present(monkeypatch):
    monkeypatch.setenv("LA_TEST_KEY", "k")
    p = _provider(extra_env=("LA_ACCT",), static_headers={"x-ver": "1"})
    assert p.auth_headers() == {"Authorization": "Bearer k", "x-ver": "1"}
    monkeypatch.delenv("LA_ACCT", raising=False)
    assert p.config_present() is False
    monkeypatch.setenv("LA_ACCT", "a")
    assert p.config_present() is True


def test_base_fills_env_placeholders(monkeypatch):
    monkeypatch.setenv("LA_ACCT", "acct42")
    p = _provider(base_url="https://{LA_ACCT}.x.test/", extra_env=("LA_ACCT",))
    assert p.base() == "https://acct42.x.test"


def test_provider_properties_and_unified_fields():
    """The properties the QC review found unpinned, plus the retired_message field
    that only the registry's class had (the unification gives core importers it too)."""
    p = _provider()
    assert p.key_name == "LA_TEST_KEY"
    assert p.required_env() == ("LA_TEST_KEY",)
    assert p.has_catalog is True
    assert _provider(models_path="", catalog_url="").has_catalog is False
    assert p.retired_message == ""          # the field the old core class lacked
    assert hasattr(core.Provider(id="x", display="X", tier="free", base_url="https://x",
                                 chat_path="/c", models_path="/m", key_env="K"),
                   "retired_message")
