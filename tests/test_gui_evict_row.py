#!/usr/bin/env python3
"""GUI Home clean-up rows (close-gaps Task 3, GAPS #2): the orphan count is measured OFF the UI
thread and shown on the row, a sweep shows "working…" and re-counts, zero orphans greys the row
and reveals the escalation row — csl's HomeScreen behaviour, driven through a FAKE la-evict.sh
(FA_GUI_EVICT_SH): no test here ever runs the real sweep or its dry run."""
import sys
import time

import pytest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent / "lib"))
import gui_deps  # noqa: E402

gui_deps.require("nicegui", "GUI venv only (install/setup-gui.sh --dev)")
pw = gui_deps.require("playwright.sync_api", "GUI venv --dev only")

sys.path.insert(0, str(Path(__file__).resolve().parent))
from test_gui_browser import Server  # noqa: E402


@pytest.fixture(scope="module")
def browser():
    with pw.sync_playwright() as p:
        b = p.chromium.launch()
        yield b
        b.close()

FAKE = r'''#!/usr/bin/env bash
d="$(cd "$(dirname "$0")" && pwd)"
echo "$*" >> "$d/calls.log"
if [[ " $* " == *" --dry-run "* ]]; then
  sleep "$(cat "$d/sleep" 2>/dev/null || echo 0)"
  n=$(cat "$d/count")
  for ((i = 0; i < n; i++)); do echo "would evict pid $i"; done
  exit 0
fi
echo 0 > "$d/count"
echo "RESULT: stopped 3 orphan servers"
'''

ROW = "Clean up orphans"


def _fake(tmp_path, count, sleep=0):
    d = tmp_path / "evict"
    d.mkdir()
    (d / "la-evict.sh").write_text(FAKE)
    (d / "count").write_text(str(count))
    (d / "sleep").write_text(str(sleep))
    return d


def _server(d):
    return Server(env={"FA_GUI_EVICT_SH": str(d / "la-evict.sh"), "LA_ORPHAN_POLL": "1"})


def _wait_text(page, needle, timeout=20.0):
    deadline = time.time() + timeout
    while time.time() < deadline:
        if needle in page.locator("body").inner_text():
            return True
        time.sleep(0.1)
    return False


def _row(page):
    return page.locator(".action-row", has_text=ROW).first


def test_count_shows_on_the_row(browser, tmp_path):
    d = _fake(tmp_path, 3)
    srv = _server(d)
    try:
        page = browser.new_page()
        page.goto(srv.url)
        assert _wait_text(page, "(3 found)"), page.locator("body").inner_text()[-600:]
        assert "--orphans --dry-run" in (d / "calls.log").read_text()
    finally:
        assert srv.stop() == []


def test_home_renders_before_the_count_returns(browser, tmp_path):
    # Review Focus 2: a 2 s dry run must not hold the page — the row is there, count-less, first
    d = _fake(tmp_path, 3, sleep=2)
    srv = _server(d)
    try:
        page = browser.new_page()
        page.goto(srv.url)
        _row(page).wait_for(timeout=20000)
        assert "found" not in _row(page).inner_text(), "the count arrived before the page rendered"
        assert _wait_text(page, "(3 found)")
    finally:
        assert srv.stop() == []


def test_click_sweeps_recounts_and_reveals_escalation(browser, tmp_path):
    d = _fake(tmp_path, 3, sleep=1)
    srv = _server(d)
    try:
        page = browser.new_page()
        page.goto(srv.url)
        assert _wait_text(page, "(3 found)")
        _row(page).click()
        assert _wait_text(page, "working…", timeout=5)
        assert _wait_text(page, "none left"), page.locator("body").inner_text()[-600:]
        calls = (d / "calls.log").read_text().splitlines()
        assert "--orphans" in calls, calls                # the sweep itself ran (fake script)
        assert _wait_text(page, "RESULT: stopped 3 orphan servers")   # csl's toast
        assert _wait_text(page, "Free more RAM")          # escalation row after a run
    finally:
        assert srv.stop() == []


def test_zero_orphans_greys_the_row_and_click_is_refused(browser, tmp_path):
    d = _fake(tmp_path, 0)
    srv = _server(d)
    try:
        page = browser.new_page()
        page.goto(srv.url)
        assert _wait_text(page, "none left")
        assert _wait_text(page, "Free more RAM")          # nothing harmless left: escalation shows
        assert _row(page).get_attribute("aria-disabled") == "true"
        _row(page).click()
        time.sleep(1.0)
        calls = (d / "calls.log").read_text().splitlines()
        assert "--orphans" not in calls, "a greyed row still ran the sweep"
    finally:
        assert srv.stop() == []


def test_invalid_override_fails_loudly(browser, tmp_path):
    srv = Server(env={"FA_GUI_EVICT_SH": str(tmp_path / "missing.sh"), "LA_ORPHAN_POLL": "1"})
    try:
        page = browser.new_page()
        page.goto(srv.url)
        assert _wait_text(page, "FA_GUI_EVICT_SH"), "a set-but-missing override must be named, not ignored"
    finally:
        assert srv.stop() == []


def test_launch_stub_mode_records_the_sweep_instead_of_running_it(browser, tmp_path):
    # M2 QC: crawl/test servers set only FA_GUI_LAUNCH_STUB — a click on the clean-up row must
    # land in the stub (as before Task 3), never run the real la-evict.sh or its dry run
    import json
    stub = tmp_path / "launch.json"
    srv = Server(env={"FA_GUI_LAUNCH_STUB": str(stub), "LA_ORPHAN_POLL": "1"})
    try:
        page = browser.new_page()
        page.goto(srv.url)
        _row(page).click()
        deadline = time.time() + 10
        while time.time() < deadline and not stub.exists():
            time.sleep(0.1)
        argv = json.loads(stub.read_text())["argv"]
        assert argv[-2].endswith("la-evict.sh") and argv[-1] == "--orphans", argv
        assert "working…" not in _row(page).inner_text()
    finally:
        assert srv.stop() == []


def test_double_click_runs_one_sweep(browser, tmp_path):
    d = _fake(tmp_path, 3, sleep=1)
    srv = _server(d)
    try:
        page = browser.new_page()
        page.goto(srv.url)
        assert _wait_text(page, "(3 found)")
        _row(page).dblclick()
        assert _wait_text(page, "none left")
        calls = (d / "calls.log").read_text().splitlines()
        assert calls.count("--orphans") == 1, calls
    finally:
        assert srv.stop() == []
