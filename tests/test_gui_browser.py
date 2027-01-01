#!/usr/bin/env python3
"""GUI browser-mode tests (NiceGUI frontend). Run under the GUI venv:

    ~/.local/share/free-agents/gui-venv/bin/python -m pytest -q tests/test_gui_browser.py

The main suite (system pytest, no NiceGUI) SKIPS this file; .rtc/pre-flight.sh runs it as the
"gui" gate, where a missing venv FAILS (FA_ALLOW_MISSING_VENVS=1 to degrade). Servers bind
127.0.0.1 only and every run uses temp state — never the user's settings or keys.

Browser mode proves the rendered UI and its wiring; it does NOT qualify the native window,
Finder launch or Gatekeeper (docs/gui/QUALIFICATION.md covers those separately).
"""
import json
import os
import signal
import socket
import subprocess
import sys
import tempfile
import time
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent))
import loadscale  # noqa: E402  tests/ dir, same pattern as test_shell_suites

sys.path.insert(0, str(Path(__file__).resolve().parent / "lib"))
import gui_deps  # noqa: E402  skip in the main gate, fail in pre-flight's GUI lane
gui_deps.require("nicegui", "GUI venv only (install/setup-gui.sh --dev)")
pw = gui_deps.require("playwright.sync_api", "GUI venv --dev only")

ROOT = Path(__file__).resolve().parents[1]
MAIN = ROOT / "bin/fa_gui/main.py"


def free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def children_of(pid: int) -> list[int]:
    r = subprocess.run(["pgrep", "-P", str(pid)], capture_output=True, text=True)
    return [int(x) for x in r.stdout.split()]


class Server:
    """Start main.py --browser in its own process group; stop it and prove nothing is left."""

    def __init__(self, *extra, env=None):
        self.port = free_port()
        self.tmp = tempfile.TemporaryDirectory()
        # PYTEST_CURRENT_TEST in a child makes NiceGUI enter ITS test mode (KeyError
        # NICEGUI_SCREEN_TEST_PORT): the server under test must see a production env.
        e = {k: v for k, v in os.environ.items() if not k.startswith("PYTEST_")}
        e.update({"HOME": self.tmp.name, "FREE_AGENTS_CONFIG_DIR": self.tmp.name,
                  # 0.63.2's conftest points CLAUDE_CONFIG_DIR at a per-test temp dir; the server's
                  # Claude config must follow ITS sandboxed HOME, where these tests read it back
                  "CLAUDE_CONFIG_DIR": str(Path(self.tmp.name) / ".claude"),
                  # Home's clean-up row would run the REAL la-evict.sh --dry-run (csl's harness
                  # opts out the same way); tests/test_gui_evict_row.py opts back in with a fake
                  "LA_ORPHAN_POLL": "0"})
        e.update(env or {})
        self.proc = subprocess.Popen([sys.executable, str(MAIN), "--browser", "--port",
                                      str(self.port), *extra], env=e, cwd=self.tmp.name,
                                     stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True,
                                     start_new_session=True)
        self.url = f"http://127.0.0.1:{self.port}/"
        deadline = time.time() + 90   # 2026-11-20: cold GUI-venv import alone took 10.6 s; under load >30 s
        while time.time() < deadline:
            try:
                with socket.create_connection(("127.0.0.1", self.port), timeout=0.5):
                    return
            except OSError:
                if self.proc.poll() is not None:
                    log = self.proc.stdout.read() if self.proc.stdout else ""
                    raise RuntimeError(f"server died: {log[-2000:]}")
                time.sleep(0.1)
        raise RuntimeError("server did not start within 30 s")

    def stop(self) -> list[int]:
        kids = children_of(self.proc.pid)
        os.killpg(self.proc.pid, signal.SIGTERM)
        try:
            self.proc.wait(timeout=10)
        except subprocess.TimeoutExpired:
            os.killpg(self.proc.pid, signal.SIGKILL)
            self.proc.wait()
        time.sleep(0.3)
        left = [k for k in kids if subprocess.run(["kill", "-0", str(k)],
                                                  capture_output=True).returncode == 0]
        self.tmp.cleanup()
        return left


@pytest.fixture(scope="module")
def browser():
    with pw.sync_playwright() as p:
        b = p.chromium.launch()
        yield b
        b.close()


def test_app_signals_ready_and_renders_home_from_core(browser, tmp_path):
    # locate.sh waits for LA_GUI_READY_FILE: it must appear once a page has CONNECTED, and the
    # page must be the shared core's Home screen (its title + its action rows), not a stub.
    ready = tmp_path / "ready"
    srv = Server(env={"LA_GUI_READY_FILE": str(ready)})
    try:
        assert not ready.exists(), "ready before any page connected"
        page = browser.new_page()
        page.goto(srv.url)
        page.wait_for_selector("text=Session Launcher", timeout=15000)
        # ready fires on websocket connect (shell-first since 2026-12-01), BEFORE the core's
        # rows render — wait for the rows themselves, not the ready file (2026-12-03 A5)
        page.wait_for_selector("text=Local sessions", timeout=15000)
        page.wait_for_selector("text=Remote free API sessions", timeout=15000)
        deadline = time.time() + 10
        while time.time() < deadline and not ready.exists():
            time.sleep(0.1)
        assert ready.exists()
    finally:
        assert srv.stop() == []


def test_browser_selftest_round_trip(browser, tmp_path):
    out = tmp_path / "selftest.json"
    srv = Server("--selftest", env={"LA_GUI_SELFTEST_FILE": str(out)})
    try:
        page = browser.new_page()
        page.goto(srv.url)
        # The page's websocket reached the backend BEFORE any click (native qualification reads
        # the same marker to tell "window loaded the UI" from "a port was open").
        deadline = time.time() + 10
        while time.time() < deadline and not out.exists():
            time.sleep(0.1)
        assert json.loads(out.read_text()).get("connected") is True
        page.click("#roundtrip")
        page.wait_for_selector("#result:has-text('core says free-agents v')", timeout=10000)
        data = json.loads(out.read_text())
        manifest = json.loads((ROOT / ".claude-plugin/plugin.json").read_text())
        assert data == {"connected": True, "clicked": True, "version": manifest["version"]}
    finally:
        left = srv.stop()
    assert left == [], f"orphan child processes after stop: {left}"
    assert srv.proc.returncode is not None


def test_settings_row_click_writes_the_store(browser, tmp_path):
    # Task 2 proof (delivery-shaped): clicking a toggle row on /rate_limiter must flip the
    # value in the temp config dir's session-menu.local.json — the same store csl writes.
    srv = Server()
    try:
        store = Path(srv.tmp.name) / "session-menu.local.json"
        page = browser.new_page()
        page.goto(f"{srv.url}rate_limiter")
        row = page.locator('[data-action="RateLimiterScreen.z"]')  # "429 max retries" cycle row
        row.wait_for(timeout=15000)
        before = json.loads(store.read_text()) if store.exists() else {}
        before_retries = before.get("rate_limiter", {}).get("max_retries")
        row.locator(".cycle-right").click()  # the row's ▶ arrow runs the cycle (+1)
        deadline = time.time() + 10
        after = {}
        while time.time() < deadline:
            if store.exists():
                after = json.loads(store.read_text())
                if after.get("rate_limiter", {}).get("max_retries") != before_retries:
                    break
            time.sleep(0.1)
        assert after.get("rate_limiter", {}).get("max_retries") != before_retries, \
            f"store unchanged after click: {before.get('rate_limiter')} -> {after.get('rate_limiter')}"
    finally:
        assert srv.stop() == []


def _downloader_stub(tmp_path):
    # load_catalog runs the REAL install/download-models.sh --inventory (live `hf` CLI) —
    # the conftest HF fence covers only the picker's own HTTP client, so the /download
    # browser tests were green Dec 3, red Dec 4 (HF availability), any commit. A stub
    # emitter makes the catalog deterministic and offline (B1 report, B2 hygiene). The
    # stub lives at <tmp>/install/download-models.sh so the confirm-dispatch assertion
    # (argv[0] ends with install/download-models.sh — command_for uses LA_DOWNLOADER
    # verbatim) holds for the stub exactly as for the real script.
    stub = tmp_path / "install" / "download-models.sh"
    stub.parent.mkdir(exist_ok=True)
    stub.write_text("#!/usr/bin/env bash\n"
                    "# inventory = #disk line + 5-column TSV rows; the REAL script merges the\n"
                    "# base catalog with the overlay store ($LA_MODEL_CATALOG_LOCAL) — the stub\n"
                    "# replicates that merge (no base catalog: the tests' rows are overlay rows)\n"
                    "if [ \"$1\" = \"--inventory\" ]; then\n"
                    "  printf '#disk\\t50.0\\t5.0\\n'\n"
                    "  if [ -n \"$LA_MODEL_CATALOG_LOCAL\" ] && [ -f \"$LA_MODEL_CATALOG_LOCAL\" ]; then\n"
                    "    while IFS='|' read -r alias name repo rev subdir size groups tier notes serve; do\n"
                    "      case \"$alias\" in '#'*) continue;; esac\n"
                    "      [ -z \"$alias\" ] && continue\n"
                    "      printf '%s\\t%s\\t%s\\t%s\\tABSENT\\n' \"$alias\" \"$name\" \"${size:-0}\" \"${groups:-default}\"\n"
                    "    done < \"$LA_MODEL_CATALOG_LOCAL\"\n"
                    "  fi\n"
                    "  printf 'stub-model\\tStub Model\\t1.5\\tdefault\\tABSENT\\n'\n"
                    "fi\n")
    stub.chmod(0o755)
    return {"LA_DOWNLOADER": str(stub)}


def test_download_queue_review_confirm_produces_cli_argv(browser, tmp_path):
    # Task 1/4 delivery-shaped: queue an entry on /download, Review, Yes in the dialog →
    # the launch stub file gets download-models.sh --select <alias>
    stub = tmp_path / "launch.json"
    srv = Server(env={"FA_GUI_LAUNCH_STUB": str(stub), **_downloader_stub(tmp_path)})
    try:
        page = browser.new_page()
        page.goto(f"{srv.url}download")
        entry = page.locator("[data-entry]").first
        entry.wait_for(timeout=20000)          # catalog prefetched by the catch-all
        alias = entry.get_attribute("data-entry")
        entry.click()                           # queue it
        page.wait_for_selector(f"[data-entry='{alias}'].queued", timeout=10000)
        page.get_by_text("Review queue and confirm", exact=False).first.click()  # the c action row
        page.wait_for_selector(".q-dialog", timeout=10000)         # the prompt dialog opened
        assert alias in page.locator(".q-dialog").inner_text()
        page.locator(".q-dialog button", has_text="Yes").click()
        deadline = time.time() + 10
        while time.time() < deadline and not stub.exists():
            time.sleep(0.1)
        assert stub.exists(), "confirm did not dispatch a launch"
        argv = json.loads(stub.read_text())["argv"]
        assert argv[0].endswith("install/download-models.sh")
        i = argv.index("--select")
        assert argv[i + 1] == alias
    finally:
        assert srv.stop() == []


def test_tool_action_row_dispatches_cli_argv(browser, tmp_path):
    # Task 3: a tool: row runs its command (csl parity) instead of navigating —
    # click "Show live limiter status" on /rate_limiter, assert the stub argv
    stub = tmp_path / "tool.json"
    srv = Server(env={"FA_GUI_LAUNCH_STUB": str(stub)})
    try:
        page = browser.new_page()
        page.goto(f"{srv.url}rate_limiter")
        page.get_by_text("Show live limiter status", exact=False).first.click()
        deadline = time.time() + 10
        while time.time() < deadline and not stub.exists():
            time.sleep(0.1)
        assert stub.exists(), "tool row did not dispatch"
        argv = json.loads(stub.read_text())["argv"]
        assert argv[0] == "python3" and argv[1].endswith("bin/rate_limiter.py"), argv
        assert argv[2:] == ["status"], argv
    finally:
        assert srv.stop() == []


def test_launchd_status_tool_row_dispatches_backend_argv(browser, tmp_path):
    # Task 3: a tool:rt-* row on /runtime_launchd dispatches manage-backend.py argv
    stub = tmp_path / "tool2.json"
    srv = Server(env={"FA_GUI_LAUNCH_STUB": str(stub)})
    try:
        page = browser.new_page()
        page.goto(f"{srv.url}runtime_launchd")
        page.get_by_text("Status", exact=False).first.click()
        deadline = time.time() + 10
        while time.time() < deadline and not stub.exists():
            time.sleep(0.1)
        assert stub.exists(), "launchd status row did not dispatch"
        argv = json.loads(stub.read_text())["argv"]
        assert argv[2:] == ["--backend", "rapid-mlx", "launchd", "status"], argv  # default backend
    finally:
        assert srv.stop() == []


def _launchd_confirm(browser, tmp_path, row: str, verb: str, answer: str):
    # csl parity (bin/session_picker.py prompt:rt-launchd-*): the install/uninstall rows confirm
    # first; Yes runs manage-backend.py launchd <verb>, No runs nothing and says so
    stub = tmp_path / f"launchd-{verb}.json"
    srv = Server(env={"FA_GUI_LAUNCH_STUB": str(stub)})
    try:
        page = browser.new_page()
        page.goto(f"{srv.url}runtime_launchd")
        page.get_by_text(row, exact=False).first.click()
        page.wait_for_selector(".q-dialog", timeout=10000)
        text = page.locator(".q-dialog").inner_text()
        assert f"{'Install' if verb == 'install' else 'Remove'} the weekly LaunchAgent update check?" in text, text
        assert "A per-user launchd job that checks for backend updates once a week." in text, text
        assert not stub.exists(), "opening the prompt must not run anything"
        page.locator(".q-dialog button", has_text=answer).click()
        if answer == "No":
            page.wait_for_selector("text=launchd unchanged — nothing was run", timeout=10000)
            time.sleep(1.0)
            assert not stub.exists(), "No must not dispatch"
            return None
        deadline = time.time() + 10
        while time.time() < deadline and not stub.exists():
            time.sleep(0.1)
        assert stub.exists(), f"launchd {verb} confirm did not dispatch"
        return json.loads(stub.read_text())["argv"]
    finally:
        assert srv.stop() == []


def test_launchd_install_confirm_dispatches_backend_argv(browser, tmp_path):
    argv = _launchd_confirm(browser, tmp_path, "Install the weekly check (LaunchAgent)", "install", "Yes")
    assert argv is not None and argv[2:] == ["--backend", "rapid-mlx", "launchd", "install"], argv


def test_launchd_uninstall_confirm_dispatches_backend_argv(browser, tmp_path):
    argv = _launchd_confirm(browser, tmp_path, "Uninstall the weekly check", "uninstall", "Yes")
    assert argv is not None and argv[2:] == ["--backend", "rapid-mlx", "launchd", "uninstall"], argv


def test_launchd_confirm_no_dispatches_nothing(browser, tmp_path):
    assert _launchd_confirm(browser, tmp_path, "Install the weekly check (LaunchAgent)", "install", "No") is None


def test_cloud_probe_confirm_dispatches_probe_argv(browser, tmp_path):
    # csl confirms the eligibility probe before it runs (one small request) and the probe
    # blocks up to 330 s — the GUI asks first, then dispatches the probe argv (B2, 2026-12-04)
    stub = tmp_path / "probe.json"
    srv = Server(env={"FA_GUI_LAUNCH_STUB": str(stub)})
    try:
        page = browser.new_page()
        page.goto(f"{srv.url}cloud_config")
        page.get_by_text("Check whether auto mode's safety checks are free here",
                         exact=False).first.click()
        page.wait_for_selector(".q-dialog", timeout=10000)
        text = page.locator(".q-dialog").inner_text()
        assert "free-eligibility probe" in text, text
        assert not stub.exists(), "opening the prompt must not run the probe"
        page.locator(".q-dialog button", has_text="Yes").click()
        deadline = time.time() + 10
        while time.time() < deadline and not stub.exists():
            time.sleep(0.1)
        assert stub.exists(), "probe confirm did not dispatch"
        argv = json.loads(stub.read_text())["argv"]
        assert argv[0] == sys.executable and argv[-1] == "--json", argv
        assert argv[1].endswith("fa-eligibility-probe.py"), argv
    finally:
        assert srv.stop() == []


def test_catalog_page_adds_and_removes_overlay_row(browser, tmp_path):
    # Task 4 delivery-shaped: the /catalog screen writes the overlay store through
    # catalog_overlay's validated path; the store file (fixture, not the real one)
    # gains then loses the row, and the download screen's catalog cache is invalidated.
    store = tmp_path / "model-catalog.local.psv"
    store.write_text("# existing\nexisting1|Existing|org/existing|main|ex1|1.0|default|||rapid\n")
    srv = Server(env={"LA_MODEL_CATALOG_LOCAL": str(store)})
    try:
        page = browser.new_page()
        page.goto(f"{srv.url}catalog")
        page.wait_for_selector('[data-remove="existing1"]', timeout=15000)  # row + remove button render
        page.wait_for_selector("text=1.0 GB  [rapid]", timeout=15000)       # full row label, not just alias
        page.locator('[data-add="alias"]').fill("gui-added")
        page.locator('[data-add="name"]').fill("GUI Added")
        page.locator('[data-add="repo"]').fill("org/new")
        page.locator('[data-add="size"]').fill("2.5")
        page.locator('[data-add="groups"]').fill("default")
        page.locator('[data-add="serve"]').fill("rapid")
        page.get_by_text("Add", exact=True).click()
        page.wait_for_selector("text=gui-added", timeout=10000)
        content = store.read_text()
        assert content == ("# existing\n"
                           "existing1|Existing|org/existing|main|ex1|1.0|default|||rapid\n"
                           "gui-added|GUI Added|org/new|main|new|2.5|default|||rapid\n"), content
        page.locator('[data-remove="gui-added"]').click()
        page.wait_for_selector("text=gui-added", state="detached", timeout=10000)
        # full-file equality after remove too: comment line + untouched row byte-identical
        assert store.read_text() == ("# existing\n"
                                     "existing1|Existing|org/existing|main|ex1|1.0|default|||rapid\n")
    finally:
        assert srv.stop() == []


def test_catalog_page_rejects_invalid_row(browser, tmp_path):
    # validation is the point of the screen: a rejected row must notify AND leave the store byte-identical
    store = tmp_path / "model-catalog.local.psv"
    store.write_text("# existing\nexisting1|Existing|org/existing|main|ex1|1.0|default|||rapid\n")
    srv = Server(env={"LA_MODEL_CATALOG_LOCAL": str(store)})
    try:
        page = browser.new_page()
        page.goto(f"{srv.url}catalog")
        page.wait_for_selector('[data-remove="existing1"]', timeout=15000)
        before = store.read_text()
        page.locator('[data-add="alias"]').fill("bad-size")
        page.locator('[data-add="name"]').fill("Bad")
        page.locator('[data-add="repo"]').fill("org/bad")
        page.locator('[data-add="size"]').fill("abc")          # not a number -> OverlayWriteError
        page.locator('[data-add="groups"]').fill("default")
        page.locator('[data-add="serve"]').fill("rapid")
        page.get_by_text("Add", exact=True).click()
        page.wait_for_selector("text=invalid row", timeout=10000)
        assert store.read_text() == before                     # no write on rejection
        page.locator('[data-add="alias"]').fill("existing1")   # duplicate alias also rejected
        page.locator('[data-add="size"]').fill("2.0")
        page.get_by_text("Add", exact=True).click()
        assert store.read_text() == before
        assert page.locator('[data-remove="existing1"]').count() == 1   # only the original row
    finally:
        assert srv.stop() == []


def test_catalog_edit_reaches_download_screen_and_invalidates_its_cache(browser, tmp_path):
    # /catalog must be reachable from the download screen's catalog list, and a write there must
    # invalidate the download screen's "catalog" cache (jobs.Loader.load returns cached kinds as-is)
    store = tmp_path / "model-catalog.local.psv"
    store.write_text("# existing\nexisting1|Existing|org/existing|main|ex1|1.0|default|||rapid\n")
    srv = Server(env={"LA_MODEL_CATALOG_LOCAL": str(store), **_downloader_stub(tmp_path)})
    try:
        page = browser.new_page()
        page.goto(f"{srv.url}download")
        # load-scaled bounds: server start + catalog prefetch flake at shared-box load (loadscale.current_scale())
        page.wait_for_selector('[data-entry="existing1"]', timeout=int(60000 * loadscale.current_scale()))   # catalog cache populated
        page.locator('[data-nav="catalog"]').click()                         # nav reaches /catalog
        page.wait_for_selector('[data-add="alias"]', timeout=60000)
        page.locator('[data-add="alias"]').fill("gui-added")
        page.locator('[data-add="name"]').fill("GUI Added")
        page.locator('[data-add="repo"]').fill("org/new")
        page.locator('[data-add="size"]').fill("2.5")
        page.locator('[data-add="groups"]').fill("default")
        page.locator('[data-add="serve"]').fill("rapid")
        page.get_by_text("Add", exact=True).click()
        page.wait_for_selector('[data-remove="gui-added"]', timeout=60000)
        page.goto(f"{srv.url}download")                                      # cache was popped -> re-read
        page.wait_for_selector('[data-entry="gui-added"]', timeout=int(60000 * loadscale.current_scale()))    # fresh row visible
    finally:
        assert srv.stop() == []


def test_local_missing_row_offers_cleanup_and_unregisters(browser, tmp_path):
    # Task 4 (#missing cleanup): a registered-but-weights-missing alias renders as a red row
    # on /local; clicking it opens the confirm dialog; Yes dispatches csl --unregister-models
    # (the same subcommand csl's cleanup panel uses) and the row disappears after refresh
    stub = tmp_path / "launch.json"
    marker = tmp_path / "unregistered"
    csl_stub = tmp_path / "csl-stub.sh"
    csl_stub.write_text("#!/usr/bin/env bash\n"
                        "if [ \"$1\" = \"--inventory\" ]; then\n"
                        "  printf 'on-disk\\tvllm-mlx\\teager\\toperator\\n'\n"
                        "  [ -f \"$GHOST_MARKER\" ] || printf '#missing\\tghost-alias\\tghost-sub\\n'\n"
                        "elif [ \"$1\" = \"--unregister-models\" ]; then\n"
                        "  touch \"$GHOST_MARKER\"\n"
                        "fi\n")
    csl_stub.chmod(0o755)
    srv = Server(env={"FA_GUI_LAUNCH_STUB": str(stub), "CSL_SELF": str(csl_stub),
                      "GHOST_MARKER": str(marker)})
    try:
        page = browser.new_page()
        page.goto(f"{srv.url}local")
        # lane list is open by default since 3443bcd9 — no reveal click
        page.wait_for_selector('[data-missing="ghost-alias"]', timeout=15000)
        page.locator('[data-missing="ghost-alias"]').click()
        page.wait_for_selector(".q-dialog", timeout=10000)
        assert "ghost-alias" in page.locator(".q-dialog").inner_text()
        page.locator(".q-dialog button", has_text="Yes").click()
        deadline = time.time() + 10
        while time.time() < deadline and not stub.exists():
            time.sleep(0.1)
        assert stub.exists(), "confirm did not dispatch"
        argv = json.loads(stub.read_text())["argv"]
        assert argv == [str(csl_stub), "--unregister-models", "ghost-alias"], argv
        page.wait_for_selector('[data-missing="ghost-alias"]', state="detached", timeout=15000)
    finally:
        assert srv.stop() == []


def test_modern_presentation_renders_tiles(browser, tmp_path):
    # 2026-11-19 regression: the rebase merged main's Action default choices=() and
    # render_plan misclassified nav rows as "select", so the tile grid rendered empty
    ap = tmp_path / "appearance.json"
    ap.write_text(json.dumps({"presentation": "modern"}))
    srv = Server(env={"LA_GUI_APPEARANCE_FILE": str(ap)})
    try:
        page = browser.new_page()
        page.goto(srv.url)                       # home
        page.wait_for_selector(".tile-grid", timeout=15000)
        n = page.locator(".tile-grid > *").count()   # delivery-shaped: tiles actually exist
        assert n > 0, "modern mode rendered an empty tile grid"
    finally:
        assert srv.stop() == []


def test_dark_mode_switch_flips_store_and_shell(browser, tmp_path):
    # feature wish 2026-11-19: light/dark mode switch in the appearance section; the
    # dark-shell class carries the flipped text colors
    ap = tmp_path / "appearance.json"
    ap.write_text(json.dumps({"dark_mode": False}))
    srv = Server(env={"LA_GUI_APPEARANCE_FILE": str(ap)})
    try:
        page = browser.new_page()
        page.goto(f"{srv.url}theme_config")
        page.wait_for_selector('[data-key="dark_mode"]', timeout=15000)
        assert page.locator(".dark-shell").count() == 0
        page.locator('[data-key="dark_mode"] .switch').click()   # the pill wrapper (label) is the click target
        deadline = time.time() + 10
        while time.time() < deadline and json.loads(ap.read_text())["dark_mode"] is not True:
            time.sleep(0.1)
        assert json.loads(ap.read_text())["dark_mode"] is True   # store write is the outcome
        # user 2026-11-20: applies WITHOUT leaving the theme submenu — the toggle reloads the
        # page itself, so .dark-shell appears on the SAME url (no navigation in the test)
        page.wait_for_selector(".dark-shell", timeout=20000)
        assert page.url.rstrip("/").endswith("theme_config"), page.url
    finally:
        assert srv.stop() == []


def test_modern_tile_emoji_filter_follows_theme_mode(browser, tmp_path):
    # 2026-11-21/22 user pick: light mode = subdued filter on the bitmap; dark mode = the
    # bitmap untouched plus a solid-white ::after overlay at 0.6 (brightness>1 blew out the
    # highlights). Assert the COMPUTED contract in both modes.
    for dark, expect in ((False, "saturate(0.3) brightness(0.22)"), (True, "none")):
        ap = tmp_path / f"appearance-{dark}.json"
        ap.write_text(json.dumps({"presentation": "modern", "dark_mode": dark}))
        srv = Server(env={"LA_GUI_APPEARANCE_FILE": str(ap)})
        try:
            page = browser.new_page()
            page.goto(srv.url)
            page.wait_for_selector(".tile-grid .tile-emoji-subdued", timeout=20000)
            info = page.evaluate("""() => {
                const el = document.querySelector('.tile-grid .tile-emoji-subdued');
                return [getComputedStyle(el).filter,
                        getComputedStyle(el, '::after').opacity];
            }""")
            assert expect == info[0], (dark, info)
            if dark:   # the overlay is the bright-silhouette mechanism
                assert abs(float(info[1]) - 0.75) < 0.01, (dark, info)
        finally:
            assert srv.stop() == []


def test_tile_emoji_style_options_all_render(browser, tmp_path):
    # 2026-11-21 theme option: subdued (default) | noto (mono line-art font) | full (color)
    for style, expect in (("subdued", "saturate(0.3) brightness(0.22)"),
                          ("noto", "NotoEmojiMono"),
                          ("full", "none")):
        ap = tmp_path / f"appearance-{style}.json"
        ap.write_text(json.dumps({"presentation": "modern", "tile_emoji_style": style}))
        srv = Server(env={"LA_GUI_APPEARANCE_FILE": str(ap)})
        try:
            page = browser.new_page()
            page.goto(srv.url)
            page.wait_for_selector(".tile-grid .tile-emoji", timeout=20000)
            info = page.evaluate("""() => {
                const el = document.querySelector('.tile-grid .tile-emoji');
                const cs = getComputedStyle(el);
                return [cs.filter, cs.fontFamily];
            }""")
            if expect == "none":
                assert info[0] == "none", (style, info)
                # the font-face must be inside <style>, never stray visible text (2026-11-21
                # regression: the rule was prepended as raw head text and showed as a line)
                assert "@font-face" not in page.inner_text("body"), (style, "stray CSS text")
            elif expect == "NotoEmojiMono":
                assert expect in info[1], (style, info)
                loaded = page.evaluate(
                    "document.fonts.ready.then(() => document.fonts.check("
                    "'350 72px \"NotoEmojiMono\"', '\u0001F680'))")
                assert loaded, (style, "noto font did not actually load")
            else:
                assert expect in info[0], (style, info)
        finally:
            assert srv.stop() == []


def test_tile_emoji_cycle_keeps_theme_rows(browser, tmp_path):
    # 2026-11-21 user report: cycling a tile-emoji option wiped the appearance section
    # (the live apply re-rendered rows only) until re-entering the menu.
    ap = tmp_path / "appearance.json"
    ap.write_text(json.dumps({"presentation": "modern", "tile_emoji_style": "subdued"}))
    srv = Server(env={"LA_GUI_APPEARANCE_FILE": str(ap)})
    try:
        page = browser.new_page()
        page.goto(f"{srv.url}theme_config")
        page.wait_for_selector('[data-key="tile_emoji_style"]', timeout=20000)
        page.locator('[data-key="tile_emoji_style"] .cycle-right').click()
        # live preview: the theme menu's REAL tile (Back-to-home) is the preview — its emoji
        # re-styles in place (the JS class swap lands a beat after the store write)
        deadline = time.time() + 10
        ff = ""
        while time.time() < deadline:
            ff = page.evaluate(
                "getComputedStyle(document.querySelector('.tile-grid .tile-emoji')).fontFamily")
            if "NotoEmojiMono" in ff:
                break
            time.sleep(0.2)
        assert "NotoEmojiMono" in ff, ff
        assert json.loads(ap.read_text())["tile_emoji_style"] == "noto"
        # the section must not vanish: the cycle rows stay, and no navigation happened
        assert page.locator('[data-key="tile_emoji_style"]').count() == 1
        assert page.locator('[data-key="presentation"]').count() == 1
        assert "theme_config" in page.url
    finally:
        assert srv.stop() == []


def test_theme_menu_labels_and_toggle_clicks(browser, tmp_path):
    # 2026-11-22: presentation reads "Tiles menu"; switches toggle on VALUE click (csl parity);
    # the appearance headline is a headline, not a hover row
    ap = tmp_path / "appearance.json"
    ap.write_text(json.dumps({"presentation": "modern", "dark_mode": False}))
    srv = Server(env={"LA_GUI_APPEARANCE_FILE": str(ap)})
    try:
        page = browser.new_page()
        page.goto(f"{srv.url}theme_config")
        page.wait_for_selector('[data-key="dark_mode"]', timeout=20000)
        rowname = page.evaluate(
            "document.querySelector('[data-key=\"dark_mode\"] .cycle-name').className")
        assert "menu-item" not in rowname, rowname       # hover is action-row only
        pres = page.evaluate(
            "document.querySelector('[data-key=\"presentation\"] .cycle-value').innerText")
        assert "Tiles menu" in pres, pres
        page.locator('[data-key="dark_mode"] .cycle-value').click()   # value click == toggle
        deadline = time.time() + 10
        while time.time() < deadline and json.loads(ap.read_text())["dark_mode"] is not True:
            time.sleep(0.1)
        assert json.loads(ap.read_text())["dark_mode"] is True
        page.wait_for_selector(".dark-shell", timeout=5000)         # applied live
        page.locator('[data-key="dark_mode"] .cycle-name').click()  # name click == toggle too
        deadline = time.time() + 10
        while time.time() < deadline and json.loads(ap.read_text())["dark_mode"] is not False:
            time.sleep(0.1)
        assert json.loads(ap.read_text())["dark_mode"] is False
        page.wait_for_selector(".dark-shell", state="detached", timeout=5000)
        # follow-system is launch-only: the click stores the flag but never live-re-tints
        # the window (user 2026-11-22: it flipped the bg when dark mode was off)
        page.locator('[data-key="follow_system_appearance"] .cycle-value').click()
        deadline = time.time() + 10
        while time.time() < deadline and json.loads(ap.read_text())["follow_system_appearance"] is not True:
            time.sleep(0.1)
        assert json.loads(ap.read_text())["follow_system_appearance"] is True
        assert page.locator(".dark-shell").count() == 0
        assert page.locator(".launch-hint").count() >= 1
    finally:
        assert srv.stop() == []


def test_tile_emoji_row_only_in_tiles_menu(browser, tmp_path):
    # 2026-11-22: the Tile emoji treatment is irrelevant in compatibility mode — hidden
    ap = tmp_path / "appearance.json"
    ap.write_text(json.dumps({"presentation": "compatibility"}))
    srv = Server(env={"LA_GUI_APPEARANCE_FILE": str(ap)})
    try:
        page = browser.new_page()
        page.goto(f"{srv.url}theme_config")
        page.wait_for_selector('[data-key="presentation"]', timeout=20000)
        assert page.locator('[data-key="tile_emoji_style"]').count() == 0
        assert page.locator(".tile-grid").count() == 0    # no tiles to treat
        page.locator('[data-key="presentation"] .cycle-value').click()   # step to Tiles menu
        deadline = time.time() + 10
        while time.time() < deadline and json.loads(ap.read_text())["presentation"] == "compatibility":
            time.sleep(0.1)
        assert json.loads(ap.read_text())["presentation"] == "modern"
        # live: the row appears without re-entering the menu
        page.wait_for_selector('[data-key="tile_emoji_style"]', timeout=20000)
    finally:
        assert srv.stop() == []


def test_tile_emoji_cycle_value_click_steps_like_the_arrow(browser, tmp_path):
    # 2026-11-21 csl parity: clicking the VALUE (or the name) of a cycle row steps like ▶
    ap = tmp_path / "appearance.json"
    ap.write_text(json.dumps({"presentation": "modern", "tile_emoji_style": "subdued"}))
    srv = Server(env={"LA_GUI_APPEARANCE_FILE": str(ap)})
    try:
        page = browser.new_page()
        page.goto(f"{srv.url}theme_config")
        page.wait_for_selector('[data-key="tile_emoji_style"]', timeout=20000)
        page.locator('[data-key="tile_emoji_style"] .cycle-value').click()
        deadline = time.time() + 10
        while time.time() < deadline and json.loads(ap.read_text())["tile_emoji_style"] == "subdued":
            time.sleep(0.1)
        assert json.loads(ap.read_text())["tile_emoji_style"] == "noto"
        page.locator('[data-key="tile_emoji_style"] .cycle-name').click()   # name acts like ▶ too
        deadline = time.time() + 10
        while time.time() < deadline and json.loads(ap.read_text())["tile_emoji_style"] == "noto":
            time.sleep(0.1)
        assert json.loads(ap.read_text())["tile_emoji_style"] == "full"
    finally:
        assert srv.stop() == []


def test_theme_accent_rows_show_live_swatches(browser, tmp_path):
    # 2026-11-22 parity: the theme accent cycles show a swatch chip (csl's THEME_PRESETS
    # display) that follows the cycled value — objective mirror, no new dependencies
    srv = Server()
    try:
        page = browser.new_page()
        page.goto(f"{srv.url}theme_config")
        row = page.locator('[data-action="ThemeConfigScreen.l"]')
        row.wait_for(timeout=20000)
        swatch = row.locator(".cycle-swatch")
        swatch.wait_for(timeout=5000)
        before = swatch.evaluate("el => getComputedStyle(el).backgroundColor")
        assert before.startswith("rgb"), before
        value_before = row.locator(".cycle-value").inner_text()
        assert "#" in value_before, value_before
        row.locator(".cycle-right").click()
        deadline = time.time() + 10
        after = before
        while time.time() < deadline:
            after = swatch.evaluate("el => getComputedStyle(el).backgroundColor")
            if after != before:
                break
            time.sleep(0.2)
        assert after != before, (before, after)
        # the value names the preset AND its hex — and BOTH follow the cycle
        value_after = row.locator(".cycle-value").inner_text()
        assert "#" in value_after and value_after != value_before, (value_before, value_after)
    finally:
        assert srv.stop() == []


def test_theme_accent_reaches_yellow_and_lime_presets(browser, tmp_path):
    # PARITY-csl residual "theme color presets (yellow/lime)": csl's THEME_PRESETS carries
    # Yellow #FFD700 and Lime #ADFF2F; the GUI cycle must reach both and paint their colour
    srv = Server()
    try:
        page = browser.new_page()
        page.goto(f"{srv.url}theme_config")
        row = page.locator('[data-action="ThemeConfigScreen.l"]')
        row.wait_for(timeout=20000)
        swatch = row.locator(".cycle-swatch")
        seen = {}
        value = row.locator(".cycle-value").inner_text()
        last_swatch = swatch.evaluate("el => getComputedStyle(el).backgroundColor")
        cycled = False
        for _ in range(14):                       # 12 presets + custom: one full lap
            for name in ("Yellow", "Lime"):
                if name in value and name not in seen:
                    if cycled:
                        # the swatch repaint lands a beat after the label: wait until the
                        # colour differs from the previously read one (preset hexes are
                        # unique), not a fixed sleep
                        swatch.wait_for_function(
                            "(el, old) => getComputedStyle(el).backgroundColor !== old",
                            arg=last_swatch, timeout=10000)
                    seen[name] = swatch.evaluate("el => getComputedStyle(el).backgroundColor")
                    last_swatch = seen[name]
            if len(seen) == 2:
                break
            cycled = True
            row.locator(".cycle-right").click()
            # the click's websocket round-trip: the label must move OFF this preset before
            # the next lap reads it
            row.locator(".cycle-value").wait_for_function(
                "(el, old) => el.innerText !== old", arg=value, timeout=10000)
            value = row.locator(".cycle-value").inner_text()
        assert seen.get("Yellow") == "rgb(255, 215, 0)", seen
        assert seen.get("Lime") == "rgb(173, 255, 47)", seen
    finally:
        assert srv.stop() == []


def test_lowkey_chooser_selection_rides_the_launch(browser, tmp_path):
    # 2026-11-23 parity (QC R1): csl's lowkey chooser SELECTS a model (no launch on click);
    # the selection survives the session-name dialog round-trip and rides the convo launch
    # (--session + --provider); the one-shot dispatches --prompt without --session
    stub = tmp_path / "launch.json"
    csl_stub = tmp_path / "csl-stub.sh"
    csl_stub.write_text("#!/usr/bin/env bash\n"
                        "if [ \"$1\" = \"--inventory\" ]; then\n"
                        "  printf 'my-model\\tvllm-mlx\\teager\\toperator\\n'\n"
                        "fi\n")
    csl_stub.chmod(0o755)
    rs_stub = tmp_path / "remote-session.sh"
    rs_stub.write_text("#!/usr/bin/env bash\n"
                       "if [ \"$1\" = \"--inventory\" ]; then\n"
                       "  printf 'agent-ok\\topenrouter\\tAgent OK\\tstandard\\t0\\t1\\n'\n"
                       "fi\n")
    rs_stub.chmod(0o755)
    srv = Server(env={"FA_GUI_LAUNCH_STUB": str(stub), "CSL_SELF": str(csl_stub),
                      "CSL_REMOTE_LAUNCHER": str(rs_stub)})
    try:
        page = browser.new_page()
        page.goto(f"{srv.url}lowkey")
        page.get_by_text("Choose model", exact=False).first.click()
        page.locator('[data-model="openrouter:agent-ok"]').click()      # SELECT (no launch)
        assert not stub.exists(), "choosing a model must not launch it"
        page.get_by_text("Set session name", exact=False).first.click()
        page.locator(".q-dialog input").fill("my-run")
        page.locator(".q-dialog button", has_text="Yes").click()
        page.wait_for_selector("text=Set session name: my-run", timeout=15000)
        # the selection survived the dialog round-trip
        page.get_by_text("Choose model", exact=False).first.click()
        assert "selected" in page.locator(
            '[data-model="openrouter:agent-ok"]').get_attribute("class")
        page.get_by_text("Start convo", exact=False).first.click()
        deadline = time.time() + 10
        while time.time() < deadline and not stub.exists():
            time.sleep(0.1)
        assert stub.exists(), "convo did not dispatch"
        argv = json.loads(stub.read_text())["argv"]
        assert argv[argv.index("--session") + 1] == "my-run", argv
        assert argv[argv.index("--provider") + 1] == "openrouter", argv
        # one-shot: the typed prompt rides, the session name does not (csl's contract)
        stub.unlink()
        page.get_by_text("Start one-shot", exact=False).first.click()
        page.wait_for_selector(".q-dialog", timeout=10000)
        page.locator(".q-dialog input").fill("summarize this repo")
        page.locator(".q-dialog button", has_text="Yes").click()
        deadline = time.time() + 10
        while time.time() < deadline and not stub.exists():
            time.sleep(0.1)
        argv = json.loads(stub.read_text())["argv"]
        assert argv[argv.index("--prompt") + 1] == "summarize this repo", argv
        assert "--session" not in argv, argv
    finally:
        assert srv.stop() == []


def test_rl_reset_row_confirm_dispatches_state_reset(browser, tmp_path):
    # 2026-11-23 parity: csl's 'Reset shared limiter state file' row opens a confirm whose Yes
    # deletes the state file (python3 -c ... unlink); the GUI mirrors the confirm + command
    stub = tmp_path / "launch.json"
    srv = Server(env={"FA_GUI_LAUNCH_STUB": str(stub)})
    try:
        page = browser.new_page()
        page.goto(f"{srv.url}rate_limiter")
        page.get_by_text("Reset shared limiter state file", exact=False).first.click()
        page.wait_for_selector(".q-dialog", timeout=10000)
        assert "Delete the shared rate-limiter state file" in page.locator(".q-dialog").inner_text()
        assert not stub.exists(), "opening the prompt must not run anything"
        page.locator(".q-dialog button", has_text="Yes").click()
        deadline = time.time() + 10
        while time.time() < deadline and not stub.exists():
            time.sleep(0.1)
        argv = json.loads(stub.read_text())["argv"]
        assert argv[:2] == ["python3", "-c"], argv
        assert "unlink(missing_ok=True)" in argv[2], argv
    finally:
        assert srv.stop() == []


def test_hidden_model_report_row_dispatches(browser, tmp_path):
    # 2026-11-23 parity: the remote-filters screen's hidden-model report row dispatches the
    # report CLI (the generic tool: dispatch path)
    stub = tmp_path / "launch.json"
    srv = Server(env={"FA_GUI_LAUNCH_STUB": str(stub)})
    try:
        page = browser.new_page()
        page.goto(f"{srv.url}remote_filters")
        page.get_by_text("Hidden-model report", exact=False).first.click()
        deadline = time.time() + 10
        while time.time() < deadline and not stub.exists():
            time.sleep(0.1)
        assert stub.exists(), "report row did not dispatch"
        argv = json.loads(stub.read_text())["argv"]
        assert "--report" in argv, argv
    finally:
        assert srv.stop() == []


def test_runtime_versions_rows_dispatch_ops(browser, tmp_path):
    # 2026-11-23 parity: the runtime_versions:<op> sub-screens render the version LIST
    # (csl's OptionList) and clicking a row dispatches that op for that version; remove
    # goes through the prompt:rt-remove confirmation first
    stub = tmp_path / "launch.json"
    mb = tmp_path / "manage-backend.sh"
    mb.write_text("#!/usr/bin/env bash\n"
                  "if [ \"$3\" = \"installed\" ]; then\n"
                  "  printf '1.2.3 installed\\n'\n"
                  "elif [ \"$3\" = \"releases\" ]; then\n"
                  "  printf '1.3.0\\n1.2.3\\n'\n"
                  "fi\n")
    mb.chmod(0o755)
    srv = Server(env={"FA_GUI_LAUNCH_STUB": str(stub), "LA_MANAGE_BACKEND": str(mb)})
    try:
        page = browser.new_page()
        page.goto(f"{srv.url}runtime_versions:install")
        page.wait_for_selector('[data-version="1.2.3"]', timeout=20000)
        assert page.locator('[data-version="1.3.0"]').count() == 1
        page.locator('[data-version="1.3.0"]').click()          # install 1.3.0
        deadline = time.time() + 10
        while time.time() < deadline and not stub.exists():
            time.sleep(0.1)
        assert stub.exists(), "install op did not dispatch"
        argv = json.loads(stub.read_text())["argv"]
        assert "install" in argv and "1.3.0" in argv, argv
        # remove: the row opens the confirm dialog first, then dispatches
        stub.unlink()
        page.goto(f"{srv.url}runtime_versions:remove")
        page.wait_for_selector('[data-version="1.2.3"]', timeout=20000)
        page.locator('[data-version="1.2.3"]').click()
        page.wait_for_selector(".q-dialog", timeout=10000)
        page.locator(".q-dialog button", has_text="Yes").click()
        deadline = time.time() + 10
        while time.time() < deadline and not stub.exists():
            time.sleep(0.1)
        argv = json.loads(stub.read_text())["argv"]
        assert "remove" in argv and "1.2.3" in argv, argv
    finally:
        assert srv.stop() == []


def test_api_keys_screen_writes_a_key(browser, tmp_path):
    # 2026-11-23 parity: the api_keys screen lists providers with live status and SAVES a
    # key through the same Store csl uses (LA_API_KEYS_DIR, never the real keys dir)
    keys_dir = tmp_path / "keys"
    keys_dir.mkdir(mode=0o700)      # the Store refuses a group/world-accessible dir
    keys_dir.chmod(0o700)
    srv = Server(env={"LA_API_KEYS_DIR": str(keys_dir)})
    try:
        page = browser.new_page()
        page.goto(f"{srv.url}api_keys")
        page.wait_for_selector("[data-provider]", timeout=20000)
        slugs = page.evaluate("[...document.querySelectorAll('[data-provider]')].map(e => e.dataset.provider)")
        assert slugs, "no provider rows rendered"
        slug = slugs[0]
        provider_row = page.locator(f'[data-provider="{slug}"]')
        status = provider_row.locator(".provider-status")
        assert status.inner_text() == "·"          # status is live from the keys dir (· missing / ✓ saved)
        provider_row.click()                       # harmonica: expand, then the contextual Add key
        # the button names the provider now (csl parity, B2): "Add <Name> key"
        page.locator(".apikeys-list").get_by_role("button").filter(has_text="Add ").first.click()
        page.wait_for_selector(".q-dialog", timeout=10000)
        page.locator(".q-dialog input").fill("test-key-12345")
        page.locator(".q-dialog button", has_text="Save").click()
        deadline = time.time() + 10
        written = []
        while time.time() < deadline and not written:
            written = [p.name for p in keys_dir.iterdir() if p.is_file()]
            if not written:
                time.sleep(0.1)
        assert written, f"no key file written to {keys_dir}"
        # the status flips to Saved without reloading
        page.wait_for_function(
            f"""()=>document.querySelector('[data-provider="{slug}"] .provider-status').innerText==='✓'""",
            timeout=5000)
    finally:
        assert srv.stop() == []


def test_cloud_route_switch_writes_settings_env(browser, tmp_path):
    # 2026-11-22 parity: the cloud-config route row cycles AND persists — the write lands in
    # the launch dir's .claude/settings.json env (FA_ROUTE_AGENT), never the real one
    srv = Server()
    try:
        env_file = Path(srv.tmp.name) / ".claude" / "settings.json"
        page = browser.new_page()
        page.goto(f"{srv.url}cloud_config")
        row = page.locator(".cycle-row", has_text="Agent dispatch")
        row.wait_for(timeout=20000)
        row.locator(".cycle-value").click()           # +1: free-first -> free-only
        deadline = time.time() + 10
        mode = None
        while time.time() < deadline:
            if env_file.exists():
                mode = json.loads(env_file.read_text()).get("env", {}).get("FA_ROUTE_AGENT")
                if mode:
                    break
            time.sleep(0.1)
        assert mode == "free-only", (mode, env_file.read_text() if env_file.exists() else "no file")
        # and the row label reflects the persisted value (the rerender pushes a beat later)
        page.wait_for_selector("text=Free only", timeout=5000)
    finally:
        assert srv.stop() == []


def _wait_store(store: Path, pick, before, timeout=10):
    deadline = time.time() + timeout
    while time.time() < deadline:
        if store.exists():
            val = pick(json.loads(store.read_text()))
            if val != before:
                return val
        time.sleep(0.1)
    return before


def test_rate_limiter_new_knob_rows_persist(browser, tmp_path):
    # 0.63.x parity (main's new csl rows after the rebase): a cycle knob (Fast lane, key n) and
    # the plain on/off row (Dispatch boost, key m) write the SAME store csl writes
    srv = Server()
    try:
        store = Path(srv.tmp.name) / "session-menu.local.json"
        page = browser.new_page()
        page.goto(f"{srv.url}rate_limiter")
        fast = page.locator('[data-action="RateLimiterScreen.n"]')
        fast.wait_for(timeout=15000)
        fast.locator(".cycle-right").click()
        got = _wait_store(store, lambda d: d.get("rate_limiter", {}).get("fast_lane"), None)
        assert got not in (None, "off"), f"Fast lane did not persist a new value: {got!r}"
        page.get_by_text("Dispatch boost: on", exact=False).first.click()
        flipped = _wait_store(store, lambda d: d.get("rate_limiter", {}).get("dispatch_boost"), None)
        assert flipped is False, f"Dispatch boost (default on) did not flip to off: {flipped!r}"
    finally:
        assert srv.stop() == []


def test_rate_limiter_priority_lane_row_dispatches_lane_toggle(browser, tmp_path):
    # main a826661: "Toggle priority lane for THIS session" runs rate_limiter.py lane-toggle
    stub = tmp_path / "lane.json"
    srv = Server(env={"FA_GUI_LAUNCH_STUB": str(stub)})
    try:
        page = browser.new_page()
        page.goto(f"{srv.url}rate_limiter")
        page.get_by_text("Toggle priority lane for THIS session", exact=False).first.click()
        deadline = time.time() + 10
        while time.time() < deadline and not stub.exists():
            time.sleep(0.1)
        assert stub.exists(), "the priority-lane row dispatched nothing"
        argv = json.loads(stub.read_text())["argv"]
        assert argv[0] == "python3" and argv[1].endswith("bin/rate_limiter.py"), argv
        assert argv[2:] == ["lane-toggle", "--user-approved"], argv
    finally:
        assert srv.stop() == []


def test_large_context_only_filter_applies_to_the_remote_list(browser, tmp_path):
    # main 0f96d19 (0.62.0 C9): "Large context only (>256k)" defaults ON and hides rows whose
    # KNOWN context is <= 262144; turning it OFF shows them again (csl's visible_agents)
    limits = json.loads((ROOT / "config/provider-limits.json").read_text())
    for mid, ctx in (("test/small-ctx", 131072), ("test/large-ctx", 1048576)):
        limits["models"][f"nvidia:{mid}"] = {"context": ctx, "max_output": None, "released": None,
                                             "broken": None, "source": "test fixture (pinned)",
                                             "reason": "test fixture: only context is known"}
    lim = tmp_path / "provider-limits.json"
    lim.write_text(json.dumps(limits))
    stub = tmp_path / "remote-session.sh"
    stub.write_text("#!/usr/bin/env bash\n"
                    "if [ \"$1\" = \"--inventory\" ]; then\n"
                    "  printf 'agent-small\\tnvidia\\tAgent Small\\tstandard\\t0\\t1\\t0\\ttest/small-ctx\\n'\n"
                    "  printf 'agent-large\\tnvidia\\tAgent Large\\tstandard\\t0\\t1\\t0\\ttest/large-ctx\\n'\n"
                    "fi\n")
    stub.chmod(0o755)
    srv = Server(env={"CSL_REMOTE_LAUNCHER": str(stub), "FA_PROVIDER_LIMITS": str(lim)})

    def listed():
        page.goto(f"{srv.url}remote")
        page.wait_for_selector("text=Agent Large", timeout=20000)   # groups start expanded (2026-12-01)
        return sorted(x.get_attribute("data-model") for x in page.locator("[data-model]").all())
    try:
        page = browser.new_page()
        assert listed() == ["test/large-ctx"], "default ON must hide the 128k row"
        page.goto(f"{srv.url}remote_filters")
        page.locator(".cycle-row", has_text="Large context only").locator(".cycle-value").click()
        store = Path(srv.tmp.name) / "session-menu.local.json"
        off = _wait_store(store, lambda d: d.get("remote_filters", {}).get("large_context_only"), True)
        assert off is False, f"the toggle did not persist OFF: {off!r}"
        assert listed() == ["test/large-ctx", "test/small-ctx"], "OFF must show the 128k row again"
    finally:
        assert srv.stop() == []


def test_remote_row_infobox_is_csls_info_text_with_limits(browser, tmp_path, monkeypatch):
    # main 0f96d19 (0.62.0 C8): csl's remote infobox carries the provider-limits facts; the
    # GUI's hover box must be the screen's OWN info_text, not a hand-rolled summary
    limits = json.loads((ROOT / "config/provider-limits.json").read_text())
    limits["models"]["nvidia:test/large-ctx"] = {
        "context": 1048576, "max_output": 32768, "released": None, "broken": None,
        "source": "test fixture (pinned)", "reason": "test fixture: release/broken unknown"}
    lim = tmp_path / "provider-limits.json"
    lim.write_text(json.dumps(limits))
    stub = tmp_path / "remote-session.sh"
    stub.write_text("#!/usr/bin/env bash\n"
                    "if [ \"$1\" = \"--inventory\" ]; then\n"
                    "  printf 'agent-large\\tnvidia\\tAgent Large\\tstandard\\t0\\t1\\t0\\ttest/large-ctx\\n'\n"
                    "fi\n")
    stub.chmod(0o755)
    srv = Server(env={"CSL_REMOTE_LAUNCHER": str(stub), "FA_PROVIDER_LIMITS": str(lim)})
    try:
        page = browser.new_page()
        page.goto(f"{srv.url}remote")
        # provider groups start EXPANDED since 2026-12-01 — no clicks needed; wait for the
        # prefetch paint (it repaints the list once) to land before hovering
        page.wait_for_selector('[data-model="test/large-ctx"]', timeout=20000)
        page.locator('[data-model="test/large-ctx"]').first.hover()
        page.wait_for_selector("#infobox:has-text('Context: 1,048,576')", timeout=10000)
        text = page.inner_text("#infobox")
        assert "Max output: 32,768" in text and "Requests/min:" in text, text
        # EQUAL to csl's own info_text for that row (QC R4.5: a substring check let
        # "info_text + extra" pass) — built in-process from the same fixtures and store
        monkeypatch.setenv("FA_PROVIDER_LIMITS", str(lim))
        monkeypatch.setenv("CSL_REMOTE_LAUNCHER", str(stub))
        monkeypatch.syspath_prepend(str(ROOT / "bin"))
        import picker_core as pc
        import session_picker_model as m
        s = pc.build_settings(None, pc.Savers(Path(srv.tmp.name)))
        scr = pc.build_screen(m.Nav("remote", m.HOME_OWNED), s,
                              {"remote": pc.load_remote_agents()}).screen
        expected = scr.info_text("agent-large")
        assert " ".join(text.split()) == " ".join(expected.split()), (text, expected)
    finally:
        assert srv.stop() == []


def test_remote_filter_applies_to_the_remote_list(browser, tmp_path):
    # 2026-11-22 parity: the RemoteFiltersScreen cycles must APPLY — a trial agent is
    # visible on /remote, hidden after "Limited trials: HIDDEN" is chosen, back on re-show
    stub = tmp_path / "remote-session.sh"
    stub.write_text("#!/usr/bin/env bash\n"
                    "if [ \"$1\" = \"--inventory\" ]; then\n"
                    "  printf 'agent-ok\\topenrouter\\tAgent OK\\tstandard\\t0\\t1\\n'\n"
                    "  printf 'agent-trial\\topenrouter\\tAgent Trial\\ttrial\\t0\\t1\\n'\n"
                    "fi\n")
    stub.chmod(0o755)
    srv = Server(env={"CSL_REMOTE_LAUNCHER": str(stub)})
    try:
        page = browser.new_page()
        page.goto(f"{srv.url}remote")
        page.wait_for_selector("text=Agent OK", timeout=20000)   # groups start expanded (2026-12-01)
        models = page.locator("[data-model]")
        assert models.count() == 2 and "Agent Trial" in page.inner_text("body")
        page.goto(f"{srv.url}remote_filters")
        page.wait_for_selector(".cycle-row", timeout=20000)
        # the filter rows are BINARY switches (HIDDEN/SHOWN): the value click toggles
        trials = page.locator(".cycle-row", has_text="Limited trials")
        trials.locator(".cycle-value").click()
        page.goto(f"{srv.url}remote")
        page.wait_for_selector("text=Agent OK", timeout=20000)
        models = page.locator("[data-model]")
        ids = [m.get_attribute("data-model") for m in models.all()]
        assert ids == ["agent-ok"], ids
        # and back on re-show
        page.goto(f"{srv.url}remote_filters")
        page.locator(".cycle-row", has_text="Limited trials").locator(".cycle-value").click()
        page.goto(f"{srv.url}remote")
        page.wait_for_selector("text=Agent Trial", timeout=20000)
        models = page.locator("[data-model]")
        ids = [m.get_attribute("data-model") for m in models.all()]
        assert sorted(ids) == ["agent-ok", "agent-trial"], ids
    finally:
        assert srv.stop() == []


def test_warn_notice_page(browser, tmp_path):
    # 2026-11-22 parity: csl's warn: rows land a NOTICE (state_warnings); the GUI renders
    # the warn message page with a Back-to-Home instead of the "not built yet" catch-all
    srv = Server(env={})
    try:
        page = browser.new_page()
        page.goto(f"{srv.url}warn:1.2.3 is the only installed rapid-mlx version — not removed.")
        page.wait_for_selector("[data-warn]", timeout=20000)
        text = page.locator("[data-warn]").inner_text()
        assert "only installed rapid-mlx version" in text, text
        assert page.locator('[data-target="home"]').count() == 1
    finally:
        assert srv.stop() == []


def test_lowkey_session_name_prompt(browser, tmp_path):
    # 2026-11-22 parity: the lowkey "Set session name" row opens a TEXT dialog (csl's
    # typed prompt); a valid name lands in the row label AND the launch argv (--session)
    stub = tmp_path / "launch.json"
    srv = Server(env={"FA_GUI_LAUNCH_STUB": str(stub)})
    try:
        page = browser.new_page()
        page.goto(f"{srv.url}lowkey")
        page.get_by_text("Set session name", exact=False).first.click()
        page.wait_for_selector(".q-dialog", timeout=10000)
        page.locator(".q-dialog input").fill("bad name!")
        page.locator(".q-dialog button", has_text="Yes").click()
        page.wait_for_selector("text=session name rejected", timeout=5000)
        assert json.loads(stub.read_text() if stub.exists() else "{}") == {}
        page.locator(".q-dialog input").fill("my-run")
        page.locator(".q-dialog button", has_text="Yes").click()
        page.wait_for_selector("text=Set session name: my-run", timeout=15000)
        page.get_by_text("Start one-shot", exact=False).first.click()
        page.wait_for_selector(".q-dialog", timeout=10000)      # csl opens the typed prompt
        page.locator(".q-dialog button", has_text="Yes").click()  # empty prompt = honest warning
        page.wait_for_selector("text=one-shot needs a prompt", timeout=5000)
        assert not stub.exists()
        # the argv contract (name riding a real launch) is unit-pinned in
        # tests/test_lowkey_session_name.py; selecting a model here would need a live
        # inventory, which this fixture does not provide
    finally:
        assert srv.stop() == []
    # 2026-11-20 spec: launch-only switch; the store write is the delivery-shaped outcome
    ap = tmp_path / "appearance.json"
    ap.write_text(json.dumps({"follow_system_appearance": False}))
    srv = Server(env={"LA_GUI_APPEARANCE_FILE": str(ap)})
    try:
        page = browser.new_page()
        page.goto(f"{srv.url}theme_config")
        page.wait_for_selector('[data-key="follow_system_appearance"]', timeout=15000)
        page.locator('[data-key="follow_system_appearance"] .switch').click()   # pill wrapper (label)
        deadline = time.time() + 10
        while time.time() < deadline and json.loads(ap.read_text()).get("follow_system_appearance") is not True:
            time.sleep(0.1)
        assert json.loads(ap.read_text())["follow_system_appearance"] is True
    finally:
        assert srv.stop() == []


def test_run_action_dispatches_on_per_client_screen(monkeypatch):
    # F5 (2026-12-04): one-letter action keys must dispatch on the CLICKING client's screen
    # (st["scr"], set by render_rows on every render/rerender), not the process-global
    # last_scr owned by whichever client built a page LAST. Deterministic unit test:
    # poison the global last_scr to CloudConfigScreen, then a key-"e" action on a
    # runtime-screen client must still navigate to the repair page, not the probe.
    import fa_gui.app as fa_app
    import picker_core as pc
    import session_picker_model as m
    from nicegui import ui as nicegui_ui
    s = m.Settings()
    cloud = pc.build_screen(m.Nav("cloud_config", m.HOME_OWNED), s, {}).screen
    runtime = pc.build_screen(m.Nav("runtime", m.HOME_OWNED), s, {}).screen
    act = m.Action("e", "Repair", lambda: m.Nav("runtime_versions:repair"), section="tools")
    nav = []
    monkeypatch.setattr(nicegui_ui.navigate, "to", lambda url: nav.append(url))
    monkeypatch.setitem(fa_app.settings_state, "last_scr", cloud)  # another client built this last
    fa_app._run_action(act, {"scr": runtime})
    assert nav == ["/runtime_versions:repair"], nav
    nav.clear()
    fa_app._run_action(act, {})  # pre-F5 shape (no per-client scr): global last_scr wins
    assert nav and nav[0].startswith("/prompt:cloud-probe/"), nav   # F6: token suffix appended


def test_prompt_carries_emitting_screen_in_token():
    # F6 (2026-12-05): a prompt: dialog must read the screen that EMITTED it, carried in the
    # navigation token — not the process-global last_scr (another tab's screen) nor the
    # global pending_tool.
    import fa_gui.app as fa_app
    import picker_core as pc
    import session_picker_model as m
    s = m.Settings()
    download = pc.build_screen(m.Nav("download", m.HOME_OWNED), s, {}).screen
    runtime = pc.build_screen(m.Nav("runtime", m.HOME_OWNED), s, {}).screen
    old = fa_app.settings_state.get("last_scr")
    fa_app.settings_state["last_scr"] = download   # another client owns the global
    try:
        url = fa_app._go_prompt("rt-remove", runtime, pending="tool:rt-op:remove:1.2.3")
        path = url.lstrip("/")
        target, token = path.split("/", 1)
        assert url.startswith("/prompt:rt-remove/") and target == "prompt:rt-remove"
        # the prompt page (catch-all) pops the token: same parse as app.py
        src_scr, pending = fa_app._prompt_src.pop(token)
        assert src_scr is runtime, "prompt payload must come from the emitting (runtime) screen"
        assert pending == "tool:rt-op:remove:1.2.3"
        assert fa_app.settings_state.get("last_scr") is download   # global untouched
    finally:
        if old is None:
            fa_app.settings_state.pop("last_scr", None)
        else:
            fa_app.settings_state["last_scr"] = old
