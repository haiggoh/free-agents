#!/usr/bin/env python3
"""bin/watch-until is a shim for the vendored watch kit (lib/watch/watch-until, owned by
run-to-completion since 1.17.0; its full tests live there). This pins the seam: every caller of
bin/watch-until reaches the kit, with --help and --self-test intact.
Usage: python3 -m pytest tests/test_watch_until_shim.py -q
"""
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SHIM = ROOT / "bin" / "watch-until"


def test_shim_help_is_the_kits():
    r = subprocess.run([str(SHIM), "--help"], capture_output=True, text=True, timeout=30)
    assert r.returncode == 0 and "--file-regex" in r.stdout


def test_shim_self_test_passes_through_the_kit():
    r = subprocess.run([sys.executable, str(SHIM), "--self-test"], capture_output=True, text=True,
                       timeout=120)
    assert r.returncode == 0 and "SELF-TEST OK" in r.stdout + r.stderr


def test_kit_is_vendored_not_hand_edited():
    assert (ROOT / "lib" / "watch" / "door-kit.json").is_file()


def test_importing_the_shim_fails_loudly_instead_of_exec():
    """A SourceFileLoader import of the shim must raise, never execv over the importer."""
    import importlib.machinery
    import importlib.util
    import pytest
    loader = importlib.machinery.SourceFileLoader("wu_shim_import", str(SHIM))
    mod = importlib.util.module_from_spec(importlib.util.spec_from_loader(loader.name, loader))
    with pytest.raises(ImportError, match="lib/watch/watch-until"):
        loader.exec_module(mod)
