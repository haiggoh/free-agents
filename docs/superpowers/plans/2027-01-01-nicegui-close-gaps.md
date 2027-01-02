# NiceGUI close-gaps Implementation Plan

**Status:** draft

> **Lasting Plans:** when every task below is done, set the Status line to `completed` by running `lasting-plans complete "docs/superpowers/plans/2027-01-01-nicegui-close-gaps.md"` as the closing step (that command cannot see in-repo plans yet, see waypoint `lasting-plans-complete-cannot`; until it can, set the Status line by hand).

> **For agentic workers:** REQUIRED SUB-SKILL: superpowers:executing-plans (native, one final whole-branch review). Steps use checkbox (`- [ ]`) syntax.

**Goal:** make the release gate green on `feat/nicegui-catchup` and close the three parity gaps that block "on par", so the branch can be adopted as `feat/nicegui-frontend`.

**Architecture:** every fix lands in the shared screen model (`bin/session_picker_model.py`) or in the GUI (`bin/fa_gui/app.py`). csl behaviour must not change, and main's own suite is the proof.

**Tech Stack:** Python 3.9+ (3.9 floor), Textual csl, NiceGUI + Playwright (the worktree's `.venv`, Python 3.15).

**Spec:** `docs/gui/GAPS-2026-12-31.md` (gaps #1, #2, #3, #5) and the G-adopt answer in `docs/superpowers/plans/2026-12-31-nicegui-catchup.md` (user, 2027-01-01: "Close gaps first").

**Playbooks applied:** `~/.claude/plans/_PLAYBOOKS/Playbook-milestone-qc-offload-test-proof.md` (mandatory): an out-of-family free `/offload` dispatch at M1 (after Task 2) and M2 (after Task 4), every proposed mutation RED, delivery-shaped receipts. The other playbooks were grepped (`gui|nicegui|parity|milestone`) and none fits this work.

## Global Constraints

1. Work only in `~/ClaudeWorkspace/.wt/fa-nicegui-catchup` on `feat/nicegui-catchup`. Never write in the primary checkout.
2. Stage by path. Commit trailer: `Co-Authored-By: Claude Code <noreply@anthropic.com>`. Push the branch after each task.
3. Never weaken, skip or xfail a test to get green. A test that pins behaviour changes only when the behaviour legitimately moved, and then with a mutation drill that proves it still bites.
4. GUI tests run with the worktree's `.venv`. The gate interpreter is `~/.local/bin/pytest`, which has no nicegui. Set `FA_GUI_LAUNCH_STUB`, `LA_URL_OPENER` and `FA_GUI_TERMINAL_STUB` in every test that could launch, open or spawn.
5. No automated test may run a real `la-evict.sh` sweep, open a real Terminal window or install the real browser venv.

## Authority matrix

| Operation | Status |
|---|---|
| Edit, test, commit and push `feat/nicegui-catchup` | allowed now |
| Free dispatches (M1, M2, final review) | allowed now |
| One REAL launch check (Task 1), which opens a Terminal window on this Mac | needs separate user permission. Ask: "Task 1 needs one real GUI launch: it opens a Terminal running `csl` for a free model. Run it now?" (options: Yes / Skip and keep gap #1 open). STOP until answered |
| Fast-forward `feat/nicegui-frontend` to the catch-up | needs separate user permission (the G-adopt question, asked again at the end) |
| Merge to main, tag, release | prohibited in this plan |

Highest boundary granted: push of `feat/nicegui-catchup`.

## Review Focus

1. A stepper row's new `put(v)` stores a value its own `step` would never produce (wrong type, a value outside the table), so csl then shows a value it cannot cycle from.
2. The GUI evict row calls the slow orphan probe on the UI thread at every render, and the Home page stalls.
3. The consent dialog's Yes saves the opt-in but skips the meta.ai browser-venv install offer that csl makes.
4. A real launch "works" only because the stub env leaked into the manual check.
5. An adoption push that is not a fast-forward (a force), or that moves the wrong ref.

---

## Phase 0: forced preflight (no mutation)

- [ ] Write three sentences connecting Task 2's typed rows to the final adoption question.
- [ ] Check that `git status --porcelain` is clean, that `git rev-parse --short HEAD` equals the origin `feat/nicegui-catchup` tip, and that `git ls-remote origin refs/heads/feat/nicegui-frontend` is `1835d4ff`.
- [ ] Baseline: `~/.local/bin/pytest -q tests/test_action_typed_settings.py` gives 21 failed (the known gap #5). `.venv/bin/python -m pytest -q tests/test_gui_capability_coverage.py` passes in full.

### Task 1: Prove one real launch (GAPS #1)  `cloud:user-gated real Terminal window`

- [ ] Ask the authority-matrix question, then STOP until the user answers.
- [ ] On Yes: start `bin/fa_gui/main.py --browser` WITHOUT any `*_STUB` env and open it with headless Playwright. Click one free remote model row. Verify that a new Terminal window runs `csl`: the launch notice says ok and `pgrep -f csl | wc -l` rises by one. Record the exact model row and notice text in Receipts. The user closes the launched session in its own window.
- [ ] On Skip: leave gap #1 open in GAPS, marked "skipped by the user on <date>".

### Task 2: Typed metadata for the 21 stepper rows (GAPS #5)  `free:session` candidate, then a cloud review

**Files:** `bin/session_picker_model.py` (RateLimiterScreen and CloudConfigScreen actions) and `tests/test_action_typed_settings.py`. The existing test stays unchanged: it is the RED.

- [ ] Give each RateLimiterScreen stepper row `value=lambda: self.value(<key>, <default>)`, `put=lambda v: self._set(<key>, v)` and `choices=` set to the row's STEPS tuple (or `sms._RL_CHOICES[...]` / `sms.RATE_LIMITER_MODES`). Keep `step` as it is.
- [ ] For CloudConfigScreen rows d, t and x: `value` is the stored value the label already reads. `put` is the same store call its `_cycle_*` helper ends in, taking the chosen value instead of the next one.
- [ ] Add `test_put_then_step_round_trip` to `tests/test_action_typed_settings.py`: for every stepper row, `put(choices[0])` followed by `step(+1)` stores `choices[1]` (Review Focus 1). Watch it go RED on one row first, then GREEN.
- [ ] Run `~/.local/bin/pytest -q tests/test_action_typed_settings.py` and expect 0 failed. Run `tests/test_session_picker_model.py tests/test_0564_user_issues.py` in the picker venv and expect 0 failed.
- [ ] Mutation drill: make one row's `put` store `str(v)`. The round-trip test must go RED.
- [ ] **M1 QC:** an out-of-family free dispatch over the diff, per the playbook, with one planted bad row in the copy it reviews.

### Task 3: Home evict row state (GAPS #2)  `cloud:spec (UI-thread design)`

**Files:** `bin/fa_gui/app.py` (the HomeScreen hook in `render_rows`) and a new `tests/test_gui_evict_row.py` (GUI venv, Playwright).

- [ ] The GUI counts orphans OFF the UI thread, using the existing `fa_gui.jobs.Loader` pattern. It sets `scr.orphan_count` and re-renders when the count arrives. `evict_busy`, `evict_ran_once` and `evict_next_tier` persist per client in `st` across re-renders. After the dispatched sweep, the GUI counts again.
- [ ] Tests, with `count_orphans` stubbed:
  - zero orphans: the row is disabled, reads "— none left" and the escalation row shows;
  - three orphans: the row reads "(3 found)";
  - a click: the stub argv is recorded and the row reads "— working…" until the recount.
- [ ] Review Focus 2: with the stub sleeping 2 s, assert that the Home page renders before the stubbed count returns.

### Task 4: Yes paths of the consent dialogs (GAPS #3)  `cloud:GUI dialog wiring`

**Files:** `bin/fa_gui/app.py` (`prompt:paid-fallback`, `prompt:meta-ai-guest`) and tests in `tests/test_gui_playwright.py`.

- [ ] Yes on `prompt:paid-fallback` saves the opt-in with the same call csl's Yes makes. Yes on `prompt:meta-ai-guest` saves it too, and when the browser venv is missing it dispatches the same install argv csl runs (recorded by a stub).
- [ ] Tests cover both Yes paths, both No paths (nothing saved), and the row label flipping to ON after Yes.
- [ ] **M2 QC:** an out-of-family free dispatch over Tasks 3–4, with a planted dead dialog.

### Task 5: Gate, docs, hand back  `cloud:gate run + review triage`

- [ ] Run the full GUI suite (`.venv`, `-n 4`) and the gate commands (`.rtc/pre-flight.sh` plus `test_cmd` from `rtc-ship.json`). Expect 0 failed and 0 unexpected skips. Record the counts.
- [ ] Update `docs/gui/GAPS-2026-12-31.md` (strike each closed gap and cite its proof) and the matching `docs/gui/PARITY-csl.md` rows.
- [ ] Run the final whole-branch review on a strong out-of-family lane. Fix Critical and Important findings TDD-first.
- [ ] Ask the user ONE question: adopt now (fast-forward `feat/nicegui-frontend`, no force), keep working, or stop. STOP.
- [ ] Closing step: `lasting-plans complete "docs/superpowers/plans/2027-01-01-nicegui-close-gaps.md"`, or set the Status by hand (see the header).

## 🚫 Do-not list

- **DON'T** weaken `test_every_stepping_row_is_typed`, for example by narrowing it to `setting()` rows → **INSTEAD** give the rows real value/put → **DETECT** the test file's diff is additions only → **AT** Task 2.
- **DON'T** run `la-evict.sh` or a real launch from a test → **INSTEAD** stub `count_orphans`, `FA_GUI_LAUNCH_STUB` and `FA_GUI_TERMINAL_STUB` → **DETECT** `pgrep -f la-evict | wc -l` is 0 before and after the test run → **AT** Tasks 3 and 5.
- **DON'T** call `count_orphans()` on the UI thread → **INSTEAD** use the Loader pattern → **DETECT** Task 3's 2-second stub test → **AT** Task 3.
- **DON'T** move `feat/nicegui-frontend` without the user's answer, or with a force → **INSTEAD** ask, then run `git push origin feat/nicegui-catchup:feat/nicegui-frontend`, which git refuses unless it is a fast-forward → **DETECT** the pushed ref equals the catch-up tip and `git merge-base --is-ancestor 1835d4ff <tip>` passes → **AT** Task 5.
- **Plan-level false success:** the gate is green only because the GUI suites skipped. `FA_REQUIRE_GUI=1` in pre-flight rules this out, together with the recorded `-rs` skip list of the GUI suite run.

## Offload distribution (plan level)

Task 2 is the one mechanical, checkable transformation (21 near-identical rows), so it is a `free:session` candidate, verified by the round-trip test and M1. Tasks 3 and 4 are UI-thread and dialog design, so they stay `cloud:spec`. QC and review go to `free:dispatch`.

## Receipts

(append per task: command, expected, observed, exit)

- **Status:** approved by the user 2027-01-01 22:25 CET ("Approve, execute").
- **Phase 0** (21:26 UTC): status clean; HEAD = origin `feat/nicegui-catchup` = 64d5b6d0; `feat/nicegui-frontend` = 1835d4ff. Baseline `tests/test_action_typed_settings.py`: 21 failed, 3 passed (rc 1, gap #5). `tests/test_gui_capability_coverage.py`: 11 passed (rc 0). Three sentences: typed rows are the last gate red; a green gate is the precondition for adoption; adoption is the question Task 5 asks.
- **Task 1** (user answered "Yes, run it now"): `/tmp/ng-t1/real_launch.py` started `bin/fa_gui/main.py --browser --port 8791` under an env of HOME/PATH/USER/LANG/TMPDIR only (asserted: no `*_STUB`). It opened `/remote` (15 model rows) and clicked `.model-row[data-model="z-ai/glm-5.3-flash"]`. Notice: `launch ok: opened in terminal: …/bin/remote-session.sh --model z-ai/glm-5.3-flash`. Terminal windows 0 → 1 (`osascript … count windows`). rc 0. The GUI server was stopped by the script. Gap #1 CLOSED.
- **Task 2** (b5c6123b): `test_put_then_step_round_trip` RED 20 rows → GREEN; `tests/test_action_typed_settings.py` 0 failed; related suites 339 passed (gate interpreter) and 142 passed (picker venv). Mutation `put` stores `str(v)` → 13 RED. **M1** (gemini-3.8-flash/google) caught the planted wrong-key row "d". Fixes (bf108418): `test_put_is_what_the_row_label_shows` (the plant is RED there; the round trip could not see it) and `_cycle_default_mode` policy check first again. **Incident:** the sweep tests wrote Fire Red into the user's real theme store (`Path.home()` store, unsandboxed). The colours were restored from evidence, and the barrier is an autouse `LA_THEME_CONFIG_DIR` plus a fail-closed run-end check (`test_conftest_theme_sandbox.py` RED → GREEN).
- **Task 3** (f4346a28, 71d47b02): `tests/test_gui_evict_row.py` 7 passed. Drills: no disabled guard → RED; no busy restore → RED; no launch-stub fence → RED. Ruling: the double-click busy guard's test stays green without the guard (the re-render disables the row first), so it pins behaviour only. **M2** (gemini-3.8-flash/google) caught the planted dead Yes button. Its real finding (launch-stub servers reached the real la-evict sweep) is fixed in 71d47b02; the other six were rejected with reasons in that commit.
- **Task 4** (f4346a28): `tests/test_gui_consent_dialogs.py` 4 passed. Drills: no save → RED; no install dispatch → RED. Ruling: the tests live in a new file rather than `test_gui_playwright.py` (they need their own server per test).
- **Task 5 gate**: full GUI suite 347 passed, 4 skipped (the two no-nicegui cases in `test_gui_require_deps.py`, ×2); pre-flight rc 0; `test_doors` 11/11. Suite, first run: 1 failed (`ThemeStoreLayering`, caused by the new sandbox; fixed 7c39bcad by unsetting the variable in that default-path test). Ruling: only the suite was re-run, since that test file was the one change. Re-run at load 68 / 6 workers: 4930 passed, 174 skipped, 5 failed (broker restart, auto-continue watchdog, broker paid, 2× swap preflight). All 5 pass serially (5 passed, 70 s), and their files match origin/main byte for byte, so they are load flakes in main's tests. The real theme store was untouched in every run. An earlier GUI run under load had 2 `/remote` 240 s timeouts; both passed alone and in the clean GUI run.
- **Final review** (nvidia-qwen4-35b/alibaba, a third family after M1/M2's google): NONE on the real diff (`/tmp/ng-final.diff`, 64d5b6d0..3195f99f, bin/ + tests/). Calibration re-run with a planted blocking `count_orphans` on the event loop: caught as Important (Review Focus 2), so the NONE counts. Its side claim ("`test_home_renders_before_the_count_returns` passes even with the plant") was REJECTED by a drill: with the plant landed, that test FAILS with `'found' in '… (3 found)'`; restored and cmp-verified. Environment note: the machine rebooted ~02:00 and macOS purged `~/Library/Caches/ms-playwright` (disk 96 % full, 75 GiB free); reinstalled with `.venv/bin/python -m playwright install chromium-headless-shell`.
