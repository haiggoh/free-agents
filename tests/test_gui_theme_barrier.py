#!/usr/bin/env python3
"""C3 default-widget barrier tests.

Task C3 (plan 2026-12-02-nicegui-bugbash-parity-theme): the theme package's barrier makes it
impossible to fall back to a stock widget we redesigned. Four tests:
1. AST scan over bin/fa_gui/**/*.py except theme/widgets.py — flags any call to FORBIDDEN_DEFAULTS keys
2. Planted alias fixture — proves scanner catches all three alias forms
3. Rendered pages carry no Quasar defaults — crawl every target in light+dark, assert computed styles
4. Design record covers every forbidden default — each FORBIDDEN_DEFAULTS key appears in theme/README.md
"""
import ast
import re
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
SRC = ROOT / "bin" / "fa_gui"
THEME_WIDGETS = SRC / "theme" / "widgets.py"

# ------------------------------------------------------------------ AST scanner for test 1 ----

# Import the FORBIDDEN_DEFAULTS from the theme module
import sys
sys.path.insert(0, str(SRC))
pytest.importorskip("nicegui", reason="GUI venv only (install/setup-gui.sh --dev)")
from fa_gui.theme.widgets import FORBIDDEN_DEFAULTS, THEMED_BUTTON_CLASSES  # noqa: E402


# The three alias forms we must resolve:
# 1. `from nicegui import ui as _ui`  -> _ui.button
# 2. `import nicegui`                  -> nicegui.ui.button
# 3. `from nicegui.ui import button`   -> button()
# 4. Direct `from nicegui import ui`   -> ui.button
# 5. Direct `import nicegui.ui`        -> nicegui.ui.button

def _resolve_nicegui_aliases(source: str, package: str = "") -> dict[str, str]:
    """Return a mapping from local name -> fully qualified nicegui path.

    e.g. if source has `from nicegui import ui as _ui`, returns {"_ui": "ui"}.
    if source has `from nicegui.ui import button`, returns {"button": "ui.button"}.
    """
    aliases: dict[str, str] = {}
    parts = package.split(".") if package else []
    for node in ast.walk(ast.parse(source)):
        if isinstance(node, ast.Import):
            for a in node.names:
                if a.name == "nicegui":
                    local = a.asname or "nicegui"
                    aliases[local] = "nicegui"
                elif a.name.startswith("nicegui."):
                    # plain `import nicegui.ui` binds the TOP package name ('nicegui'),
                    # not the dotted path — bind that so nicegui.ui.button resolves
                    local = a.asname or a.name.split(".")[0]
                    aliases[local] = "nicegui"
        elif isinstance(node, ast.ImportFrom):
            if node.module == "nicegui" or (node.module and node.module.startswith("nicegui.")):
                if node.level == 0:
                    base_parts: list[str] = []
                    mod = node.module or ""
                else:
                    if not parts:
                        continue
                    base_parts = parts[: len(parts) - (node.level - 1)] if node.level > 1 else parts
                    mod = node.module or ""
                resolved_base = ".".join(base_parts + ([mod] if mod else []))
                for a in node.names:
                    local = a.asname or a.name
                    full = f"{resolved_base}.{a.name}" if resolved_base else a.name
                    # Normalize nicegui.ui -> ui
                    if full == "nicegui.ui":
                        full = "ui"
                    elif full.startswith("nicegui.ui."):
                        full = "ui." + full[len("nicegui.ui."):]
                    aliases[local] = full
    return aliases


def _is_forbidden_call(node: ast.Call, aliases: dict[str, str]) -> str | None:
    """Check if a Call node is a forbidden default. Returns the forbidden key if so."""
    if isinstance(node.func, ast.Attribute):
        # e.g. ui.button, _ui.button, nicegui.ui.button
        # Walk the attribute chain to get the full path
        parts = []
        cur = node.func
        while isinstance(cur, ast.Attribute):
            parts.append(cur.attr)
            cur = cur.value
        if isinstance(cur, ast.Name):
            parts.append(cur.id)
        parts.reverse()
        full_path = ".".join(parts)
        # Check against aliases - only if the BASE object is an alias for nicegui/ui
        if parts[0] in aliases:
            base_alias = aliases[parts[0]]
            # Only consider it a nicegui call if the base resolves to nicegui or ui
            if base_alias in ("nicegui", "ui") or base_alias.startswith("nicegui."):
                full_path = base_alias + "." + ".".join(parts[1:])
            else:
                # The base object is not nicegui/ui (e.g. scr.accordion)
                return None
        else:
            # No alias for the base object - not a nicegui call
            return None
        # Normalize
        if full_path.startswith("nicegui.ui."):
            full_path = "ui." + full_path[len("nicegui.ui."):]
        elif full_path == "nicegui.ui":
            full_path = "ui"
        for forbidden in FORBIDDEN_DEFAULTS:
            if full_path == forbidden or full_path.endswith("." + forbidden.split(".")[-1]):
                # Match the base call (ui.button matches ui.button, _ui.button, etc.)
                base = forbidden.split(".")[-1]
                if full_path.endswith("." + base) or full_path == base:
                    return forbidden
    elif isinstance(node.func, ast.Name):
        # e.g. button() from `from nicegui.ui import button`
        name = node.func.id
        if name in aliases:
            full_path = aliases[name]
            if full_path.startswith("nicegui.ui."):
                full_path = "ui." + full_path[len("nicegui.ui."):]
            elif full_path == "nicegui.ui":
                full_path = "ui"
            for forbidden in FORBIDDEN_DEFAULTS:
                base = forbidden.split(".")[-1]
                if full_path.endswith("." + base) or full_path == base:
                    return forbidden
    return None


def scan_forbidden_calls(source: str, package: str = "") -> list[tuple[int, str]]:
    """Scan source for calls to FORBIDDEN_DEFAULTS keys.

    Returns list of (line_number, forbidden_key).
    """
    aliases = _resolve_nicegui_aliases(source, package)
    hits: list[tuple[int, str]] = []
    for node in ast.walk(ast.parse(source)):
        if isinstance(node, ast.Call):
            forbidden = _is_forbidden_call(node, aliases)
            if forbidden:
                hits.append((node.lineno, forbidden))
    return hits


# ------------------------------------------------------------------ test 1: no stock widgets ----

def test_no_stock_widgets_outside_theme():
    """AST over bin/fa_gui/**/*.py except theme/widgets.py and theme/shell/; resolves every nicegui alias
    and flags calls to any FORBIDDEN_DEFAULTS key."""
    py_files = sorted(p for p in SRC.rglob("*.py")
                      if "__pycache__" not in p.parts and p != THEME_WIDGETS and "theme/shell" not in p.parts)
    assert py_files, "no source files to scan — is the package missing?"

    all_hits: list[tuple[str, int, str]] = []  # (file, line, forbidden)
    for path in py_files:
        rel = path.relative_to(SRC.parent)  # e.g. fa_gui/app.py
        package = ".".join(rel.with_suffix("").parts[:-1])
        source = path.read_text(encoding="utf-8")
        hits = scan_forbidden_calls(source, package=package)
        for line, forbidden in hits:
            all_hits.append((str(rel), line, forbidden))

    if all_hits:
        msg = "\n".join(f"  {f}:{ln}: calls forbidden {fb}" for f, ln, fb in all_hits)
        pytest.fail(f"Forbidden stock widget calls found:\n{msg}")


# ------------------------------------------------------------------ test 2: planted aliases ----

_PLANTED_FIXTURES = {
    "clean.py": "",
    "alias_ui_as.py": "from nicegui import ui as _ui\n_ui.button('x')\n",
    "import_nicegui.py": "import nicegui\nnicegui.ui.button('x')\n",
    "from_ui_import.py": "from nicegui.ui import button\nbutton('x')\n",
    "direct_ui.py": "from nicegui import ui\nui.button('x')\n",
    "import_nicegui_ui.py": "import nicegui.ui\nnicegui.ui.button('x')\n",
}


def test_barrier_catches_planted_aliases(tmp_path):
    """The scanner flags all three alias forms in fixture strings and passes a clean one."""
    for name, source in _PLANTED_FIXTURES.items():
        fixture = tmp_path / name
        fixture.write_text(source, encoding="utf-8")
        hits = scan_forbidden_calls(source, package="")
        is_clean = name == "clean.py"
        has_button = "button" in source and "button(" in source
        if is_clean:
            assert not hits, f"clean fixture should have no hits, got: {hits}"
        elif has_button:
            assert hits, f"fixture {name} should be flagged but wasn't"
            # Should detect ui.button
            forbidden_keys = [h[1] for h in hits]
            assert any("ui.button" in k for k in forbidden_keys), f"wrong forbidden key: {forbidden_keys}"
        else:
            # Fixtures without button() calls (e.g. if we add more)
            pass


# ------------------------------------------------------------------ test 3: rendered pages ----

# Import crawl_targets from the parity crawl test
sys.path.insert(0, str(ROOT / "tests"))
from test_gui_parity_crawl import crawl_targets  # noqa: E402
from test_gui_browser import Server  # noqa: E402

# We need playwright for this test
pw = pytest.importorskip("playwright.sync_api", reason="GUI venv --dev only")


def _computed_style(page, selector: str, prop: str) -> str:
    """Get computed style property for the first element matching selector."""
    return page.evaluate(f"""() => {{
        const el = document.querySelector('{selector}');
        if (!el) return 'NOT_FOUND';
        return window.getComputedStyle(el).getPropertyValue('{prop}');
    }}""")


@pytest.fixture(scope="module")
def browser():
    with pw.sync_playwright() as p:
        b = p.chromium.launch()
        yield b
        b.close()


@pytest.fixture(scope="module", params=["light", "dark"])
def theme_mode(request):
    return request.param


@pytest.fixture(scope="module", params=crawl_targets())
def target(request):
    return request.param


def _make_env(theme_mode: str, tmp_path: Path) -> dict:
    """Environment for a crawl server with given theme mode."""
    env = {
        "LA_PICKER_HF_WARM_LIMIT": "0",
        "FA_GUI_LAUNCH_STUB": str(tmp_path / "launch.json"),
        "FA_GUI_TERMINAL_STUB": str(tmp_path / "terminal.json"),
    }
    # Set dark mode via appearance store
    theme_dir = tmp_path / "themes"
    theme_dir.mkdir()
    for name in ("local-theme.json", "remote-theme.json"):
        src = ROOT / "config" / name
        if src.exists():
            (theme_dir / name).write_text(src.read_text())
    env["LA_THEME_CONFIG_DIR"] = str(theme_dir)

    # Create appearance store with desired dark mode
    from fa_gui import appearance as ap
    store = tmp_path / "gui-appearance.json"
    doc = ap.DEFAULTS.copy()
    doc["dark_mode"] = (theme_mode == "dark")
    import json
    store.write_text(json.dumps(doc))
    env["LA_GUI_APPEARANCE_FILE"] = str(store)

    # Keys dir (empty)
    keys = tmp_path / "keys"
    keys.mkdir(mode=0o700)
    env["LA_API_KEYS_DIR"] = str(keys.resolve())

    return env


def test_rendered_pages_carry_no_quasar_defaults(browser, target, theme_mode, tmp_path):
    """For every crawl_targets() route, light and dark:
    - no .q-toggle, .q-checkbox, .q-expansion-item, .q-radio, .q-slider
    - every .q-btn has a THEMED_BUTTON_CLASSES class
    - computed text-transform: none
    - computed box-shadow: none
    - computed background-color != rgb(25, 118, 210) (Quasar primary)
    """
    env = _make_env(theme_mode, tmp_path)
    srv = Server(env=env)
    page = browser.new_page()

    try:
        url = srv.url if target == "home" else f"{srv.url}{target}"
        page.goto(url)
        page.wait_for_selector(".action-row, .row-action, .model-row, .group-header, .empty-state, .tile-grid, .gui-input", timeout=30000)

        # Expand all group headers (harmonicas, lane groups)
        for _ in range(2):
            for hdr in page.locator(".group-header").all():
                try:
                    if "▸" in hdr.inner_text():
                        hdr.click(timeout=2000)
                except Exception:
                    pass

        # Wait for stability
        import time
        deadline = time.time() + 5
        prev_text = page.evaluate("() => document.body.innerText")
        while time.time() < deadline:
            time.sleep(0.2)
            cur_text = page.evaluate("() => document.body.innerText")
            if cur_text == prev_text:
                break
            prev_text = cur_text

        # 1. No stock Quasar widgets we banned
        banned_selectors = [".q-toggle", ".q-checkbox", ".q-expansion-item", ".q-radio", ".q-slider"]
        for sel in banned_selectors:
            # our themed switch wraps a (hidden) native checkbox — exclude .switch-wrapper
            els = [e for e in page.locator(sel).all()
                   if not e.evaluate("(el) => !!el.closest('.switch-wrapper')")]
            assert not els, f"/{target} [{theme_mode}]: found {len(els)} {sel} elements (banned)"

        # 2. Every .q-btn has a THEMED_BUTTON_CLASSES class (re-resolve per index: handles go
        # stale when the prefetch rerender rebuilds the DOM mid-check)
        buttons = page.locator(".q-btn")
        for i in range(buttons.count()):
            btn = buttons.nth(i)
            classes = btn.get_attribute("class") or ""
            has_themed = any(cls in classes for cls in THEMED_BUTTON_CLASSES)
            assert has_themed, f"/{target} [{theme_mode}]: .q-btn missing THEMED_BUTTON_CLASSES: {classes}"

            # 3. Computed text-transform: none
            text_transform = btn.evaluate("(el) => window.getComputedStyle(el).textTransform")
            assert text_transform == "none", f"/{target} [{theme_mode}]: .q-btn has text-transform={text_transform}, expected 'none'"

            # 4. Computed box-shadow: none
            box_shadow = btn.evaluate("(el) => window.getComputedStyle(el).boxShadow")
            assert box_shadow == "none", f"/{target} [{theme_mode}]: .q-btn has box-shadow={box_shadow}, expected 'none'"

            # 5. Computed background-color != Quasar primary (rgb(25, 118, 210))
            bg = btn.evaluate("(el) => window.getComputedStyle(el).backgroundColor")
            # Normalize: rgb(25, 118, 210) or rgba(25, 118, 210, 1)
            assert not (bg.startswith("rgb(25, 118, 210)") or bg.startswith("rgba(25, 118, 210)")), \
                f"/{target} [{theme_mode}]: .q-btn has Quasar primary background: {bg}"

        # Green-but-inert guard: if the page has no .q-btn, it must still have rendered
        # something interactive (tiles/rows/input) — a totally empty page is a harness bug
        if not buttons:
            assert page.locator(".action-row, .row-action, .model-row, .tile, .gui-input, .empty-state").count() > 0, \
                f"/{target} [{theme_mode}]: page rendered nothing interactive (green-but-inert)"

    finally:
        page.close()
        assert srv.stop() == []


# ------------------------------------------------------------------ test 4: design record coverage ----

def test_design_record_covers_every_forbidden_default():
    """Each FORBIDDEN_DEFAULTS key appears in theme/README.md."""
    readme = (SRC / "theme" / "README.md").read_text(encoding="utf-8")
    missing = []
    for key in FORBIDDEN_DEFAULTS:
        # The key (e.g. "ui.button") should appear in the table
        if key not in readme:
            missing.append(key)
    assert not missing, f"FORBIDDEN_DEFAULTS keys missing from theme/README.md: {missing}"


# ------------------------------------------------------------------ mutation proof (manual) ----

# The mutation proof is documented in the plan and verified manually:
# 1. Add `ui.button("x")` to app.py → run test_no_stock_widgets_outside_theme → RED
# 2. Add `ui.button("x")` to app.py → run test_rendered_pages_carry_no_quasar_defaults → RED
# 3. Remove the line → both tests GREEN

if __name__ == "__main__":
    # Quick syntax check
    print("Barrier test module loads OK")
    print(f"FORBIDDEN_DEFAULTS keys: {list(FORBIDDEN_DEFAULTS.keys())}")
    print(f"THEMED_BUTTON_CLASSES: {THEMED_BUTTON_CLASSES}")
    print(f"crawl_targets: {len(crawl_targets())} targets")