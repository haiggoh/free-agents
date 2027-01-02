# csl ↔ NiceGUI parity inventory (2026-11-16, corrected 2026-11-16 after live probing)

Re-measured 2027-01-01 on `feat/nicegui-catchup` (the branch merged with main through v0.105.63, commit 3bb8cac7); earlier inventories: `feat/nicegui-frontend` on main 0.63.2 (3368b20, 2026-11-25) and 0.59.3 (b2e581f). Open gaps: `docs/gui/GAPS-2026-12-31.md` (gaps 1, 2, 3, 5 closed 2027-01-01 by the close-gaps plan).
Sources: csl screens = `class *Screen` in `bin/session_picker_model.py` + all `nav_target=`
values; GUI = `bin/fa_gui/app.py`.

**Correction to the first draft of this file:** the `/{full_path:path}` catch-all already
renders EVERY known nav target through the shared `picker_core.build_screen` (verified live:
all probed routes return 200). The real gap was never empty pages — it was that only the
`/local` and `/remote` lanes loaded their inventory data; every other screen rendered with
an empty cache. Fixed in Task 1: the catch-all now prefetches each screen's declared
`build.prefetch` kinds through a loader map mirroring the TUI's `LOADERS`
(`tests/test_gui_prefetch.py`). What remains missing per screen is its interactive/write
bits, listed below.

**Legend:** ✅ real GUI page · ◐ page exists but the screen's actions are partial ·
❌ no page — falls into the catch-all (empty page + Back-to-Home) · the GUI's adapter maps
the nav target but no `@ui.page` exists for it.

## Screen parity table

> **Launch boundary (re-measured 2027-01-01):** every "dispatches" / "launches" below is proven up
> to the GUI's launch hook: tests set `FA_GUI_LAUNCH_STUB`, which records the exact argv. The
> production branch of that hook now exists (`dispatch_launch` → `fa_gui.terminal_host.open_in_terminal`,
> a real Terminal window plus a launch ok/FAILED notice). Its contract is stub-tested
> (`tests/test_gui_terminal_host.py`, `FA_GUI_TERMINAL_STUB`), but no test opens a real terminal and
> this catch-up did not try one by hand, so what the GUI RUNS is still proven at the argv level only.

| csl screen / nav target | csl source | GUI status (measured) | Still missing |
|---|---|---|---|
| home | `HomeScreen` | ✅ `/home` renders | — |
| local sessions | `LocalScreen` | ✅ `/local` renders with data + #missing cleanup offer (red rows → confirm → `csl --unregister-models`) | the doc's earlier "download entry point" note was a mis-inventory: csl's LocalScreen has no such row either (it lives on Home → /download) |
| remote sessions | `RemoteScreen` | ✅ `/remote` renders with data; the hover infobox is csl's own `info_text` (notes, thinking constraint, provider-limits facts: requests/min, quota, max output, context) | — (`remote_filters` controls: own ✅ row; the 🚦 rate-limiter row's tool:rl-* actions dispatch argv — showing their OUTPUT like csl's run_child panel is part of the launch hand-off, see the launch boundary note) |
| lowkey | `LowkeyScreen` via `tool:lowkey` | ✅ renders via catch-all (data prefetched) + model CHOOSER (local + API agent rows; a row selects, no launch; selection persists across the dialog round-trip) + prompt:session dialog (typed name, csl validation) + prompt:oneshot dialog; convo launch carries --session NAME + --provider (Savers.last_launched 4-arg mode fix) | — |
| download local models | `DownloadScreen` via `tool:download` | ✅ queue rows + review dialog + confirm→CLI argv all browser-proven (2eb5ea1) | — |
| about | `AboutScreen` | ✅ renders | — |
| api keys | `APIKeysScreen` | ✅ renders the provider list with live Saved/Missing status, signup link and Add key; the key write goes through the SAME Store (`install/setup-api-keys.py`, `LA_API_KEYS_DIR`) | — (csl has no key-remove action either — the Store only adds; a GUI remove is a design decision, gate G4-keys-remove) |
| rate limiter | `RateLimiterScreen` | ✅ renders; the reset row confirms (csl's wording) and dispatches the state-file delete; main 0.63.x rows: the fairness knobs (grant policy, aging tiers, waiter TTL/poll, deficit rate/cap, lane share cap, fast lane, lane approval) render as cycles and persist, Dispatch boost flips on/off like csl's plain row, "Toggle priority lane for THIS session" dispatches `rate_limiter.py lane-toggle --user-approved` (browser-proven) | — |
| memguard (OOM guard) | `MemoryGuardScreen` | ✅ renders (switch + cycle controls, switch toggles on name/value click) | — |
| cloud session config | `CloudConfigScreen` | ✅ renders; route/timeout-tier rows cycle AND persist to ~/.claude/settings.json env (firewall-tested with a temp HOME), label rebuilt in place | — |
| theme config | `ThemeConfigScreen` | ✅ renders + GUI-only appearance section (`render_appearance`): presentation cycle (compat/modern tiles), translucent switch, opacity slider 0–100%, blur request, 🌙 dark-mode switch (dark-shell CSS tokens flip text). Native vibrancy MATERIAL now follows dark_mode (mediumLight/ultraDark; fail-open pyobjc patch on pywebview's BrowserView, in-process readback spike-verified 2026-11-20), so 0% opacity is bright in light mode; the ×1.35 tint hack was removed — tint_alpha is the raw opacity in every mode. 🌗 follow-system switch (launch-only). Tile-emoji theme option for modern tiles: subdued (default) | noto (mono line-art variable font, theme ink color, VS16-stripped) | full (Apple color emoji). The Tile emoji row shows only in the tiles menu (irrelevant in compatibility); the presentation value reads "Tiles menu"; theme rows toggle on name/value click (csl parity); the theme menu's real Back-to-home tile is the live style preview; dark-mode subdued = full-brightness bitmap + white silhouette overlay (::after, 0.6) since brightness>1 blew out the highlights. Theme accent rows now show a live swatch chip (name + hex from THEME_PRESETS/the stored custom value) that follows the cycled value. All 12 csl THEME_PRESETS (incl. Yellow #FFD700, Lime #ADFF2F) are reachable in the accent cycle and paint their colour (`test_theme_accent_reaches_yellow_and_lime_presets`, computed style) | — |
| remote filters | `RemoteFiltersScreen` | ✅ renders; filter toggles APPLY to the remote list at paint time (csl's visible_agents predicate); main 0.62.0 "Large context only (>256k)" defaults ON, hides rows whose KNOWN context is ≤262144 and persists through the injected saver (browser-proven; also fixes csl's AttributeError on that toggle) | — |
| runtime manager / backend | `RuntimeManagerScreen` | ✅ renders; version data prefetched; the `runtime_versions:<op>` sub-screens render the version list and a row click dispatches the op (remove confirms via prompt:rt-remove first) | — |
| runtime + launchd | `RuntimeScreen`, `LaunchdScreen` | ✅ renders; status/run-once rows dispatch; install/uninstall confirm with csl's question + detail line, Yes dispatches `manage-backend.py launchd install|uninstall`, No runs nothing and says "launchd unchanged — nothing was run" (browser-proven) | — |
| model tournament (main, 12-29) | `TournamentScreen` via Remote's `x` row (`tool:tournament`) | ✅ renders through the catch-all; crawl `[*-tool:tournament]` (both tests); "Show latest results" notifies the shared `tournament_results_line()`, "Open how-to doc" opens `docs/tournament-battery.md` via `open_url`, "Run battery exam" opens the model prompt | the prompt's Yes path (run_battery.py launch) is not proven — see GAPS |
| home: local server clean-up (main, 12-22) | `HomeScreen` x / e | ✅ (2027-01-01) orphan count off the UI thread, "(N found)" / "none left" / "working…", headless sweep + RESULT toast + recount, escalation row, greyed row refused — `tests/test_gui_evict_row.py` (7); crawl `[*-home]` (launch-stub servers record the sweep) | re-count on render (≤ every 15 s) instead of csl's background timer |
| api keys: paid fallback + meta.ai guest (main, 12-04 / 12-31) | `APIKeysScreen` f / g / p | ✅ (2027-01-01) render as buttons (`run_only`); OFF saves at once; ON opens csl's consent copy, Yes saves (meta.ai + browser-venv install dispatch), No saves nothing — `tests/test_gui_consent_dialogs.py` (4); crawl `[*-api_keys]` | — |
| hidden-model report | `tool:report` | ✅ the row dispatches the report CLI (browser-proven) | — |
| prompts (session name, rt-remove, download review) | `prompt:*` | ✅ browser click-throughs: download queue → review dialog → confirm argv (`test_download_queue_review_confirm_produces_cli_argv`), rt-remove confirm before the op (`test_runtime_versions_rows_dispatch_ops`), session-name dialog (`test_lowkey_chooser_selection_rides_the_launch`), launchd install/uninstall (`test_launchd_*_confirm_*`) | — |
| settings write path (all screens) | savers | ✅ fixed d33c609: every build_screen call passes savers; browser test clicks /rate_limiter's ▶ and asserts session-menu.local.json changes | — |
| warnings | `warn:*` | ◐ notice page (message + Back-to-Home) with a browser proof (`test_gui_browser.py` warn: route, 2026-11-22) — the crawler skips `warn:` nav kinds, so no crawl row proves it | a crawl param for warn:* pages |
| quit | — | ✅ handled in app.py (target == "quit"; browser-proven by `test_quit_action_shuts_down_the_app`) — the crawler excludes the Quit row by design (its handler shuts the server down) | — |

## Crawler proof (Task B1/B2 — 2026-12-04)

The ✅ rows above are proven by the csl-parity crawler, `tests/test_gui_parity_crawl.py`:
it derives every screen reachable from home (BFS over `picker_core` nav_targets +
`adapter.TOOL_PAGES` — 23 targets since 2027-01-01, `tool:tournament` asserted), renders each in TWO sandboxes (empty HOME and seeded),
and asserts (1) every label csl shows is on the page (emoji + cycle chrome normalised) and
(2) every clickable row shows an observable effect (url/dialog/dom/stub) with no app-code
server traceback. Param ids are `[<sandbox>-<target>]`; both sandboxes green per target.
Final state (B2, commits 85720641..d4840887): **88/88 crawl params passed, 0 xfailed**
(chunked serial runs `/tmp/b2-crawl-{L,E1a,E1b,E2a,E2b2,E3a,E3b,E4,E5}.log`; the gate
tables KNOWN_DEAD_B2/KNOWN_MISSING_B2 are empty — no known findings remain).
Re-run 2027-01-01 on the v0.105.63-merged branch: the whole `tests/test_gui_*.py` set 339 passed,
0 skipped (`/tmp/ng-gui-all2.log`, GUI venv, -n 4); the tournament crawl params added after it
4 passed (`/tmp/ng-tour.log`).

| Screen | Proving crawl params (both sandboxes green) |
|---|---|
| home | `test_every_csl_label_is_on_the_gui_page[*-home]`, `test_every_row_has_an_effect[*-home]` |
| local / remote sessions | `[*-local]`, `[*-remote]` (both tests) |
| lowkey | `[*-lowkey]` (both tests; chooser rows ● -marked in text) |
| download | `[*-download]` (both tests; overlay /catalog reachable, no 500 on a fresh HOME) |
| about | `[*-about]` (both tests) |
| api keys | `[*-api_keys]` (both tests; headers "NVIDIA: ✅ Saved", "Add <Name> key") |
| rate limiter | `[*-rate_limiter]` (both tests; disabled rows are status lines) |
| memguard | `[*-memguard]` (both tests) |
| cloud session config | `[*-cloud_config]` (both tests; probe row confirms then dispatches) |
| theme config | `[*-theme_config]` (both tests; shipped theme defaults pinned in the sandbox) |
| remote filters | `[*-remote_filters]` (both tests; SHOWN/HIDDEN value forms) |
| runtime manager / versions | `[*-runtime_manager]`, `[*-runtime_versions:<op>]` (effect test) |
| runtime + launchd | `[*-runtime]`, `[*-runtime_launchd]` (effect test) |
| model tournament | `[*-tool:tournament]` (both tests) |
| prompts | the `dialog` effects inside the `[*-api_keys]` / `[*-download]` effect params + the browser click-throughs already cited per row |

Not crawl-proven (kept ✅ on browser-test evidence only): the hidden-model report row
(`tool:report` — `test_hidden_model_report_row_dispatches`) and quit — the crawler skips
`tool:`/`quit` rows by design; `warn:*` is downgraded to ◐ above for the same reason.

## Special functionality: local model list registration & update

csl's local model list is fed by `csl --inventory` + the catalog overlay store
(`~/.claude/free-agents/model-catalog.local.psv` via `bin/la-catalog-overlay.sh`,
migration notice from the SessionStart hook). Registration/update flows in csl:

1. **Download/register a model** — `DownloadScreen`: queue from the catalog, review,
   one `download-models.sh --select A …` call. GUI: ✅ queue → review → confirm argv
   (`test_download_queue_review_confirm_produces_cli_argv`, 2eb5ea1).
2. **Catalog overlay edits** — user-local rows in `model-catalog.local.psv`
   (`la-catalog-overlay.sh path` to print it); migration from old layouts.
   GUI: ✅ `/catalog` page (add/remove rows through `catalog_overlay.py`'s validated
   read/write, comments preserved, subdir defaults to the repo basename as
   `download-models.sh` requires); reachable via "✏️ Edit overlay catalog" on /download;
   browser-proven: store-file bytes asserted, invalid rows rejected with notify + no write,
   download-screen catalog cache refreshed after a write.
3. **#missing cleanup** — registered alias whose weights are gone is offered once per
   session for removal/migration. GUI: ✅ `/local` renders `#missing` aliases as red
   `data-missing` rows; clicking one opens a confirm dialog whose Yes dispatches
   `csl --unregister-models <alias>` (the same subcommand csl's panel uses), refreshes
   the local inventory synchronously and returns to `/local`; browser-proven (stub argv
   asserted, row detaches after removal).
4. **Backend install/upgrade** — runtime manager screen (`download-models.sh` for
   backends, `runtime_versions:install/validate/info`). GUI: ✅ the `runtime_versions:<op>`
   rows dispatch the op for the clicked version, remove confirms first
   (`test_runtime_versions_rows_dispatch_ops`; argv-level, see the launch boundary note).
5. **Model profiles** — `la-model-profile.py` list/artifact/… drive capability display
   in the list. GUI: reads the catalog for display only.

GUI currently has: model LIST display on /local (load_local_models), launch, and the
/catalog overlay-edit screen that writes the overlay store (see item 2).

## Suggested build order (feeds the plan)

1. tool:download + tool:lowkey routes (they already map) — highest user value
2. api_keys, rate_limiter+tools, memguard, theme_config, cloud_config (settings screens)
3. runtime_manager (+versions) — the backend manager, includes update functionality
4. remote_filters, about, prompts/warns, hidden-model report
5. model-list registration/update (section above) — depends on #1 and #3
