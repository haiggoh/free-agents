"""B1 csl-parity crawler (plan 2026-12-02-nicegui-bugbash-parity-theme, Task B1). GUI venv only:

    ~/.local/share/free-agents/gui-venv/bin/python -m pytest -q -s tests/test_gui_parity_crawl.py

BFS from home over picker_core screens + adapter.TOOL_PAGES (22 targets, derived never literal)
in TWO sandboxes — empty HOME, and seeded (one local model via the CSL_SELF inventory stub, one
key file under a realpath keys dir, one runtime version via the LA_MANAGE_BACKEND stub). Every
crawl server gets ALL SEVEN correction-1 stubs + LA_PICKER_HF_WARM_LIMIT=0 (the empty sandbox
runs the same stubs with empty output), so no click can reach a real terminal, browser,
download or backend op (plan "Side effects": launch rows MUST be stubbed).

Test 1  test_every_csl_label_is_on_the_gui_page[target] — every label csl shows for the screen
        (actions() + APIKeysScreen's accordion rows) is on the rendered page, emoji + cycle
        chrome + whitespace normalised.
Test 2  test_every_row_has_an_effect[target] — every clickable row (CLICK_SEL) shows an
        observable effect: url | dialog | dom | stub. None = dead row — the detector that
        would have caught the 2026-12-02 api-keys regression. Server stdout must gain no
        Traceback, and every target must report >= 1 clicked row (green-but-inert guard).
Planted positive: test_crawler_flags_planted_dead_row (FA_GUI_TEST_PLANT_DEAD_ROW=1, own
server). The api-keys `with hdr:` drop is a MANUAL mutation run (recorded in report-B1.md).

Findings are NOT fixed here (that is B2): each finding becomes an xfail(strict=True) param
with a "B2: …" reason, listed in report-B1.md as B2's input.

Click-selector note (deviation from the plan's list, recorded in report-B1.md): the plan's
".row-action, .tile, .cycle-left, .cycle-right, .switch, a.action-link, .q-btn" misses the
classes plain action rows and lane/download/version model rows actually carry (.action-row,
.model-row) — without them correction 3's launch-row stub effects are unreachable. .nav-row is
covered via .action-row (nav rows carry both); the Quit row is excluded explicitly (its handler
shuts the server down). .group-header stays OFF the click list: the appearance headline is
handler-less BY RULING, and headers are the crawler's EXPANSION controls, not rows.
"""
import os
import re
import select
import shutil
import sys
import tempfile
import time
from collections import Counter
from pathlib import Path

import pytest

pytest.importorskip("nicegui", reason="GUI venv only")
pw = pytest.importorskip("playwright.sync_api", reason="GUI venv --dev only")

ROOT = Path(__file__).resolve().parents[1]

# tests/ is not on sys.path under the importlib import mode — add it for the harness import
sys.path.insert(0, str(Path(__file__).resolve().parent))
from test_gui_browser import Server  # noqa: E402  (reuse the harness — no new one)

import session_picker_model as m  # noqa: E402  (bin/ is on sys.path via conftest)
import picker_core as pc  # noqa: E402
from fa_gui import adapter  # noqa: E402

# ------------------------------------------------------------- correction-1 stubs ----
# Executed by the SERVER process: each script appends its argv to its own log. The
# dispatch-relevant logs are watched by _stub_state; the two inventory logs are noise
# (every page build re-runs the inventory) and are deliberately NOT watched.

_STUB_BODIES = {
    "csl-self.sh": 'printf \'%s\\n\' "$*" >> "{log}"\n'
                   'if [ "$1" = "--inventory" ] && [ -n "$CRAWL_SEED" ]; then\n'
                   '  printf \'my-model\\tvllm-mlx\\teager\\toperator\\n\'\n'
                   'fi\n',
    "remote-session.sh": 'printf \'%s\\n\' "$*" >> "{log}"\n'
                         'if [ "$1" = "--inventory" ] && [ -n "$CRAWL_SEED" ]; then\n'
                         '  printf \'agent-ok\\topenrouter\\tAgent OK\\tstandard\\t0\\t1\\n\'\n'
                         'fi\n',
    "download.sh": 'printf \'%s\\n\' "$*" >> "{log}"\n',
    "manage-backend.sh": 'printf \'%s\\n\' "$*" >> "{log}"\n'
                         'if [ -n "$CRAWL_SEED" ]; then\n'
                         '  if [ "$3" = "installed" ]; then printf \'1.2.3 installed\\n\'\n'
                         '  elif [ "$3" = "releases" ]; then printf \'1.3.0\\n1.2.3\\n\'\n'
                         '  fi\n'
                         'fi\n',
    "url-opener.sh": 'printf \'%s\\n\' "$*" >> "{log}"\n',
}
_STUB_ENV = {"csl-self.sh": "CSL_SELF", "remote-session.sh": "CSL_REMOTE_LAUNCHER",
             "download.sh": "LA_DOWNLOADER", "manage-backend.sh": "LA_MANAGE_BACKEND",
             "url-opener.sh": "LA_URL_OPENER"}


def _sandbox(tmp: Path, seeded: bool) -> dict:
    """The seven stubs + HF limit for EVERY crawl server; `seeded` adds content only."""
    env = {"CRAWL_SEED": "1" if seeded else "",
           "LA_PICKER_HF_WARM_LIMIT": "0",
           "FA_GUI_LAUNCH_STUB": str(tmp / "launch.json"),
           "FA_GUI_TERMINAL_STUB": str(tmp / "terminal.json")}
    for name, body in _STUB_BODIES.items():
        p = tmp / name
        p.write_text("#!/usr/bin/env bash\n" + body.format(log=tmp / f"{name}.log"))
        p.chmod(0o755)
        env[_STUB_ENV[name]] = str(p)
    if seeded:
        # one saved key for the FIRST provider (its real key-file name), under a REALPATH
        # keys dir — the Store refuses a symlinked one (macOS /var)
        slug, _name, _sc, _url, files = m.APIKeysScreen.PROVIDERS[0]
        keys = tmp / "keys"
        keys.mkdir(mode=0o700)
        os.chmod(keys, 0o700)
        (keys / files[0]).write_text("test-key-12345")
        env["LA_API_KEYS_DIR"] = str(keys.resolve())
    return env


# ------------------------------------------------------------------ crawl_targets ----

def crawl_targets() -> list[str]:
    """BFS from home over build_screen(...).actions() nav_targets. Screens AND the two
    adapter.TOOL_PAGES tool panels are followed; tool:/prompt:/warn:/quit/back are skipped
    (correction 2). Derived — the module asserts >= 20 + the named four, never a literal list."""
    s = m.Settings()
    s.hw_hardware = "mlx"
    seen, queue = [], ["home"]
    while queue:
        t = queue.pop(0)
        if t in seen:
            continue
        scr = pc.build_screen(m.Nav(t, m.HOME_OWNED), s, {}).screen
        seen.append(t)
        for a in scr.actions():
            nt = getattr(a, "nav_target", "") or ""
            if not nt:
                continue
            if nt in adapter.TOOL_PAGES:
                queue.append(adapter.TOOL_PAGES[nt])
                continue
            kind = nt.split(":", 1)[0] if ":" in nt else ""
            if kind in ("tool", "prompt", "warn") or nt in ("quit", "back"):
                continue
            if nt not in seen and nt not in queue:
                queue.append(nt)
    return seen


TARGETS = crawl_targets()
assert len(TARGETS) >= 20, TARGETS
assert {"home", "lowkey", "download", "api_keys"} <= set(TARGETS), TARGETS


def _prefetch_loader(kind: str):
    # mirrors app._loader_for: the kinds build_screen declares are the ones the GUI's
    # loader loads (and rerenders with) before the page is stable
    if kind.startswith("versions:"):
        return lambda: pc.load_versions(kind)
    if kind.startswith("rcat:"):
        return lambda: pc.load_remote_catalog(kind)
    return {"local": pc.load_local_models, "remote": pc.load_remote_agents,
            "catalog": pc.load_catalog}.get(kind)


def csl_labels(target: str) -> list[str]:
    """The labels csl shows for `target` at the GUI's STEADY state: the screen rebuilt with
    the loaded caches the server renders with (build_screen's declared prefetch kinds, plus
    home's _prewarm kinds — app.py prewarms local/remote/catalog at build and home has no
    prefetch of its own, so its lane-row counts come from the prewarmed cache; catalog never
    reaches a label because the GUI passes no catalog_counts), plus, for APIKeysScreen, its
    accordion rows (provider + Open-signup / Add-key / hide items)."""
    s = pc.build_settings(None, pc.Savers(Path(tempfile.mkdtemp(prefix="fa-csl-labels-"))))
    nav = m.Nav(target, m.HOME_OWNED)
    sb = pc.build_screen(nav, s, {})
    kinds = set(sb.prefetch)
    if target == "home":
        kinds |= {"local", "remote"}
    cache = {}
    for kind in sorted(kinds):
        fn = _prefetch_loader(kind)
        if fn is not None:
            try:
                cache[kind] = fn()
            except Exception:
                pass
    scr = pc.build_screen(nav, s, cache).screen if cache else sb.screen
    labels = [a.label for a in scr.actions()
              if getattr(a, "section", "") != "hidden" and a is not m.MODEL_GROUP
              and a is not m.SETTINGS_GROUP and a.label]
    if isinstance(scr, m.APIKeysScreen):
        for slug, name, _sc, url, files in scr.PROVIDERS:
            labels.append(f"{name}: {scr._get_provider_status(slug, files)}")
            labels += [f"Open {name} signup page", f"Add {name} key", scr._hide_item(slug)[1]]
    # theme screens carry RICH labels (Text with spans, e.g. the accent-cycle swatch
    # rows) — norm() needs plain strings; Text.plain is the rendered text
    return [str(getattr(lb, "plain", lb)) for lb in labels]


# ------------------------------------------------------- normalisation + selectors ----

_NORM_RE = re.compile(
    "[\U0001F000-\U0001FAFF\U0001F1E6-\U0001F1FF☀-➿⬀-⯿️"
    "·▸▾<>]")


def norm(s: str) -> str:
    """Comparison form: emoji, cycle chrome (< > ▸ ▾) and middle dots removed, whitespace
    collapsed — INCLUDING the space after a colon: the GUI renders cycle rows from separate
    DOM fragments ("Thinking:" + "ON", glued with no whitespace in innerText) while csl's
    label writes "Thinking: ON"; both sides normalise to "thinking:on"."""
    s = _NORM_RE.sub(" ", s)
    s = re.sub(r":\s+", ":", s)
    return " ".join(s.split())


CLICK_SEL = (".row-action, .action-row, .model-row, .tile, .cycle-left, .cycle-right, "
             ".switch, a.action-link, .q-btn")

_KEY_JS = ("(el) => { const d = el.dataset; const id = d.action || d.target || d.model ||"
           " d.entry || d.provider || d.version || d.group || d.key || d.hideProvider ||"
           " d.missing || d.remove || d.nav;"
           " return id || (el.tagName + '|' + el.className + '|'); }")


def _wait_ready(page) -> None:
    page.wait_for_selector(".action-row, .row-action, .model-row, .group-header, "
                           ".empty-state, .tile-grid, .gui-input", timeout=30000)


def _body_text(page) -> str:
    # LIVE body text, minus #infobox (Playwright's click hovers first; model-row
    # mouseenter writes the hover box — it must never read as the click's dom effect).
    # The infobox is hidden via `visibility` for the read: innerText is rendered-text, so
    # hidden elements contribute nothing. NOT a detached clone — a clone's innerText falls
    # back to textContent (no layout for detached nodes), which INCLUDES display:none
    # subtrees and made every show/hide toggle read as "no dom change" (probe 4:
    # lane-list flipped to display:none while the cloned text length stayed 3991).
    return page.evaluate(
        "() => { const ib = document.getElementById('infobox');"
        " const prev = ib ? ib.style.visibility : null;"
        " if (ib) { ib.style.visibility = 'hidden'; }"
        " const t = document.body.innerText;"
        " if (ib) { ib.style.visibility = prev || ''; }"
        " return t; }")


def _wait_stable(page, timeout: float = 4000.0, interval: float = 0.25) -> None:
    """Wait until the page text is unchanged across one interval — the prefetch/prewarm
    rerender lands a beat after load and must not pollute a label check or a click's dom
    baseline. Bounded: a page that keeps repainting proceeds after `timeout` ms."""
    prev = _body_text(page)
    deadline = time.time() + timeout / 1000
    while time.time() < deadline:
        time.sleep(interval)
        cur = _body_text(page)
        if cur == prev:
            return
        prev = cur


def _expand_all(page) -> None:
    """Expand every fold so hidden rows become clickable. Two rounds over the group
    headers — click only headers showing the folded triangle (▸): lane lists start
    EXPANDED (3443bcd9), so round 1 collapses them and round 2 re-expands; the
    model/settings/api-keys harmonicas start folded and open in round 1. Then reveal the
    lowkey chooser (hidden until 'Choose model') if the page has none of its rows visible."""
    for _round in range(2):
        for hdr in page.locator(".group-header").all():
            try:
                if "▸" not in hdr.inner_text():
                    continue
                before = hdr.inner_text()
                hdr.click(timeout=2000)
                hdr.wait_for_function("(el, old) => el.innerText !== old",
                                      arg=before, timeout=3000)
            except Exception:
                continue
    if page.locator("[data-model]").count() == 0:
        cm = page.get_by_text("Choose model", exact=False)
        if cm.count():
            try:
                cm.first.click(timeout=2000)
                page.wait_for_timeout(400)
            except Exception:
                pass


# ------------------------------------------------------------------ crawl harness ----

class Crawl:
    """One crawl server + browser page + effect bookkeeping. The sandbox env is ALSO
    applied to the test process (os.environ) so csl_labels() builds its screens from the
    same stubs/keys dir the server renders with; restored on close()."""

    def __init__(self, browser, seeded: bool, sandbox: str = "", extra: "dict | None" = None):
        self.tmp = Path(tempfile.mkdtemp(prefix="fa-crawl-"))
        self.sandbox = sandbox
        self.env = _sandbox(self.tmp, seeded)
        self.env.update(extra or {})
        self._saved = {k: os.environ.get(k) for k in self.env}
        os.environ.update(self.env)
        self.srv = Server(env=self.env)
        self.base = self.srv.url
        self.page = browser.new_page()
        self.popups: list = []
        self.page.context.on("popup", self._on_popup)
        self.tb = ""
        self.counts: "dict[str, list]" = {}

    def close(self):
        try:
            self.page.close()
        finally:
            left = self.srv.stop()
            assert left == [], f"orphan children after stop: {left}"
        for k, v in self._saved.items():
            if v is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = v
        shutil.rmtree(self.tmp, ignore_errors=True)

    def _on_popup(self, pg) -> None:
        # record + close at once: the signup links open REAL provider sites; the event is
        # the observable, the fetch is not wanted (and would be slow/flaky headless)
        self.popups.append(pg)
        try:
            pg.close()
        except Exception:
            pass

    def drain(self) -> None:
        stdout = self.srv.proc.stdout
        assert stdout is not None
        fd = stdout.fileno()
        while select.select([fd], [], [], 0)[0]:
            chunk = os.read(fd, 65536)
            if not chunk:
                break
            self.tb += chunk.decode("utf-8", "replace")

    def tb_blocks(self, since: int = 0) -> "list[str]":
        """One entry per server-side traceback (text from each marker to the next),
        in the stdout accumulated SINCE byte offset `since` (per-test window — the
        buffer is module-scoped, so an earlier test's traceback must not fail later
        tests on the same server)."""
        text = self.tb[since:]
        marker = "Traceback (most recent call last)"
        blocks, idx = [], text.find(marker)
        while idx != -1:
            nxt = text.find(marker, idx + len(marker))
            blocks.append(text[idx:nxt if nxt != -1 else len(text)])
            idx = nxt
        return blocks

    def app_tracebacks(self, since: int = 0) -> "list[str]":
        """Tracebacks whose frames reach APP code (bin/fa_gui, picker_core,
        session_picker_model). Crawler artifacts ignored: starlette's 'No response
        returned' (the next goto aborts a page request mid-handler) and NiceGUI's
        'Client has been deleted but is still being used' warn-once stack (the aborted
        build's client is gone) — both are the goto-per-click navigation racing the
        server, not app crashes."""
        app_markers = ("bin/fa_gui/", "bin/picker_core", "bin/session_picker_model")
        artifacts = ("Client has been deleted but is still being used",)
        return [b for b in self.tb_blocks(since)
                if any(mk in b for mk in app_markers)
                and not any(a in b for a in artifacts)]

    def url(self, target: str) -> str:
        return self.base if target == "home" else f"{self.base}{target}"

    def _stub_state(self) -> tuple:
        st = []
        for name in ("launch.json", "terminal.json", "download.sh.log",
                     "manage-backend.sh.log", "url-opener.sh.log"):
            p = self.tmp / name
            try:
                st.append((p.stat().st_mtime_ns, p.stat().st_size))
            except OSError:
                st.append(None)
        return tuple(st)

    def click_effect(self, locator) -> "str | None":
        """Click, then return the first observed effect: url (SPA nav or a signup popup),
        dialog (.q-dialog), dom (page innerText changed, #infobox excluded), stub (a
        launch/terminal stub file or a dispatch log changed). None = dead row."""
        page = self.page
        pre_url, pre_txt = page.url, _body_text(page)
        pre, pop = self._stub_state(), len(self.popups)
        try:
            if locator.evaluate("el => el.tagName === 'A' && /^https?:/.test(el.href || '')"):
                # a real anchor's href IS its observable — headless target=_blank popups
                # are only reliably observable via expect_page (probe 2026-12-03: the
                # event does not dispatch while a blocking sleep holds the event loop).
                # One retry: ~1 in 15 rapid popups misses the event window (measured on
                # the api_keys accordion; the link's effect is idempotent and popups are
                # closed at once by the context handler).
                opened = False
                for _try in range(2):
                    try:
                        with page.context.expect_page(timeout=6000):
                            locator.click(timeout=4000)
                        opened = True
                        break
                    except Exception:
                        continue
                if opened:
                    return "url"
            else:
                locator.click(timeout=4000)
        except Exception:
            return None      # zero-size / detached / covered — nothing was clicked
        deadline = time.time() + 5
        while time.time() < deadline:
            self.drain()
            if page.url != pre_url or len(self.popups) > pop:
                return "url"
            if page.locator(".q-dialog").count() > 0:
                return "dialog"
            if _body_text(page) != pre_txt:
                return "dom"
            if self._stub_state() != pre:
                return "stub"
            time.sleep(0.1)
        return None

    def _opposite_arrow(self, el):
        # a cycle arrow clamped at its end value shows no dom change — a cycle row is alive
        # if EITHER arrow moves it (appearance rows clamp with step=5)
        other = el.locator("xpath=..").locator(
            ".cycle-left" if "cycle-right" in (el.get_attribute("class") or "")
            else ".cycle-right")
        return self.click_effect(other.first) if other.count() else None

    def scan(self, target: str) -> "list[tuple[str, str | None]]":
        """Click every clickable row once, re-navigating + re-expanding between clicks
        (rows mutate state; the render is deterministic after the same goto+expand).
        Elements are identified by (key, occurrence-of-key) in DOM order so the same
        element matching several selectors is clicked once and re-found after rebuilds."""
        page = self.page

        def enumerate_rows():
            els, plan, occ = page.locator(CLICK_SEL), [], Counter()
            for j in range(els.count()):
                el = els.nth(j)
                key = el.evaluate(_KEY_JS)
                ident = (key, occ[key])
                occ[key] += 1
                if (el.get_attribute("data-target") or "") == "quit":
                    continue      # Quit shuts the server down — excluded by design
                try:
                    txt = " ".join(el.inner_text().split())[:60]
                except Exception:
                    txt = ""
                plan.append((ident, f"{key[:48]} | {txt}"))
            return plan

        page.goto(self.url(target))
        _wait_ready(page)
        _expand_all(page)
        _wait_stable(page)
        plan = enumerate_rows()
        out = []
        for ident, desc in plan:
            page.goto(self.url(target))
            _wait_ready(page)
            _expand_all(page)
            _wait_stable(page)
            els, occ = page.locator(CLICK_SEL), Counter()
            el = None
            for j in range(els.count()):
                cand = els.nth(j)
                key = cand.evaluate(_KEY_JS)
                ident2 = (key, occ[key])
                occ[key] += 1
                if ident2 == ident:
                    el = cand
                    break
            if el is None:
                raise AssertionError(f"/{target}: row not re-locatable after rebuild: {desc}")
            eff = self.click_effect(el)
            if eff is None and ("cycle-left" in (el.get_attribute("class") or "")
                                or "cycle-right" in (el.get_attribute("class") or "")):
                eff = self._opposite_arrow(el)
            out.append((desc, eff))
        self.counts[target] = out
        return out


@pytest.fixture(scope="module")
def browser():
    # the Playwright driver, same as test_gui_browser's — imported fixtures trip ruff
    # F811 against every parameter named `browser`, so it is redefined here (6 lines)
    with pw.sync_playwright() as p:
        b = p.chromium.launch()
        yield b
        b.close()


@pytest.fixture(scope="module", params=["empty", "seeded"])
def crawl(request, browser):
    c = Crawl(browser, seeded=request.param == "seeded", sandbox=request.param)
    yield c
    c.close()


# ------------------------------------------------- B2 findings (crawl #4, 2026-12-03) ----
# The crawl's findings — NOT fixed here (that is Task B2). Per (target, sandbox): the row
# texts (as scan's descs carry them) / normalised label substrings the crawl showed. When a
# crawl finds ONLY these, the param xfails with the B2 reason — self-healing: once B2 fixes
# the app, the gate no longer matches and the test runs for real. (Dynamic xfail instead of
# xfail(strict=True) marks because the dead sets differ per sandbox — a strict mark would
# XPASS-fail on the healthier sandbox.)
CATALOG_TB_GLYPHS = ("model-catalog.local.psv", "FileNotFoundError")

_T = "both sandboxes"
KNOWN_DEAD_B2 = {
    ("local", "empty"): (_T, {"<"}),
    ("local", "seeded"): (_T, {"<"}),
    ("remote", "empty"): (_T, {"<"}),
    ("remote", "seeded"): (_T, {"<"}),
    ("lowkey", "empty"): ("b2: toggling the chooser on an empty inventory reveals an empty "
                          "list — no observable effect", {"choose model 📡 🦾", "💬 start convo", "<"}),
    ("lowkey", "seeded"): ("b2: start convo with no selection is inert; the chooser select "
                           "effect is a css class + hover box only (csl marks the row in "
                           "text); one cycle ◀ inert",
                          {"💬 start convo", "<", "my-model", "agent ok"}),
    ("download", "empty"): ("b2: 'clear queue' with an empty queue shows no effect",
                            {"clear queue"}),
    ("download", "seeded"): ("b2: 'clear queue' with an empty queue shows no effect",
                             {"clear queue"}),
    ("cloud_config", "empty"): ("b2: the eligibility-probe row ('check whether auto mode's "
                                "safety checks are free here') is inert on click; csl "
                                "confirms first",
                                {"check whether auto mode's safety checks are free here"}),
    ("cloud_config", "seeded"): ("b2: the eligibility-probe row is inert on click; csl "
                                 "confirms first",
                                 {"check whether auto mode's safety checks are free here"}),
    ("theme_config", "empty"): ("b2: 'restore defaults' shows no observable effect on click",
                                {"restore defaults"}),
    ("theme_config", "seeded"): ("b2: 'restore defaults' shows no observable effect on click",
                                 {"restore defaults"}),
    ("rate_limiter", "empty"): ("b2: the disabled 'bucket capacity' row renders as an "
                                "interactive cycle but is inert; the 'dispatch boost: on' "
                                "action-row toggles the store but its static label never "
                                "reflects the flip",
                                {"bucket capacity:", "unavailable (smooth_bucket only)",
                                 "dispatch boost: on", "<", ">"}),
    ("rate_limiter", "seeded"): ("b2: the disabled 'bucket capacity' row renders as an "
                                 "interactive cycle but is inert; the 'dispatch boost: on' "
                                 "action-row toggles the store but its static label never "
                                 "reflects the flip",
                                 {"bucket capacity:", "unavailable (smooth_bucket only)",
                                  "dispatch boost: on", "<", ">"}),
}

_S = "both sandboxes"
KNOWN_MISSING_B2 = {
    ("local", "empty"): (_S, {"load mcps in session:enabled", "auto-sync local registry",
                              "auto-launch a free successor"}),
    ("local", "seeded"): (_S, {"load mcps in session:enabled", "auto-sync local registry",
                               "auto-launch a free successor"}),
    ("remote", "empty"): (_S, {"load mcps in session:enabled", "auto-launch a free successor"}),
    ("remote", "seeded"): (_S, {"load mcps in session:enabled", "auto-launch a free successor"}),
    ("api_keys", "empty"): (_S, {"add ", "hide ", ":saved", ":missing"}),
    ("api_keys", "seeded"): (_S, {"add ", "hide ", ":saved", ":missing"}),
    ("cloud_config", "empty"): (_S, {"plan routing check:on", "local sessions:only local agents"}),
    ("cloud_config", "seeded"): (_S, {"plan routing check:on", "local sessions:only local agents"}),
    ("memguard", "empty"): (_S, {"compact idle sessions at ram:", "compact the largest session at once at ram:",
                                 "quiet time before the guard types into a session:"}),
    ("memguard", "seeded"): (_S, {"compact idle sessions at ram:", "compact the largest session at once at ram:",
                                  "quiet time before the guard types into a session:"}),
    ("remote_filters", "empty"): (_S, {"limited trials:shown", "locally-runnable models:hidden",
                                       "unworking models:hidden", "old models (over the age cutoff):hidden"}),
    ("remote_filters", "seeded"): (_S, {"limited trials:shown", "locally-runnable models:hidden",
                                        "unworking models:hidden", "old models (over the age cutoff):hidden"}),
    ("theme_config", "empty"): (_S, {"local:cyan", "hue local:", "hue remote:"}),
    ("theme_config", "seeded"): (_S, {"local:cyan", "hue local:", "hue remote:"}),
}


# --------------------------------------------------------------------------- tests ----

@pytest.mark.parametrize("target", TARGETS)
def test_every_csl_label_is_on_the_gui_page(crawl, target):
    page = crawl.page
    page.goto(crawl.url(target))
    _wait_ready(page)
    _expand_all(page)
    _wait_stable(page, timeout=8000)
    text = norm(_body_text(page))
    missing = [lbl for lbl in csl_labels(target) if norm(lbl) and norm(lbl) not in text]
    if missing:
        gate = KNOWN_MISSING_B2.get((target, crawl.sandbox))
        if gate is not None:
            _, known = gate
            unexpected = [lb for lb in missing
                          if not any(k in norm(lb).lower() for k in known)]
            if not unexpected:
                pytest.xfail(f"B2: known missing labels on /{target} [{crawl.sandbox}] "
                             f"({len(missing)} labels, e.g. {sorted(set(missing))[:4]})")
            assert not unexpected, (f"/{target}: NEW missing labels "
                                    f"(known: {sorted(known)}): {unexpected}")
        assert not missing, f"/{target}: labels csl shows that the GUI lacks: {missing}"


@pytest.mark.parametrize("target", TARGETS)
def test_every_row_has_an_effect(crawl, target):
    mark = len(crawl.tb)      # only THIS test's stdout slice is judged
    rows = crawl.scan(target)
    crawl.drain()
    # print BEFORE any gating: the green-but-inert guard's per-target evidence must
    # surface even when the param then xfails on known findings
    print(f"CRAWL /{target}: {len(rows)} rows -> "
          f"{dict(Counter(e for _, e in rows))}")
    assert rows, f"/{target}: the crawler clicked zero rows (green-but-inert)"
    dead = [(d.rsplit("|", 1)[-1].strip(), d) for d, e in rows if e is None]
    if dead:
        gate = KNOWN_DEAD_B2.get((target, crawl.sandbox))
        if gate is not None:
            _, known = gate
            unexpected = [txt for txt, _ in dead
                          if not any(k in txt.lower() for k in known)]
            if not unexpected:
                pytest.xfail(f"B2: known dead rows on /{target} [{crawl.sandbox}]: "
                             f"{sorted(set(txt for txt, _ in dead))}")
            assert not unexpected, (f"/{target}: NEW dead rows (known: {sorted(known)}): "
                                    f"{unexpected}")
        assert not dead, f"/{target}: dead rows (no observable effect): {[d for _, d in dead]}"
    bad = crawl.app_tracebacks(since=mark)
    if bad:
        if all(all(g in b for g in CATALOG_TB_GLYPHS) for b in bad):
            pytest.xfail("B2: /catalog raises FileNotFoundError when the overlay store is "
                         "missing — the traceback from /download's 'Edit overlay catalog' "
                         "click lands in this test's stdout window")
        Path(f"/tmp/b1-server-tb-{target.replace(':', '_')}.log").write_text(crawl.tb)
        assert not bad, f"/{target}: server-side app traceback(s): {bad[0][-2500:]}"


def test_crawler_flags_planted_dead_row(browser):
    """Planted positive: FA_GUI_TEST_PLANT_DEAD_ROW=1 renders one extra .row-action with NO
    handler on /home — the detector must flag exactly that row (and nothing else)."""
    c = Crawl(browser, seeded=False, extra={"FA_GUI_TEST_PLANT_DEAD_ROW": "1"})
    try:
        rows = c.scan("home")
        c.drain()
        dead = [d for d, e in rows if e is None]
        assert len(dead) == 1, f"expected exactly the planted dead row, got: {dead}"
        assert "Planted dead row" in dead[0], dead
    finally:
        c.close()
