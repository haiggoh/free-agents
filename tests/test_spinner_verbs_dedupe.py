#!/usr/bin/env python3
"""Code-insights dedupe: select_spinner_verbs was duplicated between
generate-local-settings.py and generate-remote-settings.py; both now import the one
in bin/theme_colors.py.

Run: ~/.local/bin/pytest tests/test_spinner_verbs_dedupe.py -q
"""

import importlib.util
import sys
from pathlib import Path

BIN = Path(__file__).parent.parent / "bin"
sys.path.insert(0, str(BIN))

import theme_colors  # noqa: E402


def _load_script(name: str):
    """Load a dashed bin/ script by path (module names with dashes are not importable)."""
    spec = importlib.util.spec_from_file_location(name.replace("-", "_"), BIN / f"{name}.py")
    assert spec is not None and spec.loader is not None
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


gls = _load_script("generate-local-settings")
grs = _load_script("generate-remote-settings")


def test_both_generators_use_the_shared_function():
    assert gls.select_spinner_verbs is theme_colors.select_spinner_verbs
    assert grs.select_spinner_verbs is theme_colors.select_spinner_verbs


def test_family_hit_fallback_and_dedupe():
    data = {"nvidia": ["a", "b", "a"], "general": ["g1", "g2"]}
    assert theme_colors.select_spinner_verbs("nvidia", data) == ["a", "b"]
    assert theme_colors.select_spinner_verbs("unknown", data) == ["g1", "g2"]
    assert theme_colors.select_spinner_verbs("x", {"general": ["ok", "bad\n", "ok"]}) == ["ok"]
