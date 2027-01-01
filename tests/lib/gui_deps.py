"""GUI test dependency guard: skip in the main gate, FAIL in pre-flight's GUI lane.

The main gate's interpreter has no nicegui, so GUI files skip there. pre-flight runs the GUI
lane with FA_REQUIRE_GUI=1: a missing dependency then raises, so a broken GUI venv can never
pass that lane with every assertion unexecuted (tests/test_gui_require_deps.py).
"""
import importlib
import os

import pytest


def require(module: str, reason: str):
    """Import `module`; skip when absent, unless FA_REQUIRE_GUI=1 (then raise)."""
    if os.environ.get("FA_REQUIRE_GUI") == "1":
        try:
            return importlib.import_module(module)
        except ImportError as exc:
            raise ImportError(f"FA_REQUIRE_GUI=1 but {module} is missing from this interpreter: {exc}") from exc
    return pytest.importorskip(module, reason=reason)
