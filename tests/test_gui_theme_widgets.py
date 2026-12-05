#!/usr/bin/env python3
"""C2 widget tests — delivery-shaped: a test-only page (/test_widgets, gated by
FA_GUI_TEST_WIDGETS=1 in app.py) mounts every theme widget with a visible effect, and each
test clicks/asserts the real DOM. Unit-level mutation tests below pin the widget contracts.
"""
import os
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(Path(__file__).resolve().parent))
from test_gui_browser import Server  # noqa: E402  (tests/ on path; same pattern as the crawl test)


@pytest.fixture(scope="module")
def browser():
    from playwright.sync_api import sync_playwright
    with sync_playwright() as pw:
        b = pw.chromium.launch()
        yield b
        b.close()


@pytest.fixture(scope="module")
def widgets_page(browser):
    srv = Server(env={"FA_GUI_TEST_WIDGETS": "1"})
    page = browser.new_page()
    page.goto(f"{srv.url}test_widgets")
    page.wait_for_selector('[data-test="btn-count"]', timeout=30000)
    yield page
    page.close()
    assert srv.stop() == []


def test_outline_button_click(widgets_page):
    p = widgets_page
    before = p.locator('[data-test="btn-count"]').inner_text()
    p.locator('.btn-outline:has-text("Save")').first.click()
    p.locator('[data-test="btn-count"]').wait_for_function(
        "(el, old) => el.textContent !== old", arg=before, timeout=5000)
    assert "1" in p.locator('[data-test="btn-count"]').inner_text()


def test_action_link_new_tab(widgets_page):
    link = widgets_page.locator('.action-link:has-text("Sign up")')
    assert link.count() == 1
    assert link.get_attribute("target") == "_blank"
    assert "action-link" in (link.get_attribute("class") or "")


def test_menu_row_click(widgets_page):
    p = widgets_page
    before = p.locator('[data-test="menu-count"]').inner_text()
    row = p.locator('.menu-item.row-action[data-hide-provider="test"]')
    assert row.count() == 1
    row.click()
    p.locator('[data-test="menu-count"]').wait_for_function(
        "(el, old) => el.textContent !== old", arg=before, timeout=5000)
    assert "1" in p.locator('[data-test="menu-count"]').inner_text()


def test_switch_aria_checked(widgets_page):
    p = widgets_page
    wrapper = p.locator('[data-test="switch"]')
    assert wrapper.get_attribute("aria-checked") == "false"
    # the native input stays hidden (Quasar); the visible .q-checkbox wrapper is the click target
    wrapper.locator('.q-checkbox').click()
    wrapper.wait_for_function("(el) => el.getAttribute('aria-checked') === 'true'", timeout=5000)
    assert wrapper.get_attribute("aria-checked") == "true"


def test_cycle_row_arrows(widgets_page):
    p = widgets_page
    lbl = p.locator('[data-test="cycle-count"]')
    assert lbl.inner_text() == "cycle: 2"
    row = p.locator('[data-test="cycle"]')
    row.locator(".cycle-left").click()
    lbl.wait_for_function("(el) => el.textContent === 'cycle: 1'", timeout=5000)
    row.locator(".cycle-right").click()
    lbl.wait_for_function("(el) => el.textContent === 'cycle: 2'", timeout=5000)


def test_cycle_row_rapid_clicks_settle(widgets_page):
    # 3 rapid right clicks from 2 settle to (2+3)%5 == 0 — no sleeps
    p = widgets_page
    lbl = p.locator('[data-test="cycle-count"]')
    right = p.locator('[data-test="cycle"]').locator(".cycle-right")
    for _ in range(3):
        right.click()
    lbl.wait_for_function("(el) => el.textContent === 'cycle: 0'", timeout=5000)
    assert lbl.inner_text() == "cycle: 0"


def test_text_input_password(widgets_page):
    p = widgets_page
    inner = p.locator('input[type="password"]')
    inner.wait_for(state="attached", timeout=5000)
    assert inner.count() == 1
    field = p.locator('.gui-input')
    field.wait_for(timeout=5000)
    assert field.count() == 1


def test_harmonica_header_and_expand(widgets_page):
    p = widgets_page
    hdr = p.locator('[data-harmonica-key="key1"]').first
    text = hdr.inner_text()
    assert "Provider One" in text and "Saved" in text
    hdr.click()
    p.wait_for_selector("text=Body content", timeout=5000)
    assert p.locator("text=Body content").count() == 1


# ---- Unit-level contract tests (widget props/classes without a browser) ----

def test_outline_button_props():
    from bin.fa_gui.theme.widgets import outline_button
    btn = outline_button('Test', lambda: None)
    props_str = ' '.join(btn.props.keys()) if hasattr(btn, 'props') else ''
    assert 'flat' in props_str and 'unelevated' in props_str and 'no-caps' in props_str
    assert 'btn-outline' in btn.classes


def test_action_link_new_tab_props():
    from bin.fa_gui.theme.widgets import action_link
    link = action_link('Test', 'https://example.com')
    assert link.props.get('target') == '_blank' or 'new_tab' in str(link.props)
    assert 'action-link' in link.classes


def test_menu_row_data_attrs():
    from bin.fa_gui.theme.widgets import menu_row
    row = menu_row('Test', lambda: None, data={'foo': 'bar'})
    assert row.props.get('data-foo') == 'bar'
    assert 'menu-item' in row.classes and 'row-action' in row.classes


def test_switch_aria_checked_wrapper():
    from bin.fa_gui.theme.widgets import switch
    sw = switch(True, lambda b: None)
    assert 'switch-wrapper' in sw.classes
    assert sw.props.get('aria-checked') in ('true', 'false')


def test_cycle_row_structure():
    from bin.fa_gui.theme.widgets import cycle_row
    cr = cycle_row('Test', '1', lambda d: None)
    assert 'cycle-row' in cr.classes


def test_text_input_class():
    from bin.fa_gui.theme.widgets import text_input
    inp = text_input('Label', password=True)
    assert 'gui-input' in inp.classes
    assert inp.props.get('type') == 'password'


def test_harmonica_structure():
    from bin.fa_gui.theme.widgets import harmonica, HarmonicaRow
    rows = [HarmonicaRow('k', 'Title', 'Status', lambda: None)]
    col = harmonica(rows)
    assert 'w-full' in col.classes and 'gap-1' in col.classes


if __name__ == '__main__':
    from bin.fa_gui.theme.widgets import (
        outline_button, action_link, menu_row, switch, cycle_row, text_input, harmonica, HarmonicaRow)
    print('Widget module imports OK')
