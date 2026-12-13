#!/usr/bin/env python3
"""K6 (native-surface plan): csl's Home screen says where a launch opens.

Phase K has no broker, so it is an info line, not a toggle (user 2026-12-13: Home has no free
shortcut letter, and a key that can only say "needs the broker" is a dead key). The wording comes
from the spawn kit's lib/spawn/labels.json (one constant per shared label). The toggle arrives in
Phase K2 with the label `surface_toggle` and its `{key}` placeholder.
Usage: python3 -m pytest tests/test_csl_surface_toggle.py -q
"""
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "bin"))
import session_picker_model as m  # noqa: E402

LABELS = json.loads((ROOT / "lib" / "spawn" / "labels.json").read_text())


def test_home_shows_where_a_launch_opens():
    home = m.HomeScreen(m.Settings())
    assert LABELS["surface_line"].format(current="Terminal/Herdr") in home.policy


def test_home_gains_no_shortcut_in_phase_k():
    keys = {a.key for a in m.HomeScreen(m.Settings()).actions()}
    assert keys == set("cdhikloqrv")        # unchanged Home keys: no dead toggle key
