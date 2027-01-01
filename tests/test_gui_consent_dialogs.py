#!/usr/bin/env python3
"""GUI consent dialogs (close-gaps Task 4, GAPS #3): the API-keys screen's paid-fallback and
meta.ai guest rows ask first, exactly like csl's ConfirmPanels — the same question/detail copy
(paid_lane_policy.consent_text / meta_ai_policy.warning_text), Yes saves the opt-in (meta.ai also
dispatches the browser-venv install when it is missing), No saves nothing and says so."""
import json
import sys
import time
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent / "lib"))
import gui_deps  # noqa: E402

gui_deps.require("nicegui", "GUI venv only (install/setup-gui.sh --dev)")
pw = gui_deps.require("playwright.sync_api", "GUI venv --dev only")

sys.path.insert(0, str(Path(__file__).resolve().parent))
from test_gui_browser import Server  # noqa: E402

PAID = "Allow paid models as fallback"
META = "meta.ai guest lane"


@pytest.fixture(scope="module")
def browser():
    with pw.sync_playwright() as p:
        b = p.chromium.launch()
        yield b
        b.close()


def _wait(pred, timeout=15.0):
    deadline = time.time() + timeout
    while time.time() < deadline:
        if pred():
            return True
        time.sleep(0.1)
    return False


def _registry(srv) -> dict:
    # the server's FREE_AGENTS_CONFIG_DIR is its temp dir; read it back through the real loader
    sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "bin"))
    import session_menu_state as sms
    return dict(sms.load(srv.tmp.name).local_registry)


def _open(page, srv, needle):
    page.goto(f"{srv.url}api_keys")
    row = page.locator(".action-row", has_text=needle).first
    row.wait_for(timeout=20000)
    assert "OFF" in row.inner_text()
    row.click()
    page.wait_for_selector(".q-dialog", timeout=10000)
    return page.locator(".q-dialog")


def test_paid_fallback_yes_saves_and_row_flips(browser, tmp_path):
    srv = Server(env={"FA_GUI_LAUNCH_STUB": str(tmp_path / "launch.json")})
    try:
        page = browser.new_page()
        dlg = _open(page, srv, PAID)
        assert "paid" in dlg.inner_text().lower()
        dlg.locator("button", has_text="Yes, allow paid fallback").click()
        assert _wait(lambda: _registry(srv).get("paid_fallback_models") is True), _registry(srv)
        page.goto(f"{srv.url}api_keys")
        row = page.locator(".action-row", has_text=PAID).first
        row.wait_for(timeout=20000)
        assert "ON" in row.inner_text()
    finally:
        assert srv.stop() == []


def test_paid_fallback_no_saves_nothing(browser, tmp_path):
    srv = Server(env={"FA_GUI_LAUNCH_STUB": str(tmp_path / "launch.json")})
    try:
        page = browser.new_page()
        dlg = _open(page, srv, PAID)
        dlg.locator("button", has_text="No").click()
        assert _wait(lambda: "nothing was saved" in page.locator("body").inner_text())
        assert "paid_fallback_models" not in _registry(srv)
    finally:
        assert srv.stop() == []


def test_meta_ai_yes_saves_and_dispatches_the_browser_install(browser, tmp_path):
    stub = tmp_path / "launch.json"
    srv = Server(env={"FA_GUI_LAUNCH_STUB": str(stub)})
    try:
        page = browser.new_page()
        dlg = _open(page, srv, META)
        assert "meta.ai" in dlg.inner_text()
        dlg.locator("button", has_text="Yes, turn on the meta.ai guest lane").click()
        assert _wait(lambda: stub.exists()), "Yes did not dispatch the browser-venv install"
        argv = json.loads(stub.read_text())["argv"]
        assert argv[-1].endswith("install/setup-meta-ai-browser.sh"), argv
        assert _wait(lambda: any(v is True for k, v in _registry(srv).items() if "meta" in k)), _registry(srv)
    finally:
        assert srv.stop() == []


def test_meta_ai_no_saves_nothing(browser, tmp_path):
    stub = tmp_path / "launch.json"
    srv = Server(env={"FA_GUI_LAUNCH_STUB": str(stub)})
    try:
        page = browser.new_page()
        dlg = _open(page, srv, META)
        dlg.locator("button", has_text="No").click()
        assert _wait(lambda: "nothing was saved" in page.locator("body").inner_text())
        assert not any("meta" in k for k in _registry(srv)), _registry(srv)
        assert not stub.exists()
    finally:
        assert srv.stop() == []
