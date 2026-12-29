#!/usr/bin/env python3
"""emoji_constants.py — load emoji constants from config/emoji.sh

This module parses the bash emoji.sh file and exposes the emoji constants
as Python variables. This ensures a single source of truth for all emojis
used across the session picker.
"""

# Postponed annotations: the backend manager loads this module under whatever python3 is first
# on PATH, and a standalone run (no launcher env) gets macOS's /usr/bin/python3 3.9, where the
# `dict[...] | None` annotation below raised TypeError at import.
from __future__ import annotations

import re
from pathlib import Path

BIN = Path(__file__).resolve().parent
EMOJI_SH = BIN.parent / "config" / "emoji.sh"

_EMOJI_CACHE: dict[str, str] | None = None


def _load_emojis() -> dict[str, str]:
    """Parse emoji.sh and return emoji constants as a dictionary."""
    global _EMOJI_CACHE
    if _EMOJI_CACHE is not None:
        return _EMOJI_CACHE

    if not EMOJI_SH.exists():
        # Fallback defaults if emoji.sh not found
        _EMOJI_CACHE = {
            "SESSION_EMOJI_LOCAL": "🦾",
            "SESSION_EMOJI_FREE_API": "📡",
            "SESSION_EMOJI_CLOUD": "☁️",
            "SESSION_EMOJI_UNKNOWN": "❓",
            "EMOJI_TELEMETRY_ON": "🛰️",
            "EMOJI_TELEMETRY_OFF": "🔇",
            "EMOJI_WATCHER": "🔭",
            "EMOJI_AUTO_MODE": "🤖",
            "EMOJI_STOP_HOOK": "🪝",
            "EMOJI_HOME": "🏠",
            "EMOJI_EFFORT": "⚙️",
            "EMOJI_KEY": "🔑",
            "EMOJI_TOOLS": "🔧",
            "EMOJI_MCP": "🔌",
        }
        return _EMOJI_CACHE

    content = EMOJI_SH.read_text()
    emojis: dict[str, str] = {}

    # Parse lines like: SESSION_EMOJI_LOCAL="🦾"
    pattern = re.compile(r'^(\w+)\s*=\s*"([^"]*)"')
    for line in content.splitlines():
        line = line.strip()
        if line.startswith("#") or not line:
            continue
        match = pattern.match(line)
        if match:
            key, value = match.groups()
            emojis[key] = value

    # Resolve one level of ${VAR} indirection: emoji.sh links e.g.
    # LK_EMOJI_MODEL="${SESSION_EMOJI_LOCAL}" (single source of truth) — a literal
    # "${…}" must never reach a rendered label.
    ref = re.compile(r"^\$\{([A-Z0-9_]+)\}$")
    for k, v in list(emojis.items()):
        m2 = ref.match(v)
        if m2 and m2.group(1) in emojis:
            emojis[k] = emojis[m2.group(1)]

    _EMOJI_CACHE = emojis
    return _EMOJI_CACHE


def get_emoji(key: str, default: str = "") -> str:
    """Get an emoji by key, with optional default."""
    return _load_emojis().get(key, default)


def _get(key: str, default: str = "") -> str:
    return get_emoji(key, default)


# Session kind emojis (lazy-loaded functions)
def session_emoji_local() -> str:
    return _get("SESSION_EMOJI_LOCAL", "🦾")


def session_emoji_free_api() -> str:
    return _get("SESSION_EMOJI_FREE_API", "📡")


def session_emoji_cloud() -> str:
    return _get("SESSION_EMOJI_CLOUD", "☁️")


def session_emoji_unknown() -> str:
    return _get("SESSION_EMOJI_UNKNOWN", "❓")


def lane_mark(env: dict | None = None) -> str:
    """The session's lane mark for hook emit lines: 🦾 local inference, 📡 otherwise
    (remote free-API proxy or cloud — the mark names the free lane an emit steers to).

    LA_SESSION_KIND_EMOJI (exported by bin/la-session-identity.sh at launch) wins;
    otherwise the same port bands as that resolver: localhost:8000-8010 = local."""
    import os as _os
    from urllib.parse import urlparse as _urlparse
    e = env if env is not None else _os.environ
    if e.get("LA_SESSION_KIND_EMOJI", "") == SESSION_EMOJI_LOCAL_STR:
        return SESSION_EMOJI_LOCAL_STR
    try:
        p = _urlparse(e.get("ANTHROPIC_BASE_URL", ""))
        if p.hostname in ("localhost", "127.0.0.1", "::1", "0.0.0.0") and p.port is not None \
                and 8000 <= p.port <= 8010:
            return SESSION_EMOJI_LOCAL_STR
    except ValueError:
        pass
    return SESSION_EMOJI_FREE_API_STR


# Feature emojis
def emoji_telemetry_on() -> str:
    return _get("EMOJI_TELEMETRY_ON", "🛰️")


def emoji_telemetry_off() -> str:
    return _get("EMOJI_TELEMETRY_OFF", "🔇")


def emoji_watcher() -> str:
    return _get("EMOJI_WATCHER", "🔭")


def emoji_auto_mode() -> str:
    return _get("EMOJI_AUTO_MODE", "🤖")


def emoji_stop_hook() -> str:
    return _get("EMOJI_STOP_HOOK", "🪝")


def emoji_home() -> str:
    return _get("EMOJI_HOME", "🏠")


def emoji_effort() -> str:
    return _get("EMOJI_EFFORT", "⚙️")


def emoji_key() -> str:
    return _get("EMOJI_KEY", "🔑")


def emoji_tools() -> str:
    return _get("EMOJI_TOOLS", "🔧")


def emoji_mcp() -> str:
    return _get("EMOJI_MCP", "🔌")


# Lowkey emojis
def lk_emoji_model() -> str:
    return _get("LK_EMOJI_MODEL", "🦾")


def lk_emoji_effort() -> str:
    return _get("LK_EMOJI_EFFORT", "⚙️")


def lk_emoji_session() -> str:
    return _get("LK_EMOJI_SESSION", "💾")


def lk_emoji_convo() -> str:
    return _get("LK_EMOJI_CONVO", "💬")


def lk_emoji_oneshot() -> str:
    return _get("LK_EMOJI_ONESHOT", "🎯")


def lk_emoji_more() -> str:
    return _get("LK_EMOJI_MORE", "🔧")


def lk_emoji_toggle_on() -> str:
    return _get("LK_EMOJI_TOGGLE_ON", "✅")


def lk_emoji_toggle_off() -> str:
    return _get("LK_EMOJI_TOGGLE_OFF", "🚫")


def lk_emoji_back() -> str:
    return _get("LK_EMOJI_BACK", "🏠")


# String constants (evaluated once at module load)
_EMOJIS = _load_emojis()
SESSION_EMOJI_LOCAL_STR = _EMOJIS.get("SESSION_EMOJI_LOCAL", "🦾")
SESSION_EMOJI_FREE_API_STR = _EMOJIS.get("SESSION_EMOJI_FREE_API", "📡")
SESSION_EMOJI_CLOUD_STR = _EMOJIS.get("SESSION_EMOJI_CLOUD", "☁️")
SESSION_EMOJI_UNKNOWN_STR = _EMOJIS.get("SESSION_EMOJI_UNKNOWN", "❓")
EMOJI_TELEMETRY_ON_STR = _EMOJIS.get("EMOJI_TELEMETRY_ON", "🛰️")
EMOJI_TELEMETRY_OFF_STR = _EMOJIS.get("EMOJI_TELEMETRY_OFF", "🔇")
EMOJI_WATCHER_STR = _EMOJIS.get("EMOJI_WATCHER", "🔭")
EMOJI_AUTO_MODE_STR = _EMOJIS.get("EMOJI_AUTO_MODE", "🤖")
EMOJI_STOP_HOOK_STR = _EMOJIS.get("EMOJI_STOP_HOOK", "🪝")
EMOJI_HOME_STR = _EMOJIS.get("EMOJI_HOME", "🏠")
EMOJI_EFFORT_STR = _EMOJIS.get("EMOJI_EFFORT", "⚙️")
EMOJI_KEY_STR = _EMOJIS.get("EMOJI_KEY", "🔑")
EMOJI_TOOLS_STR = _EMOJIS.get("EMOJI_TOOLS", "🔧")
EMOJI_MCP_STR = _EMOJIS.get("EMOJI_MCP", "🔌")
EMOJI_BROKEN_MODELS_STR = _EMOJIS.get("EMOJI_BROKEN_MODELS", "🚧")
EMOJI_OLD_MODELS_STR = _EMOJIS.get("EMOJI_OLD_MODELS", "🕰️")
EMOJI_SEARCH_STR = _EMOJIS.get("EMOJI_SEARCH", "🔎")
EMOJI_TEMPERATURE_STR = _EMOJIS.get("EMOJI_TEMPERATURE", "🌡️")
EMOJI_THINKING_STR = _EMOJIS.get("EMOJI_THINKING", "🧠")
EMOJI_GO_LAUNCH_STR = _EMOJIS.get("EMOJI_GO_LAUNCH", "🚀")
EMOJI_TRIALS_STR = _EMOJIS.get("EMOJI_TRIALS", "🔖")
EMOJI_PAID_STR = _EMOJIS.get("EMOJI_PAID", "💳")
EMOJI_LOCAL_CAPABLE_STR = _EMOJIS.get("EMOJI_LOCAL_CAPABLE", "🏷️")
EMOJI_HIDDEN_REPORT_STR = _EMOJIS.get("EMOJI_HIDDEN_REPORT", "📋")
EMOJI_FILTER_STR = _EMOJIS.get("EMOJI_FILTER", "🔍")
EMOJI_DOWNLOAD_STR = _EMOJIS.get("EMOJI_DOWNLOAD", "📥")
EMOJI_BLOCK_STR = _EMOJIS.get("EMOJI_BLOCK", "⛔️")
EMOJI_BOLT_STR = _EMOJIS.get("EMOJI_BOLT", "🔩")
EMOJI_TOOLBOX_STR = _EMOJIS.get("EMOJI_TOOLBOX", "🛠️")
EMOJI_SHIELD_STR = _EMOJIS.get("EMOJI_SHIELD", "🛡️")
EMOJI_CLOUD_CONFIG_STR = _EMOJIS.get("EMOJI_CLOUD_CONFIG", "☁️")
EMOJI_THEME_STR = _EMOJIS.get("EMOJI_THEME", "🎨")
EMOJI_NVIDIA_RATE_LIMITER_STR = _EMOJIS.get("EMOJI_NVIDIA_RATE_LIMITER", "🚦")
EMOJI_MEMORY_GUARD_STR = _EMOJIS.get("EMOJI_MEMORY_GUARD", "🛡️")
EMOJI_LAUNCHD_STR = _EMOJIS.get("EMOJI_LAUNCHD", "🔧")
EMOJI_LAUNCHD_INSTALL_STR = _EMOJIS.get("EMOJI_LAUNCHD_INSTALL", "📥")
EMOJI_LAUNCHD_UNINSTALL_STR = _EMOJIS.get("EMOJI_LAUNCHD_UNINSTALL", "📤")
EMOJI_LAUNCHD_STATUS_STR = _EMOJIS.get("EMOJI_LAUNCHD_STATUS", "📊")
EMOJI_LAUNCHD_RUN_ONCE_STR = _EMOJIS.get("EMOJI_LAUNCHD_RUN_ONCE", "▶️")

EMOJI_OK_STR = _EMOJIS.get("EMOJI_OK", "✅")
EMOJI_MISSING_STR = _EMOJIS.get("EMOJI_MISSING", "❌")
EMOJI_WARNING_STR = _EMOJIS.get("EMOJI_WARNING", "⚠️")
EMOJI_LOADING_STR = _EMOJIS.get("EMOJI_LOADING", "⏳")
EMOJI_LOADING_DONE_STR = _EMOJIS.get("EMOJI_LOADING_DONE", "⌛️")


def provider_emoji(slug: str) -> str:
    """EMOJI_PROVIDER_<SLUG> from config/emoji.sh ("" when not defined)."""
    return _EMOJIS.get("EMOJI_PROVIDER_" + slug.upper().replace("-", "_"), "")

EMOJI_BACKEND_STR = _EMOJIS.get("EMOJI_BACKEND", "🧩")
EMOJI_RELEASES_STR = _EMOJIS.get("EMOJI_RELEASES", "📜")
EMOJI_INSTALL_STR = _EMOJIS.get("EMOJI_INSTALL", "📦")
EMOJI_UNCHECKED_STR = _EMOJIS.get("EMOJI_UNCHECKED", "❔")
EMOJI_VALIDATE_STR = _EMOJIS.get("EMOJI_VALIDATE", "🩺")
EMOJI_INFO_STR = _EMOJIS.get("EMOJI_INFO", "ℹ️")
EMOJI_SNAPSHOT_STR = _EMOJIS.get("EMOJI_SNAPSHOT", "🧾")
EMOJI_PROMOTE_STR = _EMOJIS.get("EMOJI_PROMOTE", "📌")
EMOJI_REMOVE_STR = _EMOJIS.get("EMOJI_REMOVE", "🗑️")
EMOJI_REPAIR_STR = _EMOJIS.get("EMOJI_REPAIR", "🩹")
EMOJI_TOURNAMENT_STR = _EMOJIS.get("EMOJI_TOURNAMENT", "🏆")
EMOJI_BACK_STR = _EMOJIS.get("EMOJI_BACK", "↩️")

# Lowkey string versions
LK_EMOJI_MODEL_STR = _EMOJIS.get("LK_EMOJI_MODEL", "🦾")
LK_EMOJI_EFFORT_STR = _EMOJIS.get("LK_EMOJI_EFFORT", "⚙️")
LK_EMOJI_SESSION_STR = _EMOJIS.get("LK_EMOJI_SESSION", "💾")
LK_EMOJI_CONVO_STR = _EMOJIS.get("LK_EMOJI_CONVO", "💬")
LK_EMOJI_ONESHOT_STR = _EMOJIS.get("LK_EMOJI_ONESHOT", "🎯")
LK_EMOJI_MORE_STR = _EMOJIS.get("LK_EMOJI_MORE", "🔧")
LK_EMOJI_TOGGLE_ON_STR = _EMOJIS.get("LK_EMOJI_TOGGLE_ON", "✅")
LK_EMOJI_TOGGLE_OFF_STR = _EMOJIS.get("LK_EMOJI_TOGGLE_OFF", "🚫")
LK_EMOJI_BACK_STR = _EMOJIS.get("LK_EMOJI_BACK", "🏠")
EMOJI_QUIT_STR = _EMOJIS.get("EMOJI_QUIT", "⏻")          # quit entry icon at rest (user 2026-11-09)
EMOJI_QUIT_HOVER_STR = _EMOJIS.get("EMOJI_QUIT_HOVER", "⏼")  # swapped in on hover


def quit_label(hovered: bool = False) -> str:
    """The quit entry's icon: ⏻ at rest, ⏼ on hover (user 2026-11-09, ported from the GUI)."""
    return EMOJI_QUIT_HOVER_STR if hovered else EMOJI_QUIT_STR


def gap(emoji: str) -> str:
    """The emoji plus the space(s) that keep the following text clear of it. A narrow base
    character + U+FE0F (🗑️ ℹ️ ↩️ 🌡️) is DRAWN two columns wide by the terminal but measured as
    one, so a single space gets painted over (user 2026-10-16/17); those get two spaces."""
    import unicodedata
    narrow = emoji.endswith("\ufe0f") and unicodedata.east_asian_width(emoji[0]) not in "WF"
    return emoji + ("  " if narrow else " ")


EMOJI_REGISTRY_SYNC_STR = _EMOJIS.get("EMOJI_REGISTRY_SYNC", "🔄")

# Cycle-row glyphs (0.55.4, user 2026-11-07): slim angle brackets read native to the
# terminal next to the old ◀ ▶ triangles. One definition — the render, the click hit
# test and the hover hit test all read these, never a re-typed literal.
CYCLE_LEFT = "❮"
CYCLE_RIGHT = "❯"

# The cycle-glyph hover colour, in both forms a consumer needs (0.55.6): the rich style
# name for per-span styles, and the Textual CSS token derived from it — never typed
# separately, so a colour change updates the spans and every CSS rule from here.
CYCLE_HOVER = "bright_blue"
CYCLE_HOVER_CSS = "ansi_" + CYCLE_HOVER

# Binary-toggle knob (nicegui switch parity): a KNOB_CELLS-wide track with the knob sliding
# end to end. OFF = hollow knob on a thin track at the left, ON = filled knob on a heavy
# track at the right (the M3 pill: grey track off, solid track on). Box-drawing, not em
# dashes — em dashes gap between cells and their width is font-dependent.
KNOB_CELLS = 3          # user 2026-11-07: one character shorter than the first 4-cell cut
KNOB_OFF = "○"
KNOB_ON = "●"
# Track glyph (user 2026-11-09): the em dash, not box-drawing ─. Measured in SF Mono Terminal 12
# (CoreText ink boxes): ─ sits 2.0 px below the cell centre, — sits 1.0 px below — the same
# 1.9 px thickness, edge to edge (seamless) — while ○/● sit at -0.1 px and ◦/• at -1.0 px. So the
# dash is exactly centred on the in-flight knob and 0.9 px under the resting one; no seamless
# line glyph in that font sits higher. — is East-Asian-ambiguous width, like the circles already.
KNOB_TRACK_OFF = "—"
KNOB_TRACK_ON = "—"     # user 2026-11-07: the track stays thin when ON (no heavy ━)
# The toggle animation as ONE frame table (user 2026-11-08), played at KNOB_TICK_S per tick.
# 1/60 s = Textual's own screen-update cap (constants.MAX_FPS) and on the refresh grid at both
# 60 Hz and the built-in 120 Hz ProMotion display. A 3-cell track has only 3 positions, so the
# extra frames carry SIZE and COLOUR stages, not positions — and easing is the frame COUNTS.
KNOB_TICK_S = 1 / 60
# Glyph per size, as (hollow = OFF look, filled = ON look); single-width circles. (A third,
# tiny size ∘/· was tried 2026-11-08 and dropped: it did not read on screen — user.)
KNOB_SIZES = {
    "small": ("◦", "•"),
    "full":  (KNOB_OFF, KNOB_ON),
}
# The subheadline/policy cyan in both forms a consumer needs (0.56.6, user single-source):
# the rich style name for span/frame colours, and the Textual CSS token derived from it —
# never typed separately, so a colour change updates the CSS rule, the policy styles and
# the knob flash from here.
SUBHEADLINE_CYAN = "bright_cyan"
SUBHEADLINE_CYAN_CSS = "ansi_" + SUBHEADLINE_CYAN

# Rows: (cells moved from the start end, size, what it SHOWS, knob colour or None, ticks).
# SHOWS: "old" / "new" = the state before / after the toggle; "filled" = a filled knob whichever
# way it is going (session_picker._knob_shows_filled is the one place that resolves this).
# User 2026-11-08: one size switch only — the knob travels small and ARRIVES small in its OLD
# state. User 2026-11-09: it then grows to full size as a DIM FILLED frame (this replaced the
# full-size old-state frame, to keep the total length), and only then shows the NEW state with
# the subheadline cyan (SUBHEADLINE_CYAN), then plain cyan. Switching ON: ◦ → dim ● →
# cyan ●; switching OFF: • → dim ● → cyan ○. Every frame is held 2 ticks = 33 ms: a 1-tick
# frame (16 ms) did not show reliably. After the last row the knob rests at full size in its
# normal colour. Total here: 10 ticks ≈ 167 ms.
KNOB_SEQUENCE = (
    (1, "small", "old",    None,          2),   # middle, small
    (2, "small", "old",    None,          2),   # arrives, still small
    (2, "full",  "filled", "dim",         2),   # grows AND fills, dim (in-between)
    (2, "full",  "new",    SUBHEADLINE_CYAN, 2),   # the new state, flashing (subheadline cyan)
    (2, "full",  "new",    "cyan",        2),   # fade step
)
# The value words that put the knob at the ON end (first word of the value: "ON (default)" counts).
KNOB_ON_WORDS = ("ON", "ENABLED", "SHOWN")


if __name__ == "__main__":
    # CLI surface (standing rule: --help prints usage, unknown args fail loudly — a probe
    # must never run the dump). user 2026-10-29.
    import sys as _sys
    if any(a in ("-h", "--help") for a in _sys.argv[1:]):
        print("emoji_constants.py — print every loaded emoji constant as NAME=emoji")
        print("usage: emoji_constants.py [--help]")
        raise SystemExit(0)
    if _sys.argv[1:]:
        print(f"usage: emoji_constants.py [--help]  (unknown argument: {_sys.argv[1]})", file=_sys.stderr)
        raise SystemExit(2)
    # Print all loaded emojis for debugging
    for k, v in sorted(_load_emojis().items()):
        print(f"{k}={v}")