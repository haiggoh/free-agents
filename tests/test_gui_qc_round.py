#!/usr/bin/env python3
"""tests/test_gui_qc_round.py — delivery-shaped QC for the 2026-12-01 GUI fixes (QC playbook:
assert the rendered/computed effect on a LIVE page, not the source).

Pins: (1) api-keys accordion rows clickable + hover + aligned to the headline inset;
(2) the translucent tint follows the dark-mode switch in the SAME paint (CSS-var + dark-shell
class rule, not a separate JS write); (3) lane lists show rows (visible, expanded).
"""
import os
import signal
import socket
import subprocess
import sys
import tempfile
import time
from pathlib import Path

import pytest

pytest.importorskip("nicegui", reason="GUI venv only (install/setup-gui.sh --dev)")
pytest.importorskip("playwright.sync_api", reason="GUI venv --dev only")

MAIN = Path(__file__).resolve().parents[1] / "bin/fa_gui/main.py"


def free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


class Server:
    def __init__(self, env=None):
        self.port = free_port()
        self.tmp = tempfile.TemporaryDirectory()
        e = {k: v for k, v in os.environ.items() if not k.startswith("PYTEST_")}
        e.update({"HOME": self.tmp.name, "FREE_AGENTS_CONFIG_DIR": self.tmp.name,
                  "CLAUDE_CONFIG_DIR": str(Path(self.tmp.name) / ".claude")})
        e.update(env or {})
        self.proc = subprocess.Popen([sys.executable, str(MAIN), "--browser", "--port", str(self.port)],
                                     env=e, cwd=self.tmp.name, stdout=subprocess.PIPE,
                                     stderr=subprocess.STDOUT, text=True, start_new_session=True)
        self.url = f"http://127.0.0.1:{self.port}/"
        deadline = time.time() + 90
        while time.time() < deadline:
            try:
                with socket.create_connection(("127.0.0.1", self.port), timeout=0.5):
                    return
            except OSError:
                if self.proc.poll() is not None:
                    raise RuntimeError("server died: " + (self.proc.stdout.read()[-2000:] if self.proc.stdout else ""))
                time.sleep(0.1)
        raise RuntimeError("server did not start")

    def stop(self):
        os.killpg(self.proc.pid, signal.SIGTERM)
        try:
            self.proc.wait(timeout=10)
        except subprocess.TimeoutExpired:
            os.killpg(self.proc.pid, signal.SIGKILL)
            self.proc.wait()
        self.tmp.cleanup()


@pytest.fixture(scope="module")
def srv():
    s = Server()
    yield s
    s.stop()


@pytest.fixture(scope="module")
def browser():
    from playwright.sync_api import sync_playwright
    with sync_playwright() as p:
        b = p.chromium.launch()
        yield b
        b.close()


def test_api_keys_accordion_rows_clickable_hover_aligned(srv, browser):
    page = browser.new_page()
    page.goto(srv.url + "api_keys")
    page.wait_for_selector(".apikeys-list .group-header", timeout=30000)   # harmonica nests headers one level down
    rows = page.query_selector_all(".apikeys-list .group-header")
    assert len(rows) >= 5, f"provider rows present: {len(rows)}"
    title_x = page.query_selector(".shell-root > div").bounding_box()["x"]  # headline (ui.label renders a div)
    for r in rows[:3]:
        assert r.evaluate("e=>getComputedStyle(e).cursor") == "pointer"
        # rows must start at the same x as the headline (the user-visible inset)
        assert abs(r.bounding_box()["x"] - title_x) <= 3, \
            f"row x {r.bounding_box()['x']} != title x {title_x}"
        assert r.evaluate("e=>getComputedStyle(e).paddingLeft") == "0px"
    r0 = rows[0]
    base_color = r0.evaluate("e=>getComputedStyle(e).color")
    r0.hover()
    page.wait_for_timeout(150)
    assert r0.evaluate("e=>getComputedStyle(e).color") != base_color, "hover must recolour the row"
    # 2026-12-02 regression (2efafbd1): the header row was built without `with hdr:`, so it was an
    # EMPTY 2px strip holding the click handler while the name/status labels sat beside it; the old
    # nextElementSibling check passed vacuously. Pin what the user sees and clicks instead.
    for r in rows:
        assert r.evaluate("e=>e.getBoundingClientRect().height") >= 16, "header row must not be an empty strip"
        name, status = r.query_selector_all(":scope > *")[:2]
        assert name.inner_text().startswith("▸ "), "provider name lives INSIDE the clickable header"
        assert status.bounding_box()["x"] > name.bounding_box()["x"] + 100, "status sits in the right column"
    status_x = {round(r.query_selector_all(":scope > *")[1].bounding_box()["x"]) for r in rows}
    assert len(status_x) == 1, f"status column must line up across rows: {status_x}"
    add_key = page.locator(".apikeys-list").get_by_role("button").filter(has_text="Add ").first   # "Add <Name> key" (B2 csl parity)
    assert not add_key.is_visible(), "detail starts collapsed"
    page.get_by_text(r0.inner_text().split("\n")[0].strip(), exact=True).click()   # the visible name text
    add_key.wait_for(state="visible", timeout=3000)
    assert r0.query_selector(":scope > *").inner_text().startswith("▾ "), "triangle flips on expand"
    hide = page.locator("[data-hide-provider]").first
    before = hide.inner_text()
    hide.click()
    page.wait_for_timeout(400)
    assert hide.inner_text() != before, "Hide/Show provider action row must respond to a click"
    hide.click()   # restore
    add_key.click()
    page.get_by_text("(hidden):").wait_for(state="visible", timeout=3000)   # Add-key inline dialog opens
    page.close()


def test_tint_follows_dark_switch_in_same_paint(srv, browser):
    page = browser.new_page()
    page.goto(srv.url + "theme_config")
    page.wait_for_selector('.appearance-row[data-key="dark_mode"]', timeout=30000)
    page.wait_for_selector("#tint-layer", timeout=10000)
    light_bg = page.evaluate("()=>getComputedStyle(document.getElementById('tint-layer')).backgroundColor")
    assert "255, 255, 255" in light_bg, light_bg   # rgba(...) at the store's opacity alpha
    page.click('.appearance-row[data-key="dark_mode"] .switch')   # the actual control
    # ONE joint evaluation proves the same-paint claim: the dark-shell class flip and the dark
    # tint ride the same CSS rule, so both must be true in a single snapshot (a fixed sleep
    # can't prove that, and a lagging second write made this test flake).
    page.wait_for_function("()=>document.querySelector('.shell-root').classList.contains('dark-shell') && getComputedStyle(document.getElementById('tint-layer')).backgroundColor.includes('20, 20, 20')", timeout=5000)
    page.close()


def test_lane_lists_show_rows_expanded(srv, browser, tmp_path):
    # seed the on-disk registry through a CSL_SELF stub (the DEFAULT loader path: csl --inventory)
    csl_stub = tmp_path / "csl-stub.sh"
    csl_stub.write_text("#!/usr/bin/env bash\n"
                        "if [ \"$1\" = \"--inventory\" ]; then\n"
                        "  printf 'on-disk\\tvllm-mlx\\teager\\toperator\\n'\n"
                        "fi\n")
    csl_stub.chmod(0o755)
    srv2 = Server(env={"CSL_SELF": str(csl_stub)})
    try:
        page = browser.new_page()
        page.goto(srv2.url + "local")
        page.wait_for_selector(".model-row", timeout=30000)   # visible WITHOUT clicking "Choose model"
        rows = page.query_selector_all(".model-row")
        assert len(rows) > 0, "local lane must show model rows (not hidden/collapsed)"
        hdr = page.query_selector(".lane-list .group-header")
        assert hdr and hdr.inner_text().startswith("▾"), "provider group starts expanded"
        page.close()
    finally:
        srv2.stop()
