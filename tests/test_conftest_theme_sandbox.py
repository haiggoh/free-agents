"""The conftest sandbox covers the picker's THEME store (2027-01-01 incident: a typed-settings test
called put() on ThemeConfigScreen rows and wrote Fire Red into the user's real
~/.claude/free-agents/themes/*.json — the store resolves through Path.home(), which the
CLAUDE_CONFIG_DIR / FREE_AGENTS_CONFIG_DIR fixtures never reached)."""
import os
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "bin"))
import session_picker_model as m  # noqa: E402

REAL = Path.home() / ".claude" / "free-agents" / "themes"


def test_theme_writes_never_reach_the_real_store():
    assert os.environ.get("LA_THEME_CONFIG_DIR"), "conftest must sandbox LA_THEME_CONFIG_DIR"
    for name in ("remote-theme.json", "local-theme.json"):
        w = m.ThemeConfigScreen._write_path(name).resolve()
        assert REAL.resolve() not in w.parents, f"{name} would be written to the real store: {w}"


def test_theme_reads_still_see_the_shipped_defaults():
    # the sandbox is seeded from config/, so a screen built in a test shows real colours
    import json
    p = m.ThemeConfigScreen._theme_path("remote-theme.json")
    assert json.loads(p.read_text())["theme"]["accent_color"].startswith("#")
