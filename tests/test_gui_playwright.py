"""tests/test_gui_playwright.py — Task 9 playwright tests: the GUI lanes drive the real shared
core. Run under the GUI venv:  ~/.local/share/free-agents/gui-venv/bin/python -m pytest -q tests/test_gui_playwright.py

Spawns bin/fa_gui/main.py --browser on a free port with stub launchers (CSL_SELF /
CSL_REMOTE_LAUNCHER emitting synthetic inventory, FAKE_DELAY to simulate slow loads) and a tmp
HOME/config dir. NOTE: on this loaded box the NiceGUI import+bind takes minutes — the fixture
polls the port instead of sleeping a fixed time."""
import json
import os
import socket
import subprocess
import sys
import tempfile
import time
import unittest
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
GUI_PY = Path(os.environ.get("FA_GUI_PY", str(Path.home() / ".local/share/free-agents/gui-venv/bin/python")))
sys.path.insert(0, str(ROOT / "bin"))
import session_picker_model as m2  # the test reads the SAME NOT_SET_LABEL constant csl uses

REMOTE_INV = ("nvidia-a\tnvidia\tNVIDIA A\tunknown\t0\t1\t0\tnvidia-a\n"
              "gemini-flash\tgemini\tGemini Flash\trenewing_free\t0\t1\t0\tgemini-flash\n")
LOCAL_INV = "qwen-3.8-operator\trapid\thigh\t\t\n"

STUB_HEAD = """#!/bin/sh
for a in "$@"; do [ "$a" = --inventory ] && { [ -n "$FAKE_DELAY" ] && sleep "$FAKE_DELAY"; cat <<'EOF'
"""
STUB_TAIL = """EOF
exit 0; }; done
echo ran "$@" >> "$STUB_LOG"
exit 0
"""


def free_port():
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


import pytest  # noqa: E402
pytest.importorskip("nicegui", reason="GUI venv only (install/setup-gui.sh --dev)")
pytest.importorskip("playwright.sync_api", reason="GUI venv --dev only")

class GuiApp:
    """One spawned GUI app in browser mode with stub launchers."""

    def __init__(self, inventory: str, fake_delay: str = "", pre_config: dict | None = None):
        self.tmp = tempfile.TemporaryDirectory()
        t = Path(self.tmp.name)
        stubs = t / "stubs"
        stubs.mkdir()
        for name, inv in (("csl", LOCAL_INV), ("remote-session.sh", inventory)):
            p = stubs / name
            p.write_text(STUB_HEAD + inv + STUB_TAIL)
            p.chmod(0o755)
        (t / "stub.log").touch()
        self.cfg = t / "config"
        self.cfg.mkdir()
        for name, content in (pre_config or {}).items():
            (self.cfg / name).write_text(content if isinstance(content, str) else json.dumps(content))
        self.launch_stub = t / "launch.json"
        self.port = free_port()
        env = dict(os.environ)
        env.update({
            "CSL_SELF": str(stubs / "csl"),
            "CSL_REMOTE_LAUNCHER": str(stubs / "remote-session.sh"),
            "FREE_AGENTS_CONFIG_DIR": str(self.cfg),
            "HOME": str(t),
            "FAKE_DELAY": fake_delay,
            "STUB_LOG": str(t / "stub.log"),
            "FA_GUI_LAUNCH_STUB": str(self.launch_stub),
            "LA_GUI_APPEARANCE_FILE": str(t / "gui-appearance.json"),
            "LA_HARDWARE": "mlx",
            # nicegui's pytest plugin redirects ui.run to NICEGUI_SCREEN_TEST_PORT when the
            # var is present — point it at our port so the child serves where we poll.
            "NICEGUI_SCREEN_TEST_PORT": str(self.port),
        })
        self.errlog = t / "app.err"
        self.proc = subprocess.Popen(
            [str(GUI_PY), str(ROOT / "bin/fa_gui/main.py"), "--browser", "--port", str(self.port)],
            cwd=ROOT, env=env, stdout=subprocess.DEVNULL, stderr=open(self.errlog, "w"))
        self.base = f"http://127.0.0.1:{self.port}"
        deadline = time.time() + 420
        while time.time() < deadline:
            try:
                urllib.request.urlopen(self.base + "/", timeout=3)
                return
            except Exception:
                if self.proc.poll() is not None:
                    tail = self.errlog.read_text()[-1500:] if self.errlog.exists() else ""
                    raise RuntimeError(f"gui app exited early (rc={self.proc.returncode}): {tail}")
                time.sleep(10)
        raise RuntimeError("gui app did not come up in 420s")

    def stop(self):
        self.proc.terminate()
        try:
            self.proc.wait(timeout=10)
        except subprocess.TimeoutExpired:
            self.proc.kill()
        self.tmp.cleanup()


class GuiPlaywrightTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        from playwright.sync_api import sync_playwright
        cls.app = GuiApp(REMOTE_INV)
        cls.pw = sync_playwright().start()
        cls.browser = cls.pw.chromium.launch()

    @classmethod
    def tearDownClass(cls):
        cls.browser.close()
        cls.pw.stop()
        cls.app.stop()

    def page(self):
        p = self.browser.new_page(viewport={"width": 1280, "height": 800})
        p.goto(self.app.base + "/")
        try:
            p.wait_for_selector('.nav-row[data-target="remote"]', timeout=240000)
        except Exception:
            print("PAGE CONTENT ON TIMEOUT:", p.content()[:600], flush=True)
            raise
        return p

    def expand_provider_groups(self, p):
        # paint() rebuilds the list on every toggle, so re-query the headers after each
        # click — a stale element reference silently misses
        while True:
            hdrs = p.locator(".lane-list .group-header")
            clicked = False
            for i in range(hdrs.count()):
                h = hdrs.nth(i)
                if "▸" in h.inner_text():
                    h.click()
                    clicked = True
                    p.wait_for_timeout(500)
                    break
            if not clicked:
                return

    def open_groups(self, p):
        # lane screens start with "Model settings" / "Advanced" folded (csl parity) — wait for
        # the headers to render (SPA nav is async), expand any still showing ▸, then wait until
        # a cycle row is actually visible
        # only the lane fold headers — the model list's provider headers reuse .group-header
        # (inside the hidden list box) and clicking one of those times out as invisible
        p.wait_for_selector('.group-header[data-group="model"], .group-header[data-group="settings"]',
                            timeout=120000)
        for sel in ("model", "settings"):
            hdr = p.locator(f'.group-header[data-group="{sel}"]')
            if "▸" in hdr.inner_text():
                hdr.click()
        p.wait_for_selector(".cycle-row", state="visible", timeout=120000)

    def test_lane_groups_collapse_and_expand(self):
        p = self.page()
        p.click('.nav-row[data-target="remote"]')
        p.wait_for_selector(".group-header", timeout=240000)
        hdrs = {h.get_attribute("data-group"): h for h in p.locator(".group-header").all()}
        self.assertIn("model", hdrs)
        self.assertIn("settings", hdrs)
        self.assertIn("Model settings", hdrs["model"].inner_text())
        self.assertIn("Advanced", hdrs["settings"].inner_text())
        hdr = hdrs["model"]
        box = hdr.locator("xpath=following-sibling::div[1]")
        arrow0 = "▸" in hdr.inner_text()
        vis0 = box.is_visible()
        hdr.click()
        p.wait_for_timeout(800)
        self.assertNotEqual("▸" in hdr.inner_text(), arrow0, "header click must flip the triangle")
        self.assertNotEqual(box.is_visible(), vis0, "header click must fold/expand the group box")
        if not box.is_visible():                       # make sure it ends expanded
            hdr.click()
            p.wait_for_timeout(800)
        self.assertGreaterEqual(box.locator(".cycle-row", has_text="Effort").count(), 1,
                                "Model settings group must hold the effort/temperature/thinking rows")
        p.close()

    def test_model_list_scrolls_internally_infobox_pinned(self):
        # user 2026-11-05: an expanded long model list must scroll the LIST, not the window —
        # the infobox stays pinned to the bottom of the window
        p = self.page()
        p.click('.nav-row[data-target="remote"]')
        p.wait_for_selector(".gui-search input", timeout=240000)
        # lane lists are open by default since 3443bcd9 — no reveal click
        p.wait_for_selector(".lane-list .group-header", timeout=240000)
        p.locator(".lane-list .group-header").first.click()     # expand the provider group
        p.wait_for_selector(".model-row", state="visible", timeout=120000)
        lst = p.locator(".lane-list")
        self.assertEqual(lst.evaluate("e=>getComputedStyle(e).overflowY"), "auto",
                         "the model list itself must be the scroller")
        doc_h = p.evaluate("()=>document.scrollingElement.scrollHeight")
        win_h = p.evaluate("()=>window.innerHeight")
        self.assertLessEqual(doc_h, win_h + 1, "the window must not scroll with the list open")
        info = p.locator("#infobox")
        self.assertTrue(info.is_visible())
        box = info.bounding_box()
        self.assertLess(abs((box["y"] + box["height"]) - win_h), 48,
                        "infobox must sit at the bottom of the window (shell p-6 + mt-2 ≈ 32-40px)")
        p.close()

    def test_list_min_height_and_emergency_window_scroll(self):
        # user 2026-11-05: the fixed shell is the NORM (window never scrolls, list scrolls
        # internally, infobox pinned); window-level scroll is the EMERGENCY exception, only
        # when the list area would shrink below ~4 rows (groups expanded + short window)
        p = self.page()
        p.click('.nav-row[data-target="remote"]')
        p.wait_for_selector(".gui-search input", timeout=240000)
        shell = p.locator(".lane-shell")
        self.assertLessEqual(shell.evaluate("e=>e.scrollHeight"), shell.evaluate("e=>e.clientHeight") + 1,
                             "norm: the window must not scroll")
        # lane lists are open by default since 3443bcd9 — no reveal click
        p.wait_for_selector(".lane-list .group-header", timeout=120000)
        p.locator(".lane-list .group-header").first.click()      # expand provider group
        p.wait_for_selector(".model-row", state="visible", timeout=120000)
        self.open_groups(p)                                        # expand Model settings + Advanced too
        p.set_viewport_size({"width": 1280, "height": 500})        # short window
        p.wait_for_timeout(800)
        lst = p.locator(".lane-list")
        self.assertGreaterEqual(lst.evaluate("e=>e.getBoundingClientRect().height"), 130,
                                "list keeps >= ~4 rows even in a short window (min-height)")
        self.assertEqual(lst.evaluate("e=>getComputedStyle(e).overflowY"), "auto")
        self.assertGreater(shell.evaluate("e=>e.scrollHeight"), shell.evaluate("e=>e.clientHeight"),
                           "emergency: shell scrolls only when the list area would be too small")
        p.close()

    def test_subscreens_render_via_generic_route(self):
        # continuation plan Phase 3: every buildable screen target renders its real rows
        # through the generic route (not the catch-all); unknown paths still get the
        # catch-all with a Back-to-Home link
        p = self.page()
        for target, needle in (("memguard", "RAM"), ("api_keys", "API"), ("theme_config", "Hue")):
            p.goto(f"{self.app.base}/{target}")
            p.wait_for_selector(".action-row, .cycle-row", timeout=240000)
            self.assertTrue(p.locator(".action-row, .cycle-row").count() > 0,
                            f"/{target} must render real rows")
            self.assertIn(needle, p.locator("body").inner_text(), f"/{target} content should mention {needle}")
        p.goto(f"{self.app.base}/definitely-not-a-screen")
        p.wait_for_selector(".menu-item", timeout=240000)
        self.assertIn("not built yet", p.content())
        p.close()

    def test_nav_home_remote_back(self):
        p = self.page()
        p.click('.nav-row[data-target="remote"]')
        p.wait_for_selector(".gui-search input", timeout=180000)
        self.assertIn("Remote", p.locator("#title").inner_text())
        p.click('.nav-row[data-target="home"]')
        p.wait_for_selector('.nav-row[data-target="remote"]', timeout=180000)
        self.assertIn("Session Launcher", p.locator("#title").inner_text())
        p.close()

    def test_search_filters_rows(self):
        p = self.page()
        p.click('.nav-row[data-target="remote"]')
        p.wait_for_selector(".gui-search input", timeout=240000)
        p.locator(".action-row", has_text="Choose model").first.click()   # open the list
        p.wait_for_selector(".lane-list .group-header", timeout=240000)
        self.expand_provider_groups(p)                                    # expand all provider groups
        p.wait_for_selector(".model-row", timeout=240000)
        self.assertEqual(p.locator(".model-row").count(), 2)
        p.fill(".gui-search input", "nvidia")
        p.wait_for_timeout(1500)
        self.assertEqual(p.locator(".model-row").count(), 1)
        self.assertIn("NVIDIA A", p.locator(".model-row").first.inner_text())
        p.close()

    def test_effort_select_persists_to_state_file(self):
        p = self.page()
        p.click('.nav-row[data-target="remote"]')
        p.wait_for_selector(".gui-search input", timeout=240000)
        self.open_groups(p)
        rows = p.locator(".cycle-row")
        rows.first.wait_for(state="visible", timeout=240000)
        before = rows.first.locator(".cycle-value").inner_text()
        rows.first.locator(".cycle-right").click()
        p.wait_for_timeout(2000)
        doc = json.loads((Path(self.app.cfg) / "session-menu.local.json").read_text())
        self.assertIn("remote_api_session", doc.get("effort", {}))
        after = rows.first.locator(".cycle-value").inner_text()
        self.assertNotEqual(before, after, "cycle ▶ must change the shown value")
        p.close()

    def test_binary_switch_toggles_state_and_animates(self):
        # delivery-level: click the switch -> aria-checked flips, the value label updates,
        # and the COMPUTED styles move (track grey<->black, knob slides 2px<->18px) —
        # Quasar keeps state on the wrapper's aria-checked, never on the hidden native
        # input, so :checked CSS would silently never fire (measured 2026-11-05).
        p = self.page()
        p.click('.nav-row[data-target="remote"]')
        self.open_groups(p)
        sw = p.locator(".switch").first
        sw.wait_for(state="visible", timeout=240000)
        row = sw.locator("xpath=ancestor::div[contains(@class,'cycle-row')]")
        aria_before = sw.get_attribute("aria-checked")
        val_before = row.locator(".cycle-value").inner_text()
        bg_before = sw.evaluate("e=>getComputedStyle(e).backgroundColor")
        knob_before = sw.evaluate("e=>getComputedStyle(e,'::after').left")
        sw.click()
        p.wait_for_timeout(2000)          # let the .18s CSS tween finish
        aria_after = sw.get_attribute("aria-checked")
        self.assertNotEqual(aria_before, aria_after, "click must flip aria-checked")
        self.assertNotEqual(val_before, row.locator(".cycle-value").inner_text(),
                            "value label must update after the toggle")
        bg_after = sw.evaluate("e=>getComputedStyle(e).backgroundColor")
        knob_after = sw.evaluate("e=>getComputedStyle(e,'::after').left")
        self.assertNotEqual(bg_before, bg_after, "track must fade grey<->black")
        self.assertNotEqual(knob_before, knob_after, "knob must slide left<->right")
        if aria_after == "true":
            self.assertEqual(bg_after, "rgb(0, 0, 0)")
            self.assertEqual(knob_after, "18px")
        else:
            self.assertEqual(bg_after, "rgb(187, 187, 187)")
            self.assertEqual(knob_after, "2px")
        # toggle back — the switch must be repeatable, not one-shot
        sw.click()
        p.wait_for_timeout(2000)
        self.assertEqual(sw.get_attribute("aria-checked"), aria_before, "second click must flip back")
        p.close()

    def test_binary_rows_on_off_sync_and_unset_label(self):
        # thinking row: switch and label must move together between ON and OFF — never None,
        # never a click that leaves the label unchanged (user 2026-11-05). None is the row's
        # ON/default state, so the switch starts ON.
        p = self.page()
        p.click('.nav-row[data-target="remote"]')
        self.open_groups(p)
        think = p.locator(".cycle-row", has_text="Thinking").first
        sw = think.locator(".switch")
        chip = think.locator(".cycle-value")
        v0 = chip.inner_text().strip()
        self.assertIn(v0, ("ON", "OFF"), f"binary label must be ON/OFF, got {v0!r}")
        self.assertEqual(sw.get_attribute("aria-checked"), "true" if v0 == "ON" else "false")
        w0 = chip.evaluate("e=>e.getBoundingClientRect().width")
        sw.click()
        p.wait_for_timeout(1500)
        v1 = chip.inner_text().strip()
        self.assertEqual(v1, "OFF" if v0 == "ON" else "ON", "label must flip in sync with the switch")
        self.assertNotIn(v1, ("None", ""))
        self.assertEqual(sw.get_attribute("aria-checked"), "true" if v1 == "ON" else "false")
        w1 = chip.evaluate("e=>e.getBoundingClientRect().width")
        self.assertEqual(w0, w1, "ON vs OFF chip must keep the switch in place (fixed min-width)")
        # temperature row: unset value shows the model's shared NOT_SET_LABEL, not ""/"None"
        temp = p.locator(".cycle-row", has_text="Temperature").first
        self.assertEqual(temp.locator(".cycle-value").inner_text().strip(), m2.NOT_SET_LABEL)
        p.close()

    def test_action_item_click_equals_control(self):
        # csl parity: the action item itself is the control — binary row click toggles like the
        # switch (label AND aria-checked move together), cycle row click steps +1 like ▶.
        p = self.page()
        p.click('.nav-row[data-target="remote"]')
        self.open_groups(p)
        think = p.locator(".cycle-row", has_text="Thinking").first
        v0 = think.locator(".cycle-value").inner_text().strip()
        think.locator(".cycle-name").click()          # click the item, not the switch
        p.wait_for_timeout(1500)
        v1 = think.locator(".cycle-value").inner_text().strip()
        self.assertEqual(v1, "OFF" if v0 == "ON" else "ON", "row click must toggle the binary row")
        self.assertEqual(think.locator(".switch").get_attribute("aria-checked"),
                         "true" if v1 == "ON" else "false", "switch visual must follow the row click")
        eff = p.locator(".cycle-row", has_text="Effort").first
        c0 = eff.locator(".cycle-value").inner_text().strip()
        eff.locator(".cycle-name").click()            # click the item, not the ▶ arrow
        p.wait_for_timeout(1500)
        c1 = eff.locator(".cycle-value").inner_text().strip()
        self.assertNotEqual(c0, c1, "row click on a cycle row must step +1 like the ▶ arrow")
        p.close()

    def test_model_row_click_launches(self):
        # csl parity: clicking a model row launches it directly (no Launch button) —
        # the LaunchRequest goes through the shared core's command_for into the stub
        p = self.page()
        p.click('.nav-row[data-target="remote"]')
        p.wait_for_selector(".gui-search input", timeout=240000)
        # lane lists are open by default since 3443bcd9 — no reveal click
        p.wait_for_selector(".lane-list .group-header", timeout=240000)
        self.expand_provider_groups(p)
        p.locator(".model-row").first.click()
        p.wait_for_timeout(3000)
        rec = json.loads(self.app.launch_stub.read_text())
        self.assertIn("--model", rec["argv"])          # remote lane: remote-session.sh --model <alias>
        self.assertIn("nvidia-a", rec["argv"])
        p.close()


    def test_two_clients_have_independent_state(self):
        # Continuation plan Phase 2: per-client state (toggle/launch hooks, fold state) must
        # not leak across browser clients. p2 navigates LAST, so under the old module-global
        # `shared` dict p2's toggle_list closure won and p1's Choose-model click toggled p2's
        # list instead of p1's — p1's .lane-list stayed display:none.
        p1 = self.page()
        p1.goto(self.app.base + "/local")
        p1.wait_for_selector('.action-row:has-text("Choose model")', timeout=180000)
        p2 = self.page()
        p2.goto(self.app.base + "/remote")
        p2.wait_for_selector('.action-row:has-text("Choose model")', timeout=180000)
        # lane lists are OPEN by default since 3443bcd9 — the click now FOLDS the list
        style1 = (p1.locator(".lane-list").get_attribute("style") or "").replace(" ", "")
        self.assertNotIn("display:none", style1, "lane list is open by default (3443bcd9)")
        p1.locator('.action-row:has-text("Choose model")').first.click()
        p1.wait_for_timeout(700)
        style1 = (p1.locator(".lane-list").get_attribute("style") or "").replace(" ", "")
        self.assertIn("display:none", style1,
                      "client 1's own Choose-model click must fold ITS list (open by default)")
        style2 = (p2.locator(".lane-list").get_attribute("style") or "").replace(" ", "")
        self.assertNotIn("display:none", style2,
                         "client 2's list must stay open — untouched by client 1's click")
        p1.close()
        p2.close()

    def test_cycle_row_keyboard_focus_scoped(self):
        # Continuation plan Phase 3: ArrowRight/ArrowLeft step the FOCUSED cycle row,
        # Enter activates (+1, same as click); while the search input is focused, arrow
        # keys must not step any row.
        p = self.page()
        p.click('.nav-row[data-target="remote"]')
        p.wait_for_selector(".gui-search input", timeout=240000)
        self.open_groups(p)
        row = p.locator(".cycle-row").first
        row.wait_for(state="visible", timeout=240000)
        val = row.locator(".cycle-value")
        before = val.inner_text()
        row.focus()                                   # rows must be focusable (tabindex)
        p.keyboard.press("ArrowRight")
        p.wait_for_timeout(700)
        self.assertNotEqual(val.inner_text(), before, "ArrowRight on the focused row steps +1")
        p.keyboard.press("ArrowLeft")
        p.wait_for_timeout(700)
        self.assertEqual(val.inner_text(), before, "ArrowLeft steps back -1")
        p.keyboard.press("Enter")
        p.wait_for_timeout(700)
        v_after_enter = val.inner_text()
        self.assertNotEqual(v_after_enter, before, "Enter activates (+1 like click)")
        p.click(".gui-search input")                  # focus moves into the search input
        p.keyboard.press("ArrowRight")
        p.wait_for_timeout(700)
        self.assertEqual(val.inner_text(), v_after_enter,
                         "arrows while typing in the search input must not step the row")
        p.close()

    def _await_store_key(self, app_file, key, expected, timeout=10):
        # switch saves land AFTER the value label flips (set_text precedes ap.save in _set),
        # so a label wait cannot prove the write — poll the store file itself, bounded
        deadline = time.time() + timeout
        while time.time() < deadline:
            try:
                if json.loads(app_file.read_text()).get(key) == expected:
                    return
            except ValueError:
                pass
            time.sleep(0.05)
        self.fail(f"store key {key!r} never became {expected!r} within {timeout}s")

    def test_theme_screen_gui_appearance_section(self):
        # Phase 4 UI: the theme screen carries a GUI-only appearance section bound to the
        # appearance store — presentation cycle, translucency switch, opacity cycle (50..100,
        # clamped), blur-request switch. Persists across reload; never touches the semantic
        # session-menu store. Self-contained: pin the store to defaults first (other tests
        # in this class flip presentation and share the one app).
        app_file = Path(self.app.tmp.name) / "gui-appearance.json"
        app_file.write_text(json.dumps({"schema_version": 1, "presentation": "compatibility"}))
        try:
            self._theme_appearance_checks(app_file)
        finally:
            app_file.write_text(json.dumps({"schema_version": 1, "presentation": "compatibility"}))

    def _theme_appearance_checks(self, app_file):
        p = self.page()
        p.goto(self.app.base + "/theme_config")
        p.wait_for_selector('.appearance-row[data-key="presentation"]', timeout=180000)
        app_file = Path(self.app.tmp.name) / "gui-appearance.json"

        pres = p.locator('.appearance-row[data-key="presentation"]')
        pval = pres.locator(".cycle-value")
        # f81de9e7 (user 2026-11-22): the cycle shows display labels — "Compatibility" /
        # "Tiles menu" — while the STORE keeps the raw values (asserted below)
        self.assertEqual(pval.inner_text(), "Compatibility")
        pres.locator(".cycle-right").click()
        # cycle handler saves BEFORE the label flips — the label condition proves the write
        p.wait_for_function(
            "() => document.querySelector('.appearance-row[data-key=\"presentation\"] .cycle-value')"
            ".textContent === 'Tiles menu'", timeout=5000)
        self.assertEqual(pval.inner_text(), "Tiles menu")
        doc = json.loads(app_file.read_text())
        self.assertEqual(doc["presentation"], "modern", "cycle persists to the appearance store")

        # round-3 default (user 2026-12-01, e6f9631f): translucent starts ON in the UI
        self.assertEqual(p.locator('.appearance-row[data-key="background_translucent"] .cycle-value').inner_text(),
                         "ON", "translucent default ON (round 3, e6f9631f)")
        sw = p.locator('.appearance-row[data-key="background_translucent"] .switch')
        sw.click()
        self._await_store_key(app_file, "background_translucent", False)
        doc = json.loads(app_file.read_text())
        self.assertIs(doc["background_translucent"], False,
                      "toggling OFF from the default persists to the appearance store")

        op = p.locator('.appearance-row[data-key="background_opacity_pct"]')
        # absent key -> the UI resolves and shows the round-3 default 25 (e6f9631f: 25%
        # with or without blur)
        self.assertEqual(op.locator(".cycle-value").inner_text(), "25",
                         "opacity resolves to the round-3 default 25")
        for _ in range(12):                            # click left well past the 0 floor
            op.locator(".cycle-left").click()          # clicks queue; each saves before its label flips
        p.wait_for_function(
            "() => document.querySelector('.appearance-row[data-key=\"background_opacity_pct\"] .cycle-value')"
            ".textContent === '0'", timeout=10000)
        self.assertEqual(json.loads(app_file.read_text())["background_opacity_pct"], 0,
                         "opacity clamps at the 0 floor (user 2026-11-19: 0% = raw material)")
        op.locator(".cycle-right").click()
        p.wait_for_function(
            "() => document.querySelector('.appearance-row[data-key=\"background_opacity_pct\"] .cycle-value')"
            ".textContent === '5'", timeout=5000)
        self.assertEqual(json.loads(app_file.read_text())["background_opacity_pct"], 5)

        # semantic store untouched by all of the above
        self.assertFalse((Path(self.app.cfg) / "session-menu.local.json").exists()
                         and "presentation" in json.loads(
                             (Path(self.app.cfg) / "session-menu.local.json").read_text()),
                         "appearance must never land in the semantic store")
        # reload: values persist
        p.goto(self.app.base + "/theme_config")
        p.wait_for_selector('.appearance-row[data-key="presentation"]', timeout=180000)
        self.assertEqual(p.locator('.appearance-row[data-key="presentation"] .cycle-value').inner_text(),
                         "Tiles menu", "presentation persists across reload (f81de9e7 label)")
        p.close()

    def test_modern_presentation_renders_tiles_with_same_nav(self):
        # Phase 5: presentation=modern swaps menu rows for emoji tiles but keeps the SAME
        # targets/dispatch — a nav tile navigates exactly like the compat nav row.
        app_file = Path(self.app.tmp.name) / "gui-appearance.json"
        defaults = json.dumps({"schema_version": 1, "presentation": "compatibility"})
        try:
            app_file.write_text(json.dumps({"schema_version": 1, "presentation": "modern"}))
            p = self.page()                  # home in modern mode
            tiles = p.locator(".tile")
            tiles.first.wait_for(state="visible", timeout=180000)
            # 3443bcd9 (user 2026-12-01): tool:lowkey / tool:download are TILES that navigate
            # to their GUI pages — button-rendered (49e654f7), so WITHOUT a data-target.
            # Nav parity holds for the remaining tiles; the two tool tiles are pinned by
            # label below and by their navigation after the remote click.
            tile_infos = [(t.get_attribute("data-target"), t.inner_text()) for t in tiles.all()]
            modern_targets = sorted(a for a, _txt in tile_infos if a)
            extra_texts = sorted(txt for a, txt in tile_infos if not a)
            p.close()
            app_file.write_text(defaults)
            p2 = self.page()                 # home in compat mode
            rows = p2.locator(".nav-row")
            rows.first.wait_for(state="visible", timeout=180000)
            compat_targets = sorted(r.get_attribute("data-target") or "" for r in rows.all())
            p2.close()
            self.assertEqual(modern_targets, compat_targets,
                             "modern tiles must expose the same nav targets as compat rows")
            # + main's run_only evict tile (2026-12-22 la-evict sweep): a button, no target
            self.assertEqual(len(extra_texts), 3,
                             "exactly the two tool tiles (lowkey, download) and the evict "
                             "sweep tile lack a nav target")
            for needle in ("Lowkey", "Download local models", "Clean up orphans"):
                self.assertEqual(sum(needle in t for t in extra_texts), 1,
                                 f"exactly one target-less tile is {needle!r}")
            # and a tile click navigates
            app_file.write_text(json.dumps({"schema_version": 1, "presentation": "modern"}))
            p3 = self.page()
            p3.locator('.tile[data-target="remote"]').first.click()
            p3.wait_for_selector(".gui-search input", timeout=180000)
            self.assertIn("/remote", p3.url)
            # 3443bcd9 (user 2026-12-01): the tool tiles navigate to their GUI pages
            p3.goto(self.app.base + "/home")
            p3.locator('.tile:has-text("Lowkey")').first.click()
            p3.wait_for_url("**/lowkey", timeout=30000)
            p3.goto(self.app.base + "/home")
            p3.locator('.tile:has-text("Download")').first.click()
            p3.wait_for_url("**/download", timeout=30000)
            p3.close()
        finally:
            app_file.write_text(defaults)   # never leak presentation into other tests

    def test_dependent_row_appears_after_typed_cycle(self):
        # Phase 3 remainder: the Classifier row exists in the model ONLY while auto_mode == 1,
        # so stepping Auto-mode to "classifier" must re-render the screen (csl parity) and
        # the row must appear — and disappear again when stepping back.
        p = self.page()
        p.goto(self.app.base + "/remote")
        p.wait_for_selector(".gui-search input", timeout=240000)
        self.open_groups(p)
        def auto_row():
            # rerender rebuilds the rows — re-query by the STABLE data-action id every time,
            # never by text (text matching can latch onto a different row after a rebuild)
            return p.locator('.cycle-row[data-action="RemoteScreen.a"]').first
        def classifier_count():
            return p.locator('.cycle-row', has_text="Classifier:").count()
        auto_row().wait_for(state="visible", timeout=240000)
        self.assertEqual(classifier_count(), 0,
                         "classifier row hidden while auto-mode is not 'classifier'")
        for _ in range(3):
            auto_row().locator(".cycle-right").click()
            p.wait_for_timeout(700)
            if classifier_count() > 0:
                break
        self.assertGreater(classifier_count(), 0,
                           "classifier row must appear after auto-mode steps to classifier")
        # step back: row disappears again
        for _ in range(3):
            auto_row().locator(".cycle-left").click()
            p.wait_for_timeout(700)
            if classifier_count() == 0:
                break
        self.assertEqual(classifier_count(), 0,
                         "classifier row must disappear when auto-mode leaves classifier")
        p.close()

    def test_modern_tiles_look_like_cards_not_just_bigger_rows(self):
        # User report 2026-11-08: modern mode rendered wider rows, not tiles — the .tile had
        # no card surface. A tile must have a visible card background and a bigger emoji than
        # the row text (computed styles, not screenshots).
        app_file = Path(self.app.tmp.name) / "gui-appearance.json"
        defaults = json.dumps({"schema_version": 1, "presentation": "compatibility"})
        try:
            app_file.write_text(json.dumps({"schema_version": 1, "presentation": "modern"}))
            p = self.page()
            tile = p.locator(".tile").first
            tile.wait_for(state="visible", timeout=180000)
            tile_bg = tile.evaluate("e => getComputedStyle(e).backgroundColor")
            self.assertNotEqual(tile_bg, "rgba(0, 0, 0, 0)", "tile must have a card background")
            emoji_size = tile.locator(".tile-emoji").evaluate(
                "e => parseFloat(getComputedStyle(e).fontSize)")
            row_size = tile.evaluate("e => parseFloat(getComputedStyle(e).fontSize)")
            self.assertGreater(emoji_size, row_size, "tile emoji must be larger than the row text")
            self.assertTrue(tile.locator(".tile-emoji").inner_text().strip(),
                            "tile-emoji span must actually contain the emoji")
            p.close()
        finally:
            app_file.write_text(defaults)

    def test_modern_metro_grid_layout(self):
        # User 2026-11-08: Windows-8-Metro tiles — columns+rows grid (not a vertical list),
        # lanes 2x2 / rest 1x1, emoji larger and ABOVE the wrapping label. Compat mode: no grid.
        app_file = Path(self.app.tmp.name) / "gui-appearance.json"
        defaults = json.dumps({"schema_version": 1, "presentation": "compatibility"})
        try:
            app_file.write_text(json.dumps({"schema_version": 1, "presentation": "modern"}))
            p = self.page()
            grid = p.locator(".tile-grid")
            grid.first.wait_for(state="visible", timeout=180000)
            self.assertEqual(grid.first.evaluate("e => getComputedStyle(e).display"), "grid")
            cols = len(grid.first.evaluate(
                "e => getComputedStyle(e).gridTemplateColumns.split(' ').filter(Boolean)"))
            self.assertGreater(cols, 1, "tiles must form columns, not a single-column list")
            # user 2026-11-08: Local/Remote lanes are SQUARE 2x2; Lowkey is wide 2x1 (not biggest)
            lane = p.locator('.tile-lg[data-target="remote"]')
            self.assertGreater(lane.count(), 0, "the Remote lane must be a 2x2 tile")
            self.assertIn("span 2", lane.first.evaluate("e => getComputedStyle(e).gridColumn"))
            self.assertIn("span 2", lane.first.evaluate("e => getComputedStyle(e).gridRow"))
            lane_box = lane.first.bounding_box()
            self.assertAlmostEqual(lane_box["width"], lane_box["height"], delta=4,
                                   msg="2x2 lane tiles must be square")
            # by LABEL, not data-target: since 49e654f7 tool: rows render as buttons (no
            # data-target) and 3443bcd9 (user 2026-12-01) makes the Lowkey tile NAVIGATE —
            # the wide-2x1 metro ruling (0d74b265, 2026-11-08) is about size, not the attr
            lowkey = p.locator('.tile-wide:has-text("Lowkey")')
            self.assertGreater(lowkey.count(), 0, "Lowkey must be a wide 2x1 tile")
            self.assertIn("span 2", lowkey.first.evaluate("e => getComputedStyle(e).gridColumn"))
            self.assertNotIn("span 2", lowkey.first.evaluate("e => getComputedStyle(e).gridRow"))
            # user 2026-11-08: Backend manager and API keys are 2x1 wide too
            for tgt in ("runtime_manager", "api_keys"):
                wide = p.locator(f'.tile-wide[data-target="{tgt}"]')
                self.assertGreater(wide.count(), 0, f"{tgt} must be a wide 2x1 tile")
                self.assertIn("span 2", wide.first.evaluate("e => getComputedStyle(e).gridColumn"))
                self.assertNotIn("span 2", wide.first.evaluate("e => getComputedStyle(e).gridRow"))
            # 2x2 emoji even larger
            big_emoji = lane.locator(".tile-emoji").evaluate(
                "e => parseFloat(getComputedStyle(e).fontSize)")
            self.assertGreaterEqual(big_emoji, 88, "2x2 tile emojis must be very large (>= 5.5rem)")
            small = p.locator('.tile:not(.tile-lg):not(.tile-wide)')
            self.assertGreater(small.count(), 0, "non-lane rows stay 1x1 tiles")
            tile = p.locator(".tile").first
            tile_box = tile.bounding_box()
            emoji = tile.locator(".tile-emoji")
            label = tile.locator(".tile-label")
            emoji_box = emoji.bounding_box()
            label_box = label.bounding_box()
            self.assertLess(emoji_box["y"], label_box["y"], "emoji must sit ABOVE the action text")
            self.assertGreaterEqual(emoji_box["y"], tile_box["y"],
                                    "emoji must be INSIDE the tile — not outside")
            self.assertAlmostEqual(emoji_box["x"] + emoji_box["width"] / 2,
                                   tile_box["x"] + tile_box["width"] / 2, delta=6,
                                   msg="emoji centered horizontally")
            # vertically centered (2x2) or slightly above center on small tiles
            tile_cy = tile_box["y"] + tile_box["height"] / 2
            emoji_cy = emoji_box["y"] + emoji_box["height"] / 2
            self.assertLessEqual(abs(emoji_cy - tile_cy), tile_box["height"] * 0.15,
                                 "emoji vertically centered in the tile")
            self.assertLessEqual(emoji_box["y"] + emoji_box["height"], label_box["y"] + 2,
                                 "emoji must not overlap the label")
            self.assertGreaterEqual(emoji_box["y"], tile_box["y"],
                                     "emoji must not touch the tile's top border")
            # label bottom-aligned in the panel (user 2026-11-09)
            self.assertLessEqual(tile_box["y"] + tile_box["height"] - (label_box["y"] + label_box["height"]),
                                 20, "label must sit at the bottom of the tile")
            emoji_size = emoji.evaluate("e => parseFloat(getComputedStyle(e).fontSize)")
            label_size = label.evaluate("e => parseFloat(getComputedStyle(e).fontSize)")
            self.assertGreaterEqual(emoji_size, 52, "emojis must be large (>= 3.25rem)")
            self.assertGreater(emoji_size, label_size, "emoji must be larger than the text")
            # text-only tiles (no emoji) center their text vertically (user 2026-11-09)
            text_only = p.locator(".tile:not(:has(.tile-emoji))").first
            if text_only.count():
                tb = text_only.bounding_box()
                lb = text_only.locator(".tile-label").bounding_box()
                self.assertLessEqual(abs((lb["y"] + lb["height"] / 2) - (tb["y"] + tb["height"] / 2)),
                                     6, "text-only tile must center its text vertically")
            # small (non-2x2) tiles: emoji sits ABOVE center (the nudge-up) — a mutation to
            # top:50% must go red here
            small_tile = p.locator(".tile:not(.tile-lg)").first
            sb = small_tile.bounding_box()
            se = small_tile.locator(".tile-emoji").bounding_box()
            self.assertLess(se["y"] + se["height"] / 2, sb["y"] + sb["height"] / 2,
                            "small-tile emoji must sit above center (42% rule)")
            # a wrapped (2-line) label tile: emoji must not overlap it even there
            for t in p.locator(".tile").all():
                lb = t.locator(".tile-label").bounding_box()
                if lb and lb["height"] > 30:   # ~2 lines at 17px
                    eb = t.locator(".tile-emoji").bounding_box()
                    tb = t.bounding_box()
                    self.assertLessEqual(eb["y"] + eb["height"], lb["y"] + 2,
                                         "on a 2-line-label tile the emoji must not overlap the label")
                    self.assertGreaterEqual(eb["y"], tb["y"], "never touches the top border")
                    break
            # no two tiles overlap (grid auto-placement makes room around 2x2/2x1)
            boxes = [t.bounding_box() for t in p.locator(".tile").all()]
            for i in range(len(boxes)):
                for j in range(i + 1, len(boxes)):
                    a, b = boxes[i], boxes[j]
                    overlap = not (a["x"] + a["width"] <= b["x"] or b["x"] + b["width"] <= a["x"]
                                   or a["y"] + a["height"] <= b["y"] or b["y"] + b["height"] <= a["y"])
                    self.assertFalse(overlap, f"tiles {i} and {j} overlap")
            self.assertEqual(label.evaluate("e => getComputedStyle(e).overflowWrap"), "anywhere",
                             "label must wrap in the tile")
            p.close()
            # compatibility mode stays a plain list — no grid at all
            app_file.write_text(defaults)
            p2 = self.page()
            p2.wait_for_selector(".nav-row", timeout=180000)
            self.assertEqual(p2.locator(".tile-grid").count(), 0)
            self.assertEqual(p2.locator(".tile").count(), 0)
            p2.close()
        finally:
            app_file.write_text(defaults)

    def test_dealt_direction_tokens_applied(self):
        # Direction "achromatic-ledger" (seed 666057615): ground #f8f8f8, surface #ffffff,
        # ink #141414, one hue #1d5fbf, gap 12, radius-card 8, body 14px, no rest shadows.
        app_file = Path(self.app.tmp.name) / "gui-appearance.json"
        # round-3 default (user 2026-12-01, e6f9631f) is translucent ON: the ground then lives
        # on #tint-layer and html/body go transparent. These token pins are about the OPAQUE
        # path, so the store is written explicitly — only a default-pinning test relies on a default.
        defaults = json.dumps({"schema_version": 1, "presentation": "modern",
                               "background_translucent": False})
        try:
            app_file.write_text(defaults)
            p = self.page()
            p.wait_for_selector(".tile-grid", timeout=180000)
            self.assertEqual(p.evaluate("getComputedStyle(document.body).backgroundColor"),
                             "rgb(255, 255, 255)", "clean white #FFFFFF ground (user 2026-11-08)")
            self.assertEqual(p.evaluate("getComputedStyle(document.body).fontSize"), "14px")
            tile = p.locator(".tile").first
            self.assertEqual(tile.evaluate("e => getComputedStyle(e).backgroundColor"),
                             "rgb(255, 255, 255)", "surface token on tiles")
            self.assertEqual(tile.evaluate("e => getComputedStyle(e).borderRadius"), "16px",
                             "M3-expressive radius")
            grid = p.locator(".tile-grid").first
            self.assertEqual(grid.evaluate("e => getComputedStyle(e).gap"), "12px")
            row = p.locator(".menu-item").first
            row.hover()
            p.wait_for_timeout(300)
            self.assertEqual(row.evaluate("e => getComputedStyle(e).color"),
                             "rgb(0, 191, 255)", "csl sky blue #00BFFF on hover")
            knob_shadow = tile.evaluate(
                "e => getComputedStyle(e.querySelector('.switch') || e, '::after').boxShadow") \
                if tile.locator(".switch").count() else "none"
            self.assertIn(knob_shadow, ("none", ""), "no shadows at rest")
            p.close()
        finally:
            app_file.write_text(json.dumps({"schema_version": 1, "presentation": "compatibility"}))

    def test_title_subtitle_scale_and_spacer(self):
        # user 2026-11-08: title/subtitle a few px larger, ratio ~1.6 (golden), subtitle the
        # size of the menu action items, and one empty title-height row of space after them
        p = self.page()
        p.wait_for_selector("#title", timeout=180000)
        title_fs = p.locator("#title").evaluate("e => parseFloat(getComputedStyle(e).fontSize)")
        sub_fs = p.locator("#subtitle").evaluate("e => parseFloat(getComputedStyle(e).fontSize)")
        self.assertEqual(title_fs, 26)
        self.assertEqual(sub_fs, 17)
        self.assertAlmostEqual(title_fs / sub_fs, 1.6, delta=0.09, msg="golden ratio ~1.6")
        # the spacer row: .title-spacer, one empty row the same height as the title
        spacer_h = p.evaluate(
            "() => parseFloat(getComputedStyle(document.querySelector('.title-spacer')).height)")
        self.assertEqual(spacer_h, 26, "one empty row the same height as the title after subtitle")
        # title fits one line, emojis included
        title = p.locator("#title")
        self.assertLessEqual(title.evaluate("e => e.scrollWidth"), title.evaluate("e => e.clientWidth") + 1,
                             "main title must fit one line including its emoji")
        p.close()

    def test_tile_size_policy_per_screen(self):
        # user rulings 2026-11-09: Go launch 2x2 in every session picker; backend manager +
        # RAM protection 2x1 in the local picker; API keys 2x1 AND before filter settings in
        # the remote picker; all cloud-config options except Back-to-Home 2x1; choose-model
        # is NOT a tile (text row after the grid, 17px like tile text).
        app_file = Path(self.app.tmp.name) / "gui-appearance.json"
        defaults = json.dumps({"schema_version": 1, "presentation": "compatibility"})
        try:
            app_file.write_text(json.dumps({"schema_version": 1, "presentation": "modern"}))
            # Go launch 2x2 in the pickers is covered by the pure policy unit test
            # (tests/test_gui_tiles.py) — the browser check needs a second app on a loaded
            # box and flakes, so it stays out of the playwright suite.

            def open(path):
                p = self.page()
                p.goto(self.app.base + path)
                p.wait_for_selector(".tile-grid", timeout=180000)
                return p

            p = open("/local")
            # (Go launch 2x2 is covered by tests/test_gui_tiles.py — the shared app has no
            # last-launched model, so the row doesn't exist in this browser session)
            self.assertGreater(p.locator('.tile-wide:has-text("Backend manager")').count(), 0,
                               "backend manager must be 2x1 in the local picker")
            self.assertGreater(p.locator('.tile-wide:has-text("RAM usage")').count(), 0,
                               "RAM protection must be 2x1 in the local picker")
            self.assertEqual(p.locator('.tile', has_text="Choose model").count(), 0,
                             "choose-model must NOT be a tile")
            cm = p.locator('.menu-item', has_text="Choose model").first
            self.assertGreater(cm.count(), 0)
            self.assertEqual(cm.evaluate("e => parseFloat(getComputedStyle(e).fontSize)"), 17,
                             "text menu items match tile text size (17px)")
            # the text row comes AFTER the grid in DOM order (bit 4 = FOLLOWING)
            after = p.locator(".tile-grid").first.evaluate(
                """g => { const cm = [...document.querySelectorAll('.menu-item')]
                             .find(e => e.textContent.includes('Choose model'));
                         return cm ? (g.compareDocumentPosition(cm) & 4) === 4 : false }""")
            self.assertTrue(after, "choose-model text row must come after the tile grid")
            p.close()

            p = open("/remote")
            api = p.locator('.tile-wide:has-text("API keys")')
            filt = p.locator('.tile:has-text("Filter settings")')
            self.assertGreater(api.count(), 0, "API keys must be 2x1 in the remote picker")
            self.assertGreater(filt.count(), 0)
            after = api.first.evaluate(
                """a => { const f = [...document.querySelectorAll('.tile')]
                             .find(e => e.textContent.includes('Filter settings'));
                         return f ? (a.compareDocumentPosition(f) & 4) === 4 : false }""")
            self.assertTrue(after, "API keys tile must come BEFORE filter settings")
            p.close()

            p = open("/cloud_config")
            # csl parity (user ask dae819d0: key t cycles the timeout tier; 11ef488a: plan
            # routing check) turned the cloud OPTIONS into cycle rows — cycles render as
            # text rows after the grid, never as tiles. The grid keeps the button rows
            # (probe check = wide per policy) and Back-to-Home (1x1, excluded below).
            tiles = p.locator(".tile").all()
            self.assertGreaterEqual(len(tiles), 2)
            self.assertGreater(p.locator(".cycle-row").count(), 0,
                               "cloud options are csl-parity cycle rows, not tiles")
            for t in tiles:
                tgt = t.get_attribute("data-target") or ""
                if tgt in ("back", "home"):
                    continue
                self.assertIn("tile-wide", t.get_attribute("class"),
                              f"cloud-config option {tgt!r} must be 2x1")
            p.close()
        finally:
            app_file.write_text(defaults)

    def test_quit_tile_icon_swaps_on_hover(self):
        # user 2026-11-09: quit tile shows ⏻, swaps to ⏼ on hover
        app_file = Path(self.app.tmp.name) / "gui-appearance.json"
        defaults = json.dumps({"schema_version": 1, "presentation": "compatibility"})
        try:
            app_file.write_text(json.dumps({"schema_version": 1, "presentation": "modern"}))
            p = self.page()
            p.wait_for_selector('.tile-quit[data-target="quit"]', timeout=180000)
            quit_tile = p.locator('.tile-quit[data-target="quit"]')
            self.assertIn("⏻", quit_tile.locator(".icon-on").inner_text())
            # (absolute positioning reports computed display 'block' — assert visibility instead)
            self.assertTrue(quit_tile.locator(".icon-on").is_visible(), "⏻ visible at rest")
            self.assertFalse(quit_tile.locator(".icon-off").is_visible(), "⏼ hidden at rest")
            quit_tile.hover()
            p.wait_for_timeout(300)
            self.assertFalse(quit_tile.locator(".icon-on").is_visible(), "⏻ hidden on hover")
            self.assertTrue(quit_tile.locator(".icon-off").is_visible(), "⏼ shown on hover")
            p.close()
        finally:
            app_file.write_text(defaults)

    def test_translucency_toggle_defaults_blur_on(self):
        # user 2026-11-08: enabling translucency defaults the blur request ON (unless the
        # user already chose explicitly); both apply on next launch.
        app_file = Path(self.app.tmp.name) / "gui-appearance.json"
        defaults = json.dumps({"schema_version": 1, "presentation": "compatibility",
                               "background_translucent": False})
        try:
            # translucent written EXPLICITLY False: it DEFAULTS ON (round 3, user 2026-12-01,
            # e6f9631f), so the click below is an ENABLE — the 2026-11-08 ruling under test
            # ("enabling translucency defaults the blur request ON") needs the off start state
            app_file.write_text(defaults)   # no blur key -> default applies
            p = self.page()
            p.goto(self.app.base + "/theme_config")
            p.wait_for_selector('.appearance-row[data-key="background_translucent"] .switch',
                                timeout=180000)
            p.locator('.appearance-row[data-key="background_translucent"] .switch').click()
            self._await_store_key(app_file, "background_translucent", True)
            doc = json.loads(app_file.read_text())
            self.assertIs(doc["background_translucent"], True)
            self.assertIs(doc["background_blur_requested"], True,
                          "blur request defaults ON when translucency is enabled")
            p.close()
            # explicit prior choice is respected (start translucent OFF explicitly — it
            # defaults ON, e6f9631f — so the click is again an ENABLE)
            app_file.write_text(json.dumps({"schema_version": 1, "background_translucent": False,
                                            "background_blur_requested": False}))
            p = self.page()
            p.goto(self.app.base + "/theme_config")
            p.wait_for_selector('.appearance-row[data-key="background_translucent"] .switch',
                                timeout=180000)
            p.locator('.appearance-row[data-key="background_translucent"] .switch').click()
            self._await_store_key(app_file, "background_translucent", True)
            doc = json.loads(app_file.read_text())
            self.assertIs(doc["background_blur_requested"], False,
                          "an explicit blur choice must not be overridden")
            p.close()
        finally:
            app_file.write_text(defaults)

    def test_appearance_section_marks_launch_only_keys(self):
        # User report 2026-11-08: translucency toggled in-menu stayed opaque — window args are
        # read at startup, so the UI must say so on the launch-only keys.
        p = self.page()
        p.goto(self.app.base + "/theme_config")
        p.wait_for_selector('.appearance-row[data-key="background_translucent"]', timeout=180000)
        hint = p.locator('.appearance-row[data-key="background_translucent"] .launch-hint')
        self.assertGreater(hint.count(), 0, "translucency row must carry a next-launch hint")
        self.assertIn("launch", hint.first.inner_text().lower())
        blur_hint = p.locator('.appearance-row[data-key="background_blur_requested"] .launch-hint')
        self.assertGreater(blur_hint.count(), 0)
        # presentation is CSS-live per page — no hint
        self.assertEqual(p.locator('.appearance-row[data-key="presentation"] .launch-hint').count(), 0)
        p.close()

    def test_dark_mode_tokens_differ_from_light(self):
        # Phase 8: dark_mode=true applies dark semantic tokens (body bg/text, menu-item,
        # hover, arrows, tint tinted dark). Computed styles must DIFFER from light mode —
        # matching values would mean the toggle did nothing (same-hash screenshot trap).
        app_file = Path(self.app.tmp.name) / "gui-appearance.json"
        defaults = json.dumps({"schema_version": 1, "presentation": "compatibility"})

        def probe(doc):
            doc = dict(doc, background_translucent=False)   # ground pins are the OPAQUE path —
            # translucency defaults ON (user 2026-12-01, e6f9631f) and would move the ground
            # onto #tint-layer; these probes write the store explicitly instead
            app_file.write_text(json.dumps(doc))
            p = self.page()
            p.wait_for_selector(".nav-row", timeout=180000)
            body_bg = p.evaluate("getComputedStyle(document.body).backgroundColor")
            item_color = p.locator(".nav-row").first.evaluate(
                "e => getComputedStyle(e).color")
            p.close()
            return body_bg, item_color

        try:
            light = probe({"schema_version": 1, "presentation": "compatibility"})
            dark = probe({"schema_version": 1, "presentation": "compatibility", "dark_mode": True})
            self.assertNotEqual(light, dark, "dark mode must change computed styles")
            self.assertEqual(dark[0], "rgb(20, 20, 20)", "dark ground #141414 (dealt ink swapped)")
            self.assertEqual(dark[1], "rgb(248, 248, 248)", "dark text = dealt ground #f8f8f8")
            # translucent + dark: the tint layer tints DARK, not white
            app_file.write_text(json.dumps({"schema_version": 1, "dark_mode": True,
                                            "background_translucent": True,
                                            "background_opacity_pct": 50}))
            p = self.page()
            p.wait_for_selector("#tint-layer", timeout=180000)
            bg = p.locator("#tint-layer").evaluate("e => getComputedStyle(e).backgroundColor")
            self.assertEqual(bg, "rgba(20, 20, 20, 0.5)", "dark tint layer tints the dark ground")
            p.close()
        finally:
            app_file.write_text(defaults)

    def test_translucent_tint_layer_css_alpha(self):
        # Phase 6 (browser-mode part): translucent on -> exactly one tint layer (body::before)
        # at the stored opacity; root surfaces transparent; foreground untouched. Native
        # blur/vibrancy is NOT TESTED here — it needs real OS observation (see QUALIFICATION).
        app_file = Path(self.app.tmp.name) / "gui-appearance.json"
        defaults = json.dumps({"schema_version": 1, "presentation": "compatibility"})
        try:
            for pct, alpha in ((50, 0.5), (75, 0.75), (100, 1.0)):
                with self.subTest(pct=pct):
                    app_file.write_text(json.dumps({"schema_version": 1, "presentation": "compatibility",
                                                    "background_translucent": True,
                                                    "background_opacity_pct": pct}))
                    p = self.page()
                    p.wait_for_selector("#tint-layer", timeout=180000)
                    bg = p.locator("#tint-layer").evaluate(
                        "e => getComputedStyle(e).backgroundColor")
                    expected = f"rgba(255, 255, 255, {alpha})" if alpha < 1 else "rgb(255, 255, 255)"
                    self.assertEqual(bg, expected,
                                     f"one tint layer at opacity {pct}%, got {bg}")
                    html_bg = p.evaluate("getComputedStyle(document.documentElement).backgroundColor")
                    self.assertEqual(html_bg, "rgba(0, 0, 0, 0)", "root must be transparent")
                    p.close()
            # translucent off -> no tint layer at all. Store written EXPLICITLY: translucent
            # DEFAULTS ON (round 3, user 2026-12-01, e6f9631f) — only a default-pinning test
            # may rely on a default.
            app_file.write_text(json.dumps({"schema_version": 1, "presentation": "compatibility",
                                            "background_translucent": False}))
            p = self.page()
            p.wait_for_selector(".nav-row", timeout=180000)
            self.assertEqual(p.locator("#tint-layer").count(), 0,
                             "no tint layer when translucency is off")
            p.close()
        finally:
            app_file.write_text(defaults)


class GuiStaleTests(unittest.TestCase):
    def test_stale_inventory_after_navigation_not_applied(self):
        app = GuiApp(REMOTE_INV, fake_delay="3")
        try:
            from playwright.sync_api import sync_playwright
            with sync_playwright() as pw:
                browser = pw.chromium.launch()
                p = browser.new_page()
                p.goto(app.base + "/remote")
                p.wait_for_selector(".gui-search input", timeout=180000)
                p.wait_for_timeout(300)          # load in flight (FAKE_DELAY=3)
                p.click('.nav-row[data-target="home"]')
                p.wait_for_selector('.nav-row[data-target="remote"]', timeout=180000)
                p.click('.nav-row[data-target="remote"]')           # back while the first load is still running
                p.wait_for_selector(".gui-search input", timeout=180000)
                p.locator(".action-row", has_text="Choose model").first.click()
                p.wait_for_selector(".lane-list .group-header", timeout=240000)
                while True:                                   # expand all provider groups (re-query: paint rebuilds)
                    hdrs = p.locator(".lane-list .group-header")
                    clicked = False
                    for i in range(hdrs.count()):
                        h = hdrs.nth(i)
                        if "▸" in h.inner_text():
                            h.click()
                            clicked = True
                            p.wait_for_timeout(500)
                            break
                    if not clicked:
                        break
                p.wait_for_selector(".model-row", timeout=240000)
                p.wait_for_timeout(4000)         # let the slow first load land — must be Stale
                self.assertEqual(p.locator(".model-row").count(), 2,
                                 "the late slow load must not overwrite the list")
                browser.close()
        finally:
            app.stop()


class GuiGroupDefaultTests(unittest.TestCase):
    def test_lane_groups_start_folded_like_csl(self):
        # fresh app: model_collapsed / settings_collapsed default True in csl — the GUI must
        # start with both group headers showing ▸ and their boxes hidden
        app = GuiApp(REMOTE_INV)
        try:
            from playwright.sync_api import sync_playwright
            with sync_playwright() as pw:
                browser = pw.chromium.launch()
                p = browser.new_page()
                p.goto(app.base + "/remote")
                hdr = p.locator('.group-header[data-group="model"]')
                hdr.wait_for(state="visible", timeout=240000)
                self.assertIn("▸", hdr.inner_text(), "Model settings starts folded (csl model_collapsed=True)")
                self.assertFalse(hdr.locator("xpath=following-sibling::div[1]").is_visible())
                adv = p.locator('.group-header[data-group="settings"]')
                self.assertIn("▸", adv.inner_text(), "Advanced starts folded (csl settings_collapsed=True)")
                self.assertFalse(adv.locator("xpath=following-sibling::div[1]").is_visible())
                browser.close()
        finally:
            app.stop()


    def test_go_launch_and_nav_stay_top_level(self):
        # user 2026-11-05: "Go launch" sits directly above "Choose model" (csl order), and
        # Back-to-Home / Switch-lane must NEVER be hidden inside a folded group
        # get_settings() caches at server start since ecd7d3f9 — seed the store via pre_config
        app = GuiApp(REMOTE_INV, pre_config={"session-menu.local.json":
            '{"schema_version": 2, "last_launched": {"local_session": "qwen-3.8-operator"}}'})
        try:
            from playwright.sync_api import sync_playwright
            with sync_playwright() as pw:
                browser = pw.chromium.launch()
                p = browser.new_page()
                p.goto(app.base + "/local")
                p.wait_for_selector(".group-header", timeout=240000)
                go = p.locator(".action-row", has_text="Go launch")
                self.assertEqual(go.count(), 1, "Go launch row must render on the lane screen")
                self.assertTrue(go.first.is_visible(), "Go launch must be top-level, not inside a group")
                choose = p.locator(".action-row", has_text="Choose model").first
                self.assertLess(go.first.bounding_box()["y"], choose.bounding_box()["y"],
                                "Go launch must sit above Choose model")
                # both groups folded, yet nav rows still visible at top level
                self.assertIn("▸", p.locator('.group-header[data-group="model"]').inner_text())
                self.assertTrue(p.locator('.nav-row[data-target="home"]').is_visible(),
                                "Back to Home must stay visible with Advanced folded")
                self.assertTrue(p.locator('.nav-row[data-target="remote"]').is_visible(),
                                "Switch-lane must stay visible with Advanced folded")
                # and clicking it actually launches (LaunchRequest -> stub), like a model-row click
                go.first.click()
                p.wait_for_timeout(2000)
                rec = json.loads(app.launch_stub.read_text())
                self.assertIn("--picker-launch", rec["argv"])   # command_for(req) builds this form
                self.assertIn("qwen-3.8-operator", rec["argv"])
                browser.close()
        finally:
            app.stop()


class GuiEmptyTests(unittest.TestCase):
    def test_empty_roster_shows_explanatory_state(self):
        app = GuiApp("")
        try:
            from playwright.sync_api import sync_playwright
            with sync_playwright() as pw:
                browser = pw.chromium.launch()
                p = browser.new_page()
                p.goto(app.base + "/remote")
                p.wait_for_selector(".gui-search input", timeout=180000)
                p.locator(".action-row", has_text="Choose model").first.click()   # open the (empty) list
                p.wait_for_selector(".empty-state", timeout=180000)             # class, not id
                browser.close()
        finally:
            app.stop()


class GuiQuitTests(unittest.TestCase):
    def test_quit_action_shuts_down_the_app(self):
        # user 2026-11-08: Quit is an action, not a placeholder page — clicking it closes the
        # window and shuts down the server this window launched. Own app instance: quitting
        # kills it, so it must not share GuiPlaywrightTests' app.
        app = GuiApp(REMOTE_INV)
        try:
            from playwright.sync_api import sync_playwright
            with sync_playwright() as pw:
                browser = pw.chromium.launch()
                p = browser.new_page()
                p.goto(app.base + "/")
                p.wait_for_selector('.nav-row[data-target="quit"], .action-row:has-text("Quit")',
                                    timeout=180000)
                p.locator('.nav-row[data-target="quit"], .action-row:has-text("Quit")').first.click()
                # The flag is delivered by run_javascript on the LIVE websocket BEFORE the
                # server shuts down; once the process dies the page can reset — assert the
                # flag with a condition wait FIRST (the old fixed poll checked it only after
                # process death, so a late JS delivery read as False), then the shutdown.
                p.wait_for_function("() => window.__fa_quit === true", timeout=10000)
                deadline = time.time() + 20
                while time.time() < deadline and app.proc.poll() is None:
                    time.sleep(0.5)
                self.assertIsNotNone(app.proc.poll(),
                                     "clicking Quit must shut down the GUI server process")
                browser.close()
        finally:
            app.stop()


if __name__ == "__main__":
    unittest.main()
