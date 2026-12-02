# NiceGUI bug bash, csl-parity crawler and reusable theme — Implementation Plan

**Status:** approved

> **Lasting Plans:** when every task below is done, set the Status line to `completed` by running `lasting-plans complete "docs/superpowers/plans/2026-12-02-nicegui-bugbash-parity-theme.md"` as the closing step.

> **Highest granted boundary: PUSH `feat/nicegui-frontend` to origin.** Merge, tag, release, plugin
> refresh and any change outside the worktree are NOT authorized (user, 2026-12-02).

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:executing-plans (native: the executor
> implements every task in its own session, then ONE final whole-branch review). Steps use
> checkbox (`- [ ]`) syntax. Milestone QC per `~/.claude/plans/_PLAYBOOKS/Playbook-milestone-qc-offload-test-proof.md`
> at M1, M2, M3 (out-of-family `/offload` dispatch, every proposed mutation RED, delivery-shaped receipts).

**Goal:** Make the GUI suite honestly green, prove every csl submenu works in the GUI by clicking it,
and move what makes our design differ from stock NiceGUI into a liftable `fa_gui/theme/` package
whose barrier test makes it impossible to fall back to a stock widget we redesigned.

**Architecture:** Phase A fixes the 22 tests failing at `f71d35ef` by root cause (timing flakes,
tests stale against later user rulings, a lane-list cluster, a capability-coverage cluster, a few
real bugs). Phase B adds one crawler test that visits every screen reachable from home and clicks
every row, asserting an observable effect — the dead-row detector that would have caught the
2026-12-02 api-keys regression. Phase C extracts tokens/CSS, the widget components and the native
window shell into `bin/fa_gui/theme/` (imports: nicegui + stdlib only) and adds the default-widget
barrier. Phase D (the Screen/Action → GUI renderer) gets its OWN plan, written as Task C5, because
its Protocol must be designed against the components C2 produces.

**Tech Stack:** NiceGUI 3.19 (Quasar/Vue), pywebview, Playwright (chromium), pytest + pytest-xdist
in `~/.local/share/free-agents/gui-venv`.

**Spec:** the user's request of 2026-12-02 (this session) + their AskUserQuestion answers:
theme home = in free-agents, liftable; scope = tokens + light/dark CSS, widget components, native
window shell, menu-model renderer — *"record what sets our design apart from an out of the box
nicegui installation … pin not to use any of the default buttons and other widgets we
intentionally redesigned so that we don't accidentally get those defaults again"*; ship depth =
push the branch as backup only. Prior parity spec: `docs/gui/PARITY-csl.md`,
`docs/superpowers/plans/2026-11-16-nicegui-csl-parity.md`.

**Baseline receipts (2026-12-02):** at `f71d35ef` the GUI suite (`tests/test_gui_*.py
tests/test_picker_core*.py`) = 22 failing tests (101 incl. subtests), parallel and serial alike;
b3's "37/37 green" was a subset. `1a392206` (api-keys harmonica fix) adds no new failure.
Logs: `~/ClaudeWorkspace/backups/nicegui-baseline-2026-12-02/baseline-{par,serial}.log` + `.failed` id lists (durable copy outside the repo; A0 distils them into `docs/gui/`).

## Global Constraints

- Work in `~/ClaudeWorkspace/.wt/fa-nicegui`, branch `feat/nicegui-frontend`. Push at M1/M2/M3. NO merge, tag or release (user 2026-12-02).
- GUI tests: `~/.local/share/free-agents/gui-venv/bin/python -m pytest …`; full runs `-n auto` (xdist installed 2026-12-02), targeted reruns `-p no:xdist`.
- Every test is delivery-shaped (live page, visible text clicked, computed style read) and every new assertion is seen RED before its fix.
- Never set `id` on Quasar elements (NiceGUI 3.19 drops them); switch state lives on the wrapper (`aria-checked`).
- A handler defined inside a loop pins EVERY free name as a default argument — three such bugs shipped in the api-keys block.
- Newest user ruling wins over a test. A test that depends on a default writes the store it assumes; only the test that pins the default itself may rely on it.
- `bin/fa_gui/theme/**` imports only `nicegui`, `pywebview`/`AppKit` (shell only) and stdlib.
- Each commit adds its line to `CHANGELOG.md`, matching the branch's existing entries.

## Standing rules for the executor (blunt on purpose — you have no chat history)

1. Work ONLY in `~/ClaudeWorkspace/.wt/fa-nicegui`. Never switch the branch of `~/ClaudeWorkspace/free-agents` (canonical checkout: launchers and the plugin cache resolve through it).
2. Never merge, tag, release, `claude plugin update`, or edit the plugin cache.
3. Never run tests against the real `~/.api_keys`, `~/.claude/free-agents/gui-appearance.json` or `~/.claude/settings.json`: every GUI server gets a temp `HOME` (the `Server` helper in `tests/test_gui_qc_round.py` / `tests/test_gui_browser.py` already does this — reuse it). A keys dir must be a `realpath` (macOS `/var` is a symlink and the Store refuses it).
4. Never kill a process you did not start. GUI test servers are stopped by their own `Server.stop()`; the user's running GUI app (`bin/fa_gui/main.py`, native window) is NOT yours.
5. Stage by path, never `git add -A`. Pipe test output to a file and read `EXIT:$?`; a pipeline's exit is its last stage's.
6. A count is not a verdict: name the `FAILED <test id>` lines before attributing a cause (a 2026-12-02 misread took "1 failed, 3 passed" as confirming the wrong test).
7. An assertion that contradicts a verified fact means inspect the instrument — never weaken the assertion to pass.
8. Reaching a gate below that needs the user: ask ONE AskUserQuestion naming the gate, the evidence and the options, then STOP that task (continue independent tasks).

## Authority matrix

| Operation | Status |
|---|---|
| Edit/commit inside the worktree; run tests with temp HOME; install test-only deps into `~/.local/share/free-agents/gui-venv` | allowed now |
| `git push origin feat/nicegui-frontend` | allowed after each milestone's receipts are green |
| Change a test to match an app behaviour (A2/A3 "STALE") | allowed after the ruling commit + quote is recorded in the verdict table; two conflicting rulings → ask: "Test X pins ruling A (commit a), the app follows ruling B (commit b) — which one stands?" |
| Changing app behaviour a user ruling fixed (defaults, visible-by-default lists, …) | needs separate user permission |
| Merge / tag / release / plugin refresh / editing files outside the worktree (incl. `.claude/rules`, memory) | prohibited in this plan |

## Phase 0 — forced preflight, read-only, before any mutation  `free:session`

- [ ] Write three sentences: how A (an honest green suite) enables B (a crawler whose failures mean something), how B feeds C (C's barrier reuses `crawl_targets()`), and what M3 delivers.
- [ ] `git -C ~/ClaudeWorkspace/.wt/fa-nicegui status --porcelain` → empty (*dated observation 2026-12-02 16:00: clean after the plan commit*); `git log --oneline -1`; `git ls-remote origin refs/heads/feat/nicegui-frontend` = HEAD. Dirty paths you did not make → STOP and ask. (`.claude/rules/` holds a git-ignored symlink to the canonical NiceGUI dev rule — leave it.)
- [ ] `git -C ~/ClaudeWorkspace/free-agents rev-parse --abbrev-ref HEAD` → `main` (canonical untouched).
- [ ] `~/.local/share/free-agents/gui-venv/bin/python -c "import xdist, playwright, nicegui; print(nicegui.__version__)"` → prints `3.19.x` (*confirmed live 2026-12-02*).
- [ ] Baseline: full GUI suite `-n auto` → record the FAILED id set and diff it against A0's list; anything new since 2026-12-02 is investigated before A1.

## Review Focus

1. Two clients/windows at once — per-client state and the shared `gui-appearance.json.resolved-dark` sidecar must not cross-talk → A3 keeps `test_two_clients_have_independent_state`; C4 adds `test_two_windows_dark_sidecar_isolated`.
2. A keys dir that is symlinked, loose (group/world bits) or missing → the Store refusal shows in the dialog, never escapes silently → pinned 2026-12-02 by `test_api_keys_screen_writes_a_key` + C2's `test_harmonica_add_key_store_refusal_shown`.
3. Screens with EMPTY inventories (no local models, no keys, no runtimes) → B1 crawls twice: empty sandbox HOME and seeded.
4. Clicks faster than the websocket round-trip (cycle arrows, switch) → C2 `test_cycle_row_rapid_clicks_settle` (5 clicks, no sleeps, final value = start+5 mod n).
5. Dark mode × 0 % opacity → C3's rendered-defaults check runs every route in light AND dark.

## Offload distribution (plan level)

Tasks tagged below: 9 `free:session`, 4 `cloud:<reason>` (A3, A4, A5, C5). If a free session
executes this plan, harden it with `lasting-plans:plan-airtight` first (it crosses the push boundary). Root-cause tasks stay cloud only until the
cause is verified (the `cloud:` reason expires then; the mechanical edits it produces are
`free:session`). Every free task's output is reviewed at its milestone — the 2026-12-01 hollow
accordion test came from an unreviewed run.

---

## Phase A — bug bash, target: suite 0 failed twice under `-n auto`  (`free:session` + `cloud:root-cause`, per task)

### Task A0: Freeze the baseline evidence  `free:session`
**Files:** Create `docs/gui/baseline-2026-12-02.md`
- [ ] Copy the failing-test list + first `E` line per test from `~/ClaudeWorkspace/backups/nicegui-baseline-2026-12-02/baseline-serial.log` (regenerate with `pytest -p no:xdist -q` at `f71d35ef` if /tmp was cleared). Commit.

### Task A1: Timing flakes → condition waits  `free:session`
**Files:** Modify `tests/test_gui_qc_round.py` (`test_tint_follows_dark_switch_in_same_paint`), `tests/test_gui_browser.py` (`test_theme_accent_reaches_yellow_and_lime_presets`), `tests/test_gui_playwright.py` (`GuiQuitTests.test_quit_action_shuts_down_the_app`)
- [ ] Tint: replace `wait_for_timeout(400)` + two reads with ONE `page.wait_for_function("()=>document.querySelector('.shell-root').classList.contains('dark-shell') && getComputedStyle(document.getElementById('tint-layer')).backgroundColor.includes('20, 20, 20')", timeout=5000)` — keeps the same-paint claim (both true in one evaluation), drops the fixed sleep.
- [ ] Theme accent: after each `.cycle-right` click, `wait_for_function` until `.cycle-value` text differs from the previous value (no 250 ms sleep); the swatch read waits until its colour differs from the previous swatch.
- [ ] Quit: read the failing call log first; replace its fixed wait the same way.
- [ ] Verify: each test 5× under `-n auto` alongside the whole suite: 5/5 pass. Commit.

### Task A2: Tests stale against later user rulings  `free:session` (classification), cloud review at M1
**Files:** Modify the tests listed; append the verdict table to `docs/gui/baseline-2026-12-02.md`
Candidates: `test_default_store_means_no_window_args` (`{'transparent': True}` — round-3 default 25 % translucency, e6f9631f), `test_dealt_direction_tokens_applied` + `test_dark_mode_tokens_differ_from_light` (`rgba(0,0,0,0)` grounds — the tint layer makes grounds transparent), `test_translucent_tint_layer_css_alpha`, `test_translucency_toggle_defaults_blur_on`, `test_theme_screen_gui_appearance_section` (`'Compatibility' != 'compatibility'`), `test_modern_metro_grid_layout`, `test_tile_size_policy_per_screen`, `test_modern_presentation_renders_tiles_with_same_nav` (`['', '', 'about', …]`).
- [ ] Per test: `git log -S'<asserted literal>' --oneline -- bin/fa_gui` → the commit that changed the behaviour; its message/CHANGELOG line names the ruling. Verdict ∈ {STALE (ruling newer than test), BUG (no ruling → A5)}. Record commit + ruling quote per row.
- [ ] STALE: rewrite the test to pin the CURRENT ruling; tests that assumed a default now write the store explicitly (`LA_GUI_APPEARANCE_FILE` in a temp dir). Keep ONE test pinning each default itself.
- [ ] Each rewritten assertion: mutate the production value it pins (e.g. default opacity 25→0) → RED; restore → GREEN. Commit per test file.

### Task A3: Lane-list click timeouts  `cloud:root-cause` (expires once the cause is verified; the edits are `free:session`)
**Tests:** `test_model_row_click_launches`, `test_list_min_height_and_emergency_window_scroll`, `test_model_list_scrolls_internally_infobox_pinned`, `test_two_clients_have_independent_state`, `test_go_launch_and_nav_stay_top_level`, `test_remote_filter_applies_to_the_remote_list`, `test_large_context_only_filter_applies_to_the_remote_list`, `test_remote_row_infobox_is_csls_info_text_with_limits`, `test_local_missing_row_offers_cleanup_and_unregisters`
- [ ] Hypothesis to TEST, not assume: 3443bcd9 ("visible lists") made lane lists expanded by default, so tests that click "Choose model" first now COLLAPSE the list and time out on a hidden row. Evidence: each failure's Playwright call log ("waiting for … to be visible" after a Choose-model click). `test_go_launch_and_nav_stay_top_level` (`0 != 1` Go launch rows) may be a separate cause — check separately.
- [ ] If confirmed: decide per test from the newest ruling (csl's Choose-model toggle vs visible-by-default) whether the TEST or the APP is wrong; ask the user only if the two rulings conflict.
- [ ] Red → fix → green per root cause; commit per cause.

### Task A4: Capability-coverage cluster (~50 subtests)  `cloud:root-cause`
**Test:** `tests/test_gui_capability_coverage.py` (`test_typed_setting_rendered_as_select_not_button`, `test_nav_controls_expose_target`)
- [ ] It calls HomeScreen.l (a nav row) "typed". Find the predicate the test uses to classify a row as typed and what `adapter.render_plan` emits as `kind`; establish whether the model (`Action.choices`/`value` now set on nav rows), the adapter, or the test drifted (`git log -L` on the predicate).
- [ ] Fix the drifted side; mutation: re-introduce the drift → RED. Commit.

### Task A5: Remaining real-bug candidates  `cloud:root-cause` (one red→green commit each)
- [ ] `test_download_queue_review_confirm_produces_cli_argv`: the review dialog shows `0 queued, 0.0 GB` after queueing granite-4.2-30b — queue state does not reach the review payload.
- [ ] `test_runtime_versions_rows_dispatch_ops`: `wait_for_selector` timeout on the version rows.
- [ ] Any A2 row with verdict BUG.
- [ ] Hygiene guard: `bin/fa_gui/main.py:132` sets `os.environ["LA_GUI_NATIVE"]` in-process; add an autouse fixture in `tests/conftest.py` that snapshots and restores `os.environ` around every `tests/test_gui_*` test (the choke point for all in-process env leaks). Planted positive: a test that sets a var, followed by one asserting it is gone.

### Milestone M1
- [ ] Full suite twice: `-n auto -q tests/test_gui_*.py tests/test_picker_core*.py` → `0 failed` both runs (quote both result lines).
- [ ] Milestone QC dispatch (playbook) over the A-phase diff; push; `git ls-remote` = HEAD.

---

## Phase B — csl-parity crawler  (`free:session`, per task)

### Task B1: `tests/test_gui_parity_crawl.py`  `free:session` (design fixed here)
**Interfaces — Produces:**
- `crawl_targets() -> list[str]` — BFS from `"home"` over `picker_core.build_screen(m.Nav(target), settings, cache={})` following every action's `nav_target`; derived, never a literal list.
- `csl_labels(target: str) -> list[str]` — the labels csl shows for that screen: `screen.actions()` visible rows (+ per-screen expanded items such as APIKeysScreen's Open-signup / Add-key / `_hide_item` rows).
- `click_effect(page, locator) -> str | None` — click, then return the first observed effect among `"url"`, `"dialog"` (`.q-dialog` visible), `"dom"` (page `innerText` changed), `"stub"` (launch/terminal stub log grew); `None` = dead row.
- [ ] Test 1 `test_every_csl_label_is_on_the_gui_page[target]`: each `csl_labels(target)` entry (emoji + whitespace normalised) is in the page text.
- [ ] Test 2 `test_every_row_has_an_effect[target]`: expand every `.group-header` first, then for every `.row-action, .tile, .cycle-left, .cycle-right, .switch, a.action-link, .q-btn` assert `click_effect(...) is not None`, navigating back to the target between clicks; server stdout gains no `Traceback`.
- [ ] Run both twice: empty sandbox HOME, and seeded (CSL_SELF inventory stub + one key file + one runtime) — Review Focus 3.
- [ ] Planted positive: env `FA_GUI_TEST_PLANT_DEAD_ROW=1` makes `/home` render one extra `.row-action` with no handler; `test_crawler_flags_planted_dead_row` asserts Test 2 reports exactly that row. Also re-introduce the 2026-12-02 api-keys bug (drop `with hdr:`) → Test 2 RED on `api_keys`.

### Task B2: Fix what the crawler finds; make PARITY-csl.md cite it  `free:session`, cloud review at M2
**Files:** `bin/fa_gui/app.py` (per finding), `docs/gui/PARITY-csl.md`
- [ ] One red (crawler param) → fix → green commit per finding.
- [ ] Every ✅ in PARITY-csl.md cites the crawler param that proves it; a ✅ without a green crawl row is downgraded to ◐ (the api-keys ✅ was a paper claim on 2026-12-01).

### Milestone M2
- [ ] Crawler green in both sandboxes + full suite `0 failed`; QC dispatch; push; `ls-remote` = HEAD.

---

## Phase C — `bin/fa_gui/theme/` (liftable) + default-widget barrier  (`free:session` + `cloud:spec`, per task)

### Task C1: Tokens + CSS out of `build()`  `free:session`
**Files:** Create `bin/fa_gui/theme/__init__.py`, `bin/fa_gui/theme/theme.css` (the `<style>` bodies now at `bin/fa_gui/app.py:175-373`, verbatim), `bin/fa_gui/theme/install.py`; Modify `bin/fa_gui/app.py`; Test `tests/test_gui_theme_liftable.py`
**Produces:** `theme.install(shared: bool = True) -> None` (adds the head html once).
- [ ] Before moving: Playwright screenshots of `/home`, `/theme_config`, `/api_keys` (expanded), `/local` in light + dark → `docs/gui/screens/theme-move-before/`.
- [ ] Move; `app.build()` calls `theme.install()`.
- [ ] `test_theme_is_liftable`: AST over `bin/fa_gui/theme/**/*.py` — no import of `session_picker_model`, `picker_core`, `fa_gui.app`, `fa_gui.adapter` (planted: a fixture file importing `picker_core` must be flagged).
- [ ] After screenshots pixel-identical to before. Commit.

### Task C2: Widget components  `free:session` (signatures fixed here)
**Files:** Create `bin/fa_gui/theme/widgets.py`; Modify `bin/fa_gui/app.py` (callers); Test `tests/test_gui_theme_widgets.py` (a test-only page mounting each widget, gated by `FA_GUI_TEST_WIDGETS=1`)
**Produces:**
- `outline_button(text: str, on_click: Callable[[], None]) -> ui.button` — props `flat unelevated no-caps`, class `btn-outline`.
- `action_link(text: str, url: str) -> ui.link` — new tab, class `action-link`.
- `menu_row(text: str, on_click: Callable[[], None], data: dict[str, str] | None = None) -> ui.label` — classes `menu-item row-action`.
- `switch(on: bool, on_toggle: Callable[[bool], None]) -> ui.element` — the M3 pill now built in `_render_row` (state on the wrapper's `aria-checked`).
- `cycle_row(name: str, value: str, on_step: Callable[[int], None]) -> ui.row` — `< value >`, left arrow first.
- `text_input(label: str, password: bool = False) -> ui.input` — class `gui-input`.
- `harmonica(rows: list[HarmonicaRow]) -> ui.column` with `@dataclass HarmonicaRow(key: str, title: str, status: str, build_body: Callable[[], None])` — the header row CONTAINS title + right-aligned status (class `provider-status`), body hidden until clicked, triangle ▸/▾; every handler bound by construction (no loop closures in callers).
- [ ] Tests (each RED first against a deliberately broken widget): click effects per widget; `test_harmonica_header_contains_title_and_status`; `test_harmonica_add_key_store_refusal_shown` (symlinked keys dir → message in the dialog); `test_cycle_row_rapid_clicks_settle` (Review Focus 4).
- [ ] Port `app.py` callers (api_keys block → `harmonica`; Save/Cancel/Add key → `outline_button`; signup → `action_link`; Hide row → `menu_row`). Full suite + crawler green. Commit.

### Task C3: The default-widget barrier + the design-delta record  `free:session`, cloud review of the mutation proof at M3
**Files:** Modify `bin/fa_gui/theme/widgets.py` (add `FORBIDDEN_DEFAULTS: dict[str, str]` — stock call → reason — covering `ui.button`, `ui.switch`, `ui.toggle`, `ui.checkbox`, `ui.expansion`, `ui.input`, `ui.select`, `ui.radio`, `ui.slider`, `ui.link`; and `THEMED_BUTTON_CLASSES = ("btn-outline",)`); Create `bin/fa_gui/theme/README.md`, `tests/test_gui_theme_barrier.py`
- [ ] `theme/README.md` — "What sets our design apart from stock NiceGUI": one table row per redesigned widget: stock default → our replacement → why (user ruling + date/commit) → pinning test. Seed from history: switch (ea31a619, aria-checked wrapper; the stock q-toggle resisted restyling), flat outline buttons (no caps/shadow/primary blue), harmonica instead of `q-expansion-item`, `< value >` cycle rows, tile-styled input, action-link rows, no `id` on Quasar elements (5ac79654), emoji font stack + subdued tile emoji, tint layer + vibrancy.
- [ ] `test_no_stock_widgets_outside_theme`: AST over `bin/fa_gui/**/*.py` except `theme/widgets.py`; resolves every alias bound to nicegui (`from nicegui import ui as _ui`, `import nicegui`, `from nicegui.ui import button`) and flags calls to any `FORBIDDEN_DEFAULTS` key.
- [ ] `test_barrier_catches_planted_aliases`: the scanner flags all three alias forms above in fixture strings and passes a clean one.
- [ ] `test_rendered_pages_carry_no_quasar_defaults[target, mode]`: for every `crawl_targets()` route, light and dark: no `.q-toggle, .q-checkbox, .q-expansion-item, .q-radio, .q-slider`; every `.q-btn` has a `THEMED_BUTTON_CLASSES` class, computed `text-transform: none`, `box-shadow: none`, `background-color` ≠ `rgb(25, 118, 210)` (Quasar primary).
- [ ] `test_design_record_covers_every_forbidden_default`: each `FORBIDDEN_DEFAULTS` key appears in `theme/README.md`.
- [ ] Mutation proof: add one raw `ui.button("x")` to `app.py` → AST test RED and rendered test RED; remove → GREEN. Commit.

### Task C4: Native window shell into the theme  `free:session`
**Files:** Move `bin/fa_gui/native_window.py`, `bin/fa_gui/appearance.py` → `bin/fa_gui/theme/shell/`; keep `fa_gui.native_window` / `fa_gui.appearance` as one-line re-export shims until Phase D removes them; Test `test_two_windows_dark_sidecar_isolated` (Review Focus 1: two stores in two temp dirs; flipping one never changes the other's sidecar).
- [ ] The liftable test now covers `theme/shell/`. Full suite + crawler green. Commit.

### Task C5: Write the Phase D plan (menu-model renderer)  `cloud:spec` (expires when the plan is approved)
- [ ] `docs/superpowers/plans/<date>-nicegui-theme-renderer.md`: a `MenuScreen`/`MenuAction` Protocol in `theme/` listing exactly the attributes `render_rows`/`_render_row` read today (measure by grepping `action.`/`scr.` in those closures), the move of those closures into `theme/renderer.py`, and `adapter.py` as the session_picker_model binding.

### Milestone M3
- [ ] Full suite + crawler + barrier green twice; QC dispatch; push; `ls-remote` = HEAD; final whole-branch review (most capable model).

---

## Receipts (every milestone appends here: command, expected observation, exit, invariant)

A receipt that did not run is written "NOT RUN", never as passed. On an unexpected failure: stop the
phase, diagnose, fix, rerun, and paste BOTH runs' result lines.

## Side effects in this plan

- Installs into the gui-venv (A-phase deps only; name each in the receipt).
- Browser test servers bind free ports and write only under their temp HOME; the crawler clicks every
  row — launch rows MUST be stubbed (`FA_GUI_LAUNCH_STUB`, `FA_GUI_TERMINAL_STUB`, `CSL_SELF`,
  `CSL_REMOTE_LAUNCHER`, `LA_URL_OPENER`) or a click opens real terminals, browsers or downloads.
  B1's preflight: grep `bin/fa_gui/app.py` for every `subprocess`/`Popen`/`open_url`/`dispatch_launch`
  call site and confirm each is behind one of those stubs before the first crawl run.
- `git push` (allowed per the matrix).

## Adversarial review

- Crawler clicks a launch/download row unstubbed → "effect: dom" reads green → real terminal windows / model downloads on the user's machine → rule: B1 preflight grep above → receipt: stub logs non-empty, no new Terminal windows (`osascript -e 'count windows of app "Terminal"'` before = after).
- "Fix" a stale-looking test by asserting the CURRENT output → suite green → a real regression pinned as correct → rule: A2's ruling commit + quote per row → receipt: the verdict table.
- Barrier AST scan misses an alias form → test green while a raw `_ui.button` ships → stock widget returns → rule: planted alias fixtures in C3 → receipt: the planted test RED then GREEN.
- Theme move changes rendering subtly → tests green (they read classes, not pixels) → visible drift → rule: C1 before/after screenshots → receipt: pixel diff 0.
- Green-but-inert crawler (selector matches nothing) → "every row has an effect" over zero rows → rule: assert ≥1 row per target and the planted dead row RED → receipt: per-target row counts.
- Dirty user work missing from a new worktree → none expected (do all work in the existing worktree) → rule 1.
- Secrets in receipts → a key value pasted from a test dir → rule: tests use synthetic keys (`test-key-12345`), receipts never print key files.

## Final delivery questions (answer in the closing message)

What is implemented vs only planned (Phase D is planned only)? Which receipts actually ran? Is every
user file outside the worktree untouched? Did the run stop at PUSH? Blockers, stated plainly.

## Closing step

The plan is committed on `feat/nicegui-frontend` itself (not a docs-only branch), so it rides that
branch's eventual merge — no separate docs branch to reap. Flip the status on the branch and push:

```bash
lasting-plans complete "docs/superpowers/plans/2026-12-02-nicegui-bugbash-parity-theme.md"
```
