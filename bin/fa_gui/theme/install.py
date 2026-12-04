"""Install the fa_gui theme head HTML (tokens + light/dark CSS) into a NiceGUI app.

Liftable (plan C1): this package depends on nicegui + the stdlib only — copy
bin/fa_gui/theme/ into any NiceGUI project and call install() from your build().
"""
from pathlib import Path

_CSS = (Path(__file__).resolve().parent / "theme.css").read_text(encoding="utf-8")
_installed = False

# Phase 6: translucent white background — exactly ONE tint layer (#tint-layer div, styled
# per page from the appearance store so the slider is CSS-live); roots go transparent only
# while the layer exists (body:has(#tint-layer)). The window itself is made transparent via
# native window_args in main.py (native mode only). Foreground never gets a global opacity.


def install(shared: bool = True) -> None:
    """Add the theme <style> head HTML once per process (idempotent)."""
    global _installed
    if _installed:
        return
    from nicegui import ui
    ui.add_head_html(f"<style>{_CSS}</style>", shared=shared)
    _installed = True
