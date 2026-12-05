"""fa_gui.theme.shell — native window shell (vibrancy material + appearance store).

This package is part of the liftable theme. It may depend on:
- nicegui
- pywebview / AppKit (native shell only)
- stdlib ONLY

It must NOT import: session_picker_model, picker_core, fa_gui.app, fa_gui.adapter.
"""
from fa_gui.theme.shell.native_window import (
    MATERIAL_BY_NAME,
    material_name_for,
    is_system_dark,
    resolve_dark_mode,
    resolved_dark,
    set_on_change,
    watch_key,
    resolved_dark_from_disk,
    apply_vibrancy_patch,
)
from fa_gui.theme.shell.appearance import (
    SCHEMA_VERSION,
    DEFAULTS,
    DEFAULT_OPACITY_BLUR_ACTIVE,
    DEFAULT_OPACITY_NO_BLUR,
    resolve_opacity,
    tint_alpha,
    PRESENTATIONS,
    TILE_EMOJI_STYLES,
    store_path,
    load,
    native_window_args,
    save,
)

__all__ = [
    # native_window
    "MATERIAL_BY_NAME",
    "material_name_for",
    "is_system_dark",
    "resolve_dark_mode",
    "resolved_dark",
    "set_on_change",
    "watch_key",
    "resolved_dark_from_disk",
    "apply_vibrancy_patch",
    # appearance
    "SCHEMA_VERSION",
    "DEFAULTS",
    "DEFAULT_OPACITY_BLUR_ACTIVE",
    "DEFAULT_OPACITY_NO_BLUR",
    "resolve_opacity",
    "tint_alpha",
    "PRESENTATIONS",
    "TILE_EMOJI_STYLES",
    "store_path",
    "load",
    "native_window_args",
    "save",
]
