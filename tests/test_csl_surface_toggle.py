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


def test_home_keys_are_pinned():
    keys = {a.key for a in m.HomeScreen(m.Settings()).actions()}
    # 0.92.1 (user request): Home gains the la-evict clean-up row as 'x' — the phase-K
    # "Home gains no shortcut" pin held until then and is superseded. 'e' (escalation)
    # stays hidden on a fresh Home: it only exists after 'x' ran once
    # (tests/test_home_evict_rows.py owns that ladder).
    assert keys == set("cdhikloqrvx")
