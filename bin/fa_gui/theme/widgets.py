"""Widget components for fa_gui theme (plan Task C2).

Liftable: imports only nicegui + stdlib. No app internals.
Each widget returns the NiceGUI element it builds; callers wire handlers via
the returned element's .on() or properties.
"""
from __future__ import annotations   # 3.9 floor: X | Y annotations stay unevaluated

from dataclasses import dataclass
from typing import Callable

from nicegui import ui


# ------------------------------------------------------------------------- default-widget barrier ----
# Stock NiceGUI calls we intentionally redesigned. Any call to these outside
# bin/fa_gui/theme/widgets.py is a regression — the barrier test (C3) flags it.
# Each entry: stock call path -> reason (user ruling + date/commit).
FORBIDDEN_DEFAULTS: dict[str, str] = {
    "ui.button": "flat outline buttons (no caps/shadow/primary blue) — user 2026-11-04, 41ac29c2",
    "ui.switch": "aria-checked wrapper pill switch (stock q-toggle resisted restyling) — ea31a619",
    "ui.toggle": "cycle_row widget with < value > and left/right arrows — user 2026-11-04",
    "ui.checkbox": "used inside switch wrapper; raw checkbox not exposed — 2026-11-04",
    "ui.expansion": "harmonica widget replaces q-expansion-item — user 2026-12-01, 41ac29c2",
    "ui.input": "tile-styled gui-input class — user 2026-11-04, 41ac29c2",
    "ui.select": "cycle_row / appearance_cycle replace q-select — user 2026-11-04",
    "ui.radio": "never used; binary choices use switch — user 2026-11-04",
    "ui.slider": "never used; numeric steppers use cycle arrows — user 2026-11-04",
    "ui.link": "action_link (external, new tab) or nav_link (internal SPA) — 2026-12-02, 41ac29c2",
}

# The only button class our theme allows; every rendered .q-btn must carry this.
THEMED_BUTTON_CLASSES = ("btn-outline",)


@dataclass(frozen=True)
class HarmonicaRow:
    """One collapsible row for the harmonica (accordion) widget.

    key: stable identifier for this row
    title: headline text shown in the header
    status: right-aligned status text (e.g. "✓ Saved", "· Missing")
    build_body: zero-arg callable that builds the expanded body content
                (called once when the row is first expanded)
    """
    key: str
    title: str
    status: str
    build_body: Callable[[], None]
    status_ref: "dict | None" = None   # if given, the widget stores its status label here
                                        # under 'v' so the caller can set_text after a save


def outline_button(text: str, on_click: Callable[[], None]) -> ui.button:
    """Flat, unelevated, no-caps button with btn-outline class."""
    btn = ui.button(text, on_click=on_click).props('flat unelevated no-caps').classes('btn-outline')
    return btn


def action_link(text: str, url: str) -> ui.link:
    """Link that opens in a new tab with action-link class."""
    return ui.link(text, url, new_tab=True).classes('action-link')


def nav_link(text: str, target: str, on_click: Callable[[], None] | None = None) -> ui.link:
    """Internal SPA navigation link with menu-item styling.

    Uses NiceGUI's ui.link for proper <a> tag semantics and SPA routing.
    If on_click is provided, it's called in addition to navigation.
    """
    def _handler():
        if on_click:
            on_click()
    link = ui.link(text, target).classes('menu-item action-row nav-row')
    if on_click:
        link.on('click', _handler)
    return link


def menu_row(text: str, on_click: Callable[[], None], data: dict[str, str] | None = None) -> ui.label:
    """Clickable label styled as a menu/action row."""
    lbl = ui.label(text).classes('menu-item row-action')
    lbl.on('click', on_click)
    if data:
        for k, v in data.items():
            lbl.props[f'data-{k}'] = v
    return lbl


def switch(on: bool, on_toggle: Callable[[bool], None]) -> ui.element:
    """M3 pill switch: native checkbox styled via CSS.
    State lives on the wrapper's aria-checked (Quasar 3.19).
    """
    # a <label> wrapper: clicking anywhere on the pill toggles the checkbox natively
    wrapper = ui.element('label').classes('switch-wrapper switch')   # .switch + aria-checked both on the wrapper
    with wrapper:
        def _on_change(e, ot=on_toggle, w=wrapper):
            w.props['aria-checked'] = str(e.value).lower()   # wrapper state IS the contract
            ot(e.value)
        cb = ui.checkbox('', value=on, on_change=_on_change)
        cb.props['aria-label'] = 'toggle'
        cb.props['role'] = 'switch'
        wrapper.props['aria-checked'] = str(on).lower()
    return wrapper


def cycle_row(name: str, value: str, on_step: Callable[[int], None]) -> ui.row:
    """Cycle row: <name>: < value > with left/right arrows.
    Left arrow steps -1, right arrow steps +1. Arrow between name and value.
    """
    row = ui.row().classes('cycle-row items-center gap-1 w-full')
    row.props['data-action'] = name
    with row:
        name_lbl = ui.label(f'{name}:').classes('cycle-name row-action')
        left = ui.label('<').classes('cycle-arrow cycle-left')
        val = ui.label(value).classes('cycle-value row-action')
        right = ui.label('>').classes('cycle-arrow cycle-right')
        name_lbl.on('click', lambda os=on_step: os(+1))  # csl parity: name click = +1 like value
        left.on('click', lambda os=on_step: os(-1))
        right.on('click', lambda os=on_step: os(+1))
        val.on('click', lambda os=on_step: os(+1))  # csl parity: click value = right arrow
    row.props('tabindex="0"')
    row.on('keydown', lambda e, os=on_step: _cycle_key(e, os))
    row.value_label = val   # callers point _cycle's label-update at the VISIBLE value
    return row


def _cycle_key(e, on_step: Callable[[int], None]) -> None:
    key = (e.args or {}).get('key')
    if key == 'ArrowLeft':
        on_step(-1)
    elif key in ('ArrowRight', 'Enter', ' '):
        on_step(+1)


def text_input(label: str, password: bool = False, placeholder: str = "",
               cls: str = 'w-full gui-input') -> ui.input:
    """Tile-styled input (gui-input class by default; pass cls for variants like gui-search)."""
    inp = ui.input(label, placeholder=placeholder).classes(cls)
    if password:
        inp.props('type="password"')
    return inp


def harmonica(rows: list[HarmonicaRow]) -> ui.column:
    """Accordion widget: each row has a header (title + right-aligned status)
    and an expandable body built by build_body().
    Triangle ▸/▾ indicates state. Body hidden until clicked.
    """
    col = ui.column().classes('w-full gap-1')
    with col:
        for hr in rows:
            open_state = {'v': False}
            # Header row — clickable, contains title + right-aligned status
            hdr = ui.row().classes('w-full items-center flex-nowrap menu-item group-header row-action')
            hdr.props['data-harmonica-key'] = hr.key
            hdr.props['data-provider'] = hr.key   # api_keys contract: header carries the provider slug
            with hdr:
                title_lbl = ui.label(f'▸ {hr.title}: {hr.status}').classes('grow min-w-0')
                # status kept in its own fixed-width right column for alignment
                status_lbl = ui.label(hr.status).classes('w-10 text-right provider-status shrink-0')
                if hr.status_ref is not None:
                    hr.status_ref['v'] = status_lbl

            body = ui.column().classes('w-full gap-1 pl-4')
            body.props['style'] = 'display:none'
            # body built EAGERLY (hidden): late-appending into an existing element breaks when
            # the page rerenders on prefetch (the captured element detaches) — build now
            with body:
                hr.build_body()

            def _toggle(tl=title_lbl, b=body, o=open_state):
                o['v'] = not o['v']
                tl.set_text(('▾ ' if o['v'] else '▸ ') + tl.text[2:])   # flip the triangle prefix
                b.props['style'] = '' if o['v'] else 'display:none'
            hdr.on('click', _toggle)
    return col
