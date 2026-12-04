#!/usr/bin/env python3
"""tests/test_gui_tiles.py — the modern-mode tile size policy (fa_gui/tiles.py).

User rulings 2026-11-08/09 (newest wins): Go launch 2x2 in every session picker; home lanes
Local/Remote 2x2; Lowkey/Backend manager/API keys/RAM protection 2x1; remote picker API keys
2x1 before filter settings; cloud config all-except-Back 2x1; choose-model never a tile.
"""
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "bin"))
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "bin" / "fa_gui"))
import session_picker_model as m  # noqa: E402
import adapter  # noqa: E402
from tiles import tile_cls  # noqa: E402


def ctrl(label, target=""):
    return adapter.RenderedControl(action_id="x", kind="nav", label=label, target=target)


def act(section="tools", key="x"):
    return m.Action(key, "lbl", lambda: None, section=section)


class TilePolicyTests(unittest.TestCase):
    def test_go_launch_is_2x2_everywhere(self):
        for screen in ("LocalScreen", "RemoteScreen", "LowkeyScreen", "HomeScreen"):
            self.assertEqual(tile_cls(screen, ctrl("🚀 Go launch: X session"), act()),
                             "tile-lg", screen)

    def test_home_lanes_big_others_small(self):
        self.assertEqual(tile_cls("HomeScreen", ctrl("🦾 Local sessions", "local"),
                                  act(section="lanes")), "tile-lg")
        self.assertEqual(tile_cls("HomeScreen", ctrl("📡 Remote free API sessions", "remote"),
                                  act(section="lanes")), "tile-lg")
        self.assertEqual(tile_cls("HomeScreen", ctrl("💬 Lowkey", "tool:lowkey"),
                                  act(section="lanes")), "tile-wide")
        self.assertEqual(tile_cls("HomeScreen", ctrl("📥 Download local models", "tool:download"),
                                  act()), "")

    def test_wide_tools_everywhere(self):
        for tgt in ("runtime_manager", "api_keys", "memguard", "tool:lowkey"):
            self.assertEqual(tile_cls("LocalScreen", ctrl("x", tgt), act()), "tile-wide", tgt)
        # button rows with no target match by label
        self.assertEqual(tile_cls("LocalScreen", ctrl("🔧 Backend manager (Rapid-MLX)"),
                                  act()), "tile-wide")
        self.assertEqual(tile_cls("LocalScreen", ctrl("🛡️ RAM usage out-of-memory protection"),
                                  act()), "tile-wide")

    def test_cloud_config_all_wide_except_back(self):
        self.assertEqual(tile_cls("CloudConfigScreen", ctrl("☁️ Cloud session configuration…",
                                                             "cloud_config"), act()), "tile-wide")
        self.assertEqual(tile_cls("CloudConfigScreen", ctrl("🏠 Back to Home", "home"),
                                  act(section="nav")), "")
        self.assertEqual(tile_cls("CloudConfigScreen", ctrl("Quit", "quit"),
                                  act(section="nav")), "")

    def test_lowkey_set_session_name_is_wide(self):
        # user 2026-12-01: the emoji+long text collided in a 1x1 tile — make it 2x1
        self.assertEqual(tile_cls("LowkeyScreen", ctrl("💾 Set session name: foo", "prompt:session"),
                                  act()), "tile-wide")

    def test_choose_model_never_a_tile(self):
        self.assertIsNone(tile_cls("LocalScreen", ctrl("Choose model…"), act(section="models")))
        self.assertIsNone(tile_cls("RemoteScreen", ctrl("Choose model…"), act(section="models")))


class TileEmojiCssTests(unittest.TestCase):
    """The tile-emoji presentation rules live in bin/fa_gui/theme/theme.css (moved there by
    C1) — pin the user-visible contracts (2026-12-01): in-flow emoji that rides up per label
    line, and the hover swap. cls.src still reads app.py for the code assertions."""

    @classmethod
    def setUpClass(cls):
        root = Path(__file__).resolve().parents[1]
        cls.src = (root / "bin/fa_gui/app.py").read_text()           # app-code assertions
        cls.css = (root / "bin/fa_gui/theme/theme.css").read_text()  # C1: CSS lives here now

    def test_emoji_wrap_centers_and_rides_up(self):
        self.assertNotIn("position: absolute; top: 42%", self.css,
                         "fixed 42% overlapped wrapped multi-line labels")
        self.assertIn(".tile > .tile-emoji-wrap { flex: 1 1 auto;", self.css,
                      "the ui.html wrap div is the direct flex child: centered for one line, rides up per extra line")
        self.assertIn(".classes('tile-emoji-wrap')", self.src,
                      "ui.html renders a div — the wrap class must go on that element, not an inner span")

    def test_hover_subdued_close_to_unfiltered_both_modes(self):
        # user 2026-12-01: hover is close to unfiltered (not full color, not the old heavy muting)
        self.assertIn(".tile-grid .tile:hover .tile-emoji-subdued { filter: saturate(0.98) brightness(0.9) !important; }", self.css)
        self.assertIn("body:has(.dark-shell) .tile-grid .tile:hover .tile-emoji-subdued { filter: saturate(0.98) !important; }", self.css)
        self.assertNotIn(".tile:hover .tile-emoji-subdued { filter: none", self.css,
                         "user: subdued hover must NOT go full color")

    def test_hover_full_theme_scales_up(self):
        self.assertIn(".tile-grid .tile:hover .tile-emoji { filter: brightness(1.25); transform: scale(1.02); }", self.css,
                      "every tile emoji reacts on hover: brightness + 2% scale (user 2026-12-01)")

    def test_hover_noto_swaps_to_color_noto(self):
        self.assertIn(".tile-grid .tile:hover .tile-emoji-noto { font-family: 'NotoColorEmoji';", self.css)
        self.assertIn("NotoColorEmoji.woff2", self.css,
                      "CBDT ttf does not load as a webfont in all renderers — ship woff2")

    def test_hover_full_theme_no_overlay_solid_bg_and_brightness(self):
        self.assertNotIn("rgba(0,191,255,0.25)", self.css, "user rejected the cyan overlay")
        self.assertIn(".tile:hover { background: #c9ecff !important;", self.css,
                      "full theme: tile background goes solid on hover")
        self.assertIn("filter: brightness(1.25)", self.css)

    def test_about_screen_content_rendered(self):
        self.assertIn("isinstance(scr, m.AboutScreen)", self.src,
                      "About's policy readout must render, else the page is empty")


if __name__ == "__main__":
    unittest.main()
