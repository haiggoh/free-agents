# fa_gui/theme — What Sets Our Design Apart from Stock NiceGUI

This document records every widget we intentionally redesigned, so we never accidentally fall back to a stock NiceGUI default. The barrier test (`tests/test_gui_theme_barrier.py`) enforces this: any call to a forbidden default outside `theme/widgets.py` fails the build.

| Stock Default | Our Replacement | Why (User Ruling + Date/Commit) | Pinning Test |
|---|---|---|---|
| `ui.button` | `outline_button` — flat, unelevated, `no-caps`, `btn-outline` class | Flat outline buttons (no caps/shadow/primary blue) — user 2026-11-04, commit 41ac29c2 | `test_rendered_pages_carry_no_quasar_defaults` (every `.q-btn` has `btn-outline`, no primary blue) |
| `ui.switch` | `switch` — native checkbox styled as M3 pill, state on wrapper `aria-checked` | Stock `q-toggle` resisted restyling; aria-checked wrapper — commit ea31a619 | `test_rendered_pages_carry_no_quasar_defaults` (no `.q-toggle`) |
| `ui.toggle` | `cycle_row` — `< value >` with left/right arrows, keyboard support | Cycle rows with explicit arrows instead of toggle — user 2026-11-04 | `test_rendered_pages_carry_no_quasar_defaults` (no `.q-toggle` used as cycle) |
| `ui.checkbox` | Used only inside `switch` wrapper; never exposed directly | Binary choices use the pill switch; raw checkbox hidden — 2026-11-04 | `test_rendered_pages_carry_no_quasar_defaults` (no standalone `.q-checkbox`) |
| `ui.expansion` | `harmonica` — accordion with header (title + status) and expandable body | Replaces `q-expansion-item`; header carries live status — user 2026-12-01, 41ac29c2 | `test_rendered_pages_carry_no_quasar_defaults` (no `.q-expansion-item`) |
| `ui.input` | `text_input` — tile-styled with `gui-input` class | Tile-styled input matching metro aesthetic — user 2026-11-04, 41ac29c2 | `test_rendered_pages_carry_no_quasar_defaults` (no raw `.q-input` without `gui-input`) |
| `ui.select` | `cycle_row` / `appearance_cycle` — inline arrows instead of dropdown | Inline cycle UI matches csl; dropdown doesn't — user 2026-11-04 | `test_rendered_pages_carry_no_quasar_defaults` (no `.q-select`) |
| `ui.radio` | Never used; binary choices use `switch` | Radio groups not in our design — user 2026-11-04 | `test_rendered_pages_carry_no_quasar_defaults` (no `.q-radio`) |
| `ui.slider` | Never used; numeric steppers use cycle arrows | Sliders not in our design — user 2026-11-04 | `test_rendered_pages_carry_no_quasar_defaults` (no `.q-slider`) |
| `ui.link` | `action_link` (external, new tab) / `nav_link` (internal SPA) | Action links styled as rows, not bare links; internal nav uses semantic `<a>` with menu-item styling — 2026-12-02, 41ac29c2 | `test_rendered_pages_carry_no_quasar_defaults` (external links have `action-link`, internal have `nav-row`) |

## Additional Design Deltas (Not Direct Widget Replacements)

| Aspect | Stock NiceGUI | Our Design | Why |
|---|---|---|---|
| `id` on Quasar elements | Auto-generated `id` attributes | **No `id` on any Quasar element** — NiceGUI 3.19 drops them | Commit 5ac79654; barrier test asserts no `id` on rendered controls |
| Emoji font stack | System default | **Subdued/Noto/full** configurable per-tile; tile emoji stacked above label | User 2026-11-09, 2026-12-01 |
| Tint layer + vibrancy | None | Single `#tint-layer` with `--ta` opacity CSS var; dark-shell class drives color; native blur material on macOS | User 2026-11-08, 2026-12-01 |
| Button text transform | `text-transform: uppercase` (Quasar `no-caps` only on flat) | **`text-transform: none`** on all buttons — `btn-outline` enforces this | `test_rendered_pages_carry_no_quasar_defaults` checks computed style |
| Box shadow | Quasar default elevation shadows | **`box-shadow: none`** on all buttons — flat design | `test_rendered_pages_carry_no_quasar_defaults` checks computed style |
| Primary blue background | `rgb(25, 118, 210)` (Quasar primary) | **Never used** — `btn-outline` uses theme accent colors | `test_rendered_pages_carry_no_quasar_defaults` asserts `background-color !== rgb(25, 118, 210)` |

## How the Barrier Works

1. **`FORBIDDEN_DEFAULTS`** in `widgets.py` lists every stock call we banned, with the reason.
2. **`THEMED_BUTTON_CLASSES`** defines the only allowed button class (`btn-outline`).
3. **`test_no_stock_widgets_outside_theme`** — AST scan over `bin/fa_gui/**/*.py` (except `theme/widgets.py`) that resolves all `nicegui` import aliases and flags any call to a forbidden key.
4. **`test_barrier_catches_planted_aliases`** — Proves the scanner catches all three alias forms (`ui.button`, `_ui.button`, `from nicegui.ui import button`).
5. **`test_rendered_pages_carry_no_quasar_defaults[target, mode]`** — For every `crawl_targets()` route in light AND dark mode: no `.q-toggle`, `.q-checkbox`, `.q-expansion-item`, `.q-radio`, `.q-slider`; every `.q-btn` has `btn-outline`, computed `text-transform: none`, `box-shadow: none`, `background-color !== rgb(25, 118, 210)`.
6. **`test_design_record_covers_every_forbidden_default`** — Every `FORBIDDEN_DEFAULTS` key appears in this README table.

## Mutation Proof

Add `ui.button("x")` to `app.py` → AST test RED and rendered test RED; remove → GREEN. This proves the barrier is not green-by-accident.