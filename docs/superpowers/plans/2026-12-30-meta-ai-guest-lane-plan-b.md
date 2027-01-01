# meta.ai guest lane (experimental, opt-in), Plan B Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:executing-plans (native execution, standing user decision 2026-11-05): one driving session runs every task, followed by one whole-branch review. A GLM or Mistral Large executor skips every Skill load (they stall on it) and follows these steps directly. Steps use checkbox (`- [ ]`) syntax.

**Status:** completed (0.105.62; smoke blocked by meta.ai's bot challenge — headless AND headed, 2/2 live requests spent, no answer; lane ships smoke_tested false; release via the coordinator queue, tag v0.105.62)

> **Lasting Plans:** when every task below is done, set the Status line to `completed` (shipped version, release commit, tag) as the closing step. For a plan tracked in this repo, that is an in-file edit committed with the release; `lasting-plans complete` only manages its own plan store.

**Goal:** An experimental, opt-in dispatch lane that sends one stateless QC prompt to logged-out meta.ai in a throwaway Chrome instance, and never carries or disturbs the user's Meta, Instagram or Facebook identity.

**Architecture:** A new dispatch kind `browser`, a separate program like `kind: cli` (`bin/agy-dispatch.py`): `bin/meta-ai-dispatch.py` writes `<outdir>/output.txt`. Pure logic lives in `bin/meta_ai_lane.py`: the guard, the rate state, the selector table and answer extraction, testable with a fake page. The opt-in follows `bin/paid_lane_policy.py`: a csl `local_registry` key, a CLI with `--yes`, and a `ConfirmPanel` warning in the API Keys menu. Playwright for Python lives in its own venv, created like `install/setup-session-picker.sh` creates `picker-venv`, and drives the INSTALLED Google Chrome (`channel="chrome"`). No browser download.

**Tech Stack:** Python 3, Playwright for Python (opt-in venv only), Textual (csl), pytest + xdist (pipx).

**Spec:** `docs/superpowers/specs/2026-12-21-muse-and-google-login-lanes-design.md` §4, plus its "Constraints › meta.ai guest" and anti-goals. Approved 2026-12-21; the rate rule was amended and confirmed by the user the same night. Plan A, which built lanes 1–3, is `docs/superpowers/plans/2026-12-21-muse-google-lanes-plan-a.md` (shipped in 0.104.4).

**Playbooks applied:**
- `~/.claude/plans/_PLAYBOOKS/Playbook-milestone-qc-offload-test-proof.md`: mandatory; the QC milestones below.
- `~/.claude/plans/_PLAYBOOKS/Playbook-portable-repos.md`: the new venv path resolves from env or the default, never a hard-coded checkout path (Task 1).
- `Workflow — Feature Branches, Git Checkpoints, and Safe Work Preservation.md`: worktree, staging by path.
- Found with `ls ~/.claude/plans/_PLAYBOOKS/` plus a header grep for browser|playwright|lane|dispatch|opt-in|consent|milestone|qc|plan|venv|install (2026-12-30).

**Routing:** Tasks 1–6 are `free:session` (headless or handover free session; each task is self-contained and checkable against its tests). Task 7 (release) is `cloud:` because it needs the user's go-ahead in the driving session. No local-model executor, because none is needed.

## Global Constraints (verbatim user decisions, 2026-12-21)

- **Opt-in and experimental:** OFF by default. Turning it on shows the warning first, and the user confirms with a selectable Yes/No (Escape = No).
- **Never the user's identity:** every run starts a NEW Chrome instance with an empty context: no `user_data_dir`, no `connect_over_cdp` to the user's Chrome. It closes afterwards. It never disturbs a remembered login in the user's own profile.
- **Guard, fail closed, before EVERY send:** refuse (non-zero exit, reason named) if the context holds an account-session cookie (`c_user`, `xs` for facebook.com; `sessionid`, `ds_user_id` for instagram.com; plus meta.ai's own login cookie once learned), or the page does not show "Log in".
- **Rate (user-confirmed):** one instance at a time machine-wide (lock); at least **30 s** from one send to the next; a runaway guard of **100 sends/day**. Meta's own limit is the real ceiling.
- **Stop rules:** a captcha, challenge page, login wall, HTTP 429 or unexpected page means `DispatchFailed`, and the lane is unavailable for the rest of the day. No retrying around a block.
- **No human imitation or detection evasion:** no randomized timing, fake mouse movement, `navigator.webdriver` patching, stealth plugins, captcha solving, proxies or fingerprint changes. Waiting for real page readiness is correct engineering and is required.
- **Ladder:** the entry `meta-ai-guest` is the LAST FREE lane: in `order[]` it goes directly ABOVE `extensa-qwen4-35b`, which must stay the very last entry (`tests/test_extensa_lane.py::test_dispatch_entry_is_last_and_opt_in`, a rule re-confirmed on 2026-12-30, when appending a lane after extensa broke main). Paid entries listed above it are moved after every free lane by the paid gate, so meta.ai still runs only when every other free lane is out. `experimental: true`, `family: meta`, `paid: false`. Dispatch only, never sessions.
- Work only in the worktree `~/ClaudeWorkspace/.wt/fa-meta-ai-guest` (branch `feat/meta-ai-guest-lane`). The canonical checkout stays on `main`. Stage by path. Every new script has `--help`; a set-but-invalid override aborts naming it.

## Review Focus

1. **The user is logged in to meta.ai/Instagram in their own Chrome.** Expected: the lane still runs logged out, in its own instance. Pinned by Task 2 `test_launch_never_uses_user_profile` and Task 3 `test_guard_refuses_account_cookie`.
2. **Two sessions dispatch at once.** Expected: the second waits for the lock up to its timeout, or skips with a reason; never two Chromes. Pinned by Task 3 `test_machine_lock_two_processes`.
3. **meta.ai shows a challenge or changed layout.** Expected: `DispatchFailed` naming it, and the lane blocked for the day, not a hang or a wrong answer. Pinned by Task 3 `test_unexpected_page_blocks_for_today`.
4. **Chrome is not installed, or the venv is missing.** Expected: `availability()` says so, and the ladder moves on. Pinned by Task 4 `test_availability_reasons`.
5. **A code prompt with newlines.** Expected: delivered via the `.txt` attachment with its newlines intact; if attaching fails, flattened, with the receipt saying which happened. Pinned by Task 3 `test_prompt_delivery_records_mode`.

## Standing rules

1. **Highest granted boundary: local commits on `feat/meta-ai-guest-lane`.** Push, merge, tag and release only after the user answers the Task 7 question.
2. **Live meta.ai requests: at most 2 in the whole run** (the Task 5 smoke and M4). Every test uses the fake page (`tests/fixtures/meta_ai_fake.py`).
3. Tests never touch live state: a tmp `FREE_AGENTS_CONFIG_DIR`, `FA_STATE_DIR` and `FA_META_AI_VENV`.
4. Receipts quote the command, the expected observation and the exit status. "Not tested" is said as such.

## Facts and their status

| Fact | Status |
|---|---|
| Logged-out meta.ai answers; input is a single-line `input[placeholder^="Ask Meta AI"]`; "Add attachment", "Log in" and "Show thinking" exist; cookie banner has "Decline optional cookies" | confirmed live 2026-12-21 (one request) |
| A fresh context gets only an `rd_challenge` cookie | confirmed live 2026-12-21 |
| `cli` kind branches: `availability()` and `dispatch_entry()` in `bin/free-agent-tool.py`; `bin/paid_lane_policy.py` (key `paid_fallback_models`, `consent_text()`, `save_local_registry`); `ConfirmPanel` in `bin/session_picker.py` | confirmed live on main 0.105.53; branch merged with main 0.105.58 on 2026-12-31 (re-check line positions) |
| Picker venv convention: `install/setup-session-picker.sh`, default `~/.local/share/free-agents/picker-venv` | confirmed live 2026-12-30 |
| meta.ai's own logged-in cookie name; the answer container selector; whether headless Chrome gets blocked; how the attachment upload behaves | unknown to inspect (Task 5) |

## Authority matrix

| Operation | Authority |
|---|---|
| Edit + commit in the worktree; tests with the fake page; create the venv under a tmp `FA_META_AI_VENV` | allowed now |
| Create the real venv (`~/.local/share/free-agents/meta-ai-venv`) and pip-install Playwright | allowed in Task 5 only |
| Live meta.ai request | allowed within the 2-request budget |
| Push, merge, tag, release, refresh the installed plugin, turn the opt-in ON in the user's live settings | **needs separate user permission**: ask at Task 7, then STOP |
| Any `user_data_dir`/`connect_over_cdp`; logging in to meta.ai; any human-imitation or evasion code; running more than one Chrome; a live request in a test | **prohibited** |

## Phase 0: preflight (read-only)

- [ ] Write three sentences linking Task 1 to the outcome: an opted-in user's dispatch, with every other lane failing, gets an answer from logged-out meta.ai, and nothing touches their own Chrome profile.
- [ ] Worktree status is clean, on the right branch; the canonical checkout is on `main` and clean (re-check at every task end).
- [ ] `git fetch origin && git log --oneline HEAD..origin/main | wc -l`. If main moved, merge it in (never rebase a pushed branch).
- [ ] Baseline: run `~/.local/pipx/venvs/pytest/bin/pytest -n auto` and record the red set as inherited.
- [ ] `ls "/Applications/Google Chrome.app"` (absent: Task 5 pauses, Tasks 1–4 continue on the fake). Note `python3 --version` for the venv.
- [ ] Live-state fingerprint: `shasum` of the session-menu settings file. Unchanged after every task.

## 🚫 Do-not list

- **D1 DON'T** pass `user_data_dir`, use `launch_persistent_context`, or `connect_over_cdp`. **INSTEAD** `chromium.launch(channel="chrome")` + `browser.new_context()`. **DETECT** `test_launch_never_uses_user_profile`, plus `command grep -nE 'user_data_dir|persistent_context|connect_over_cdp' bin/meta*` = 0. **AT** Tasks 2, 3.
- **D2 DON'T** add random delays, mouse paths, stealth, a `webdriver` patch or captcha handling. **INSTEAD** wait for real readiness (input enabled and focused, banner handled). **DETECT** `command grep -niE 'random|stealth|webdriver|captcha.solv|mouse\.move' bin/meta*` = 0. **AT** Tasks 2, 3.
- **D3 DON'T** retry or reload after a block. **INSTEAD** set the blocked-for-today flag and raise. **DETECT** `test_unexpected_page_blocks_for_today` (a second dispatch is skipped). **AT** Task 3.
- **D4 DON'T** fill or send before the guard passes. **INSTEAD** call `guard()` inside `send()`, the only send path. **DETECT** a fake page records call order, and the test asserts guard precedes every fill. **AT** Task 3.
- **D5 DON'T** make a live meta.ai request from any test. **INSTEAD** use the fake page. **DETECT** the fake asserts no real `playwright` import in tests (`sys.modules`). **AT** Tasks 2–4.
- **D6 DON'T** write the user's live settings or state in tests. **INSTEAD** use tmp dirs. **DETECT** the Phase 0 fingerprint is unchanged. **AT** Tasks 1, 4, 6.

**Plan-level false success:** green with the fake page, but real meta.ai never answers (a selector drifted, or headless is blocked). **Ruled out by** the Task 5 live smoke and M4, both through the default entry point.

---

### Task 1: the opt-in policy and the browser venv (`free:session`)

> 🚫 **D6** tmp `FREE_AGENTS_CONFIG_DIR` and `FA_META_AI_VENV` in every test.

**Files:**
- Create: `bin/meta_ai_policy.py`, `install/setup-meta-ai-browser.sh`
- Test: `tests/test_meta_ai_policy.py`

**Interfaces:**
- Produces:
  - `OPT_IN_KEY = "meta_ai_guest"`; `enabled(env) -> bool` (unreadable settings = OFF); `set_enabled(env, on: bool) -> str | None` via `session_menu_state.save_local_registry`.
  - `warning_text() -> str` (exact copy below).
  - `venv_dir(env) -> Path`: `FA_META_AI_VENV`, else `~/.local/share/free-agents/meta-ai-venv`. A set-but-missing parent aborts naming the variable.
  - `venv_python(env) -> Path | None`
  - CLI `meta_ai_policy.py show | set {0,1} [--yes] | install`. `set 1` prints the warning and refuses without `--yes`; `install` runs the setup script.
- `install/setup-meta-ai-browser.sh` mirrors `install/setup-session-picker.sh`. It creates the venv and `pip install playwright` into it; **no** `playwright install` (the installed Chrome is used). `--help`; bash 3.2-compatible.
- Warning text (exact):

  ```
  Turn on the meta.ai guest lane? (EXPERIMENTAL)

  When every other free lane is blocked, free-agents may send one QC prompt at a time to meta.ai,
  logged out, in a separate throwaway Chrome window. It never uses your Chrome profile or your
  Meta, Instagram or Facebook login.

  Be aware: automated use of meta.ai is against Meta's terms. Logged out is not anonymous: the
  requests come from your IP address and this Mac. Keep it to occasional QC.
  Limits: one request at a time, at least 30 s apart, at most 100 a day; it stops for the day at
  any captcha, challenge or rate limit.

  Turn it on?   [ No ]  [ Yes, turn on the meta.ai guest lane ]
  ```

- [ ] **Step 1:** Write failing tests: `test_default_off`, `test_set_requires_yes`, `test_set_and_show_roundtrip_tmp_config`, `test_venv_override_invalid_aborts`, `test_setup_script_help_runs_nothing`, `test_warning_text_mentions_terms_ip_and_limits` (asserts `30 s`, `100 a day`, `terms`, `IP address`).
- [ ] **Step 2:** Run `~/.local/pipx/venvs/pytest/bin/pytest tests/test_meta_ai_policy.py -v`. Expected: FAIL.
- [ ] **Step 3:** Implement. **Step 4:** Run. Expected: PASS.
- [ ] **Step 5:** Commit with `feat(meta-ai): opt-in policy + browser venv setup (off by default)`.

### Task 2: the browser driver behind a seam (`free:session`)

> 🚫 **D1** no user profile, ever. **D2** no imitation. **D5** fake page only.

**Files:**
- Create: `bin/meta_ai_lane.py` (driver half), `tests/fixtures/meta_ai_fake.py`
- Test: `tests/test_meta_ai_driver.py`

**Interfaces:**
- Produces:
  - `SELECTORS: dict[str, str]`: `input`, `send`, `attach`, `login_button`, `cookie_decline`, `answer`, `thinking_toggle`. Data, so a site change is a one-line fix.
  - `open_page(launch) -> Session`, where `launch` is injectable (default: Playwright `chromium.launch(channel="chrome", headless=<FA_META_AI_HEADED != "1">)` then `new_context()` then `new_page()`). `Session.close()` closes the context and the browser.
  - `wait_ready(page, timeout_s=30) -> None`: banner handled ("Decline optional cookies"), input present, enabled and focused. Otherwise raises `Unexpected("page not ready: <what>")`.
- [ ] **Step 1:** Write failing tests with the fake:
  - `test_launch_never_uses_user_profile`: the recorded launch kwargs contain no `user_data_dir`, and the method was `launch`, not `launch_persistent_context` or `connect_over_cdp`.
  - `test_close_always_runs` (also on an exception).
  - `test_cookie_banner_declined_once`
  - `test_not_ready_raises_unexpected`
  - `test_headed_override_invalid_aborts` (`FA_META_AI_HEADED=yes`).
- [ ] **Step 2:** Run. Expected: FAIL. **Step 3:** Implement. **Step 4:** Run. Expected: PASS.
- [ ] **Step 5:** Commit with `feat(meta-ai): isolated Chrome driver behind a test seam`.

### Task 3: guard, rate state, lock, send and answer (`free:session`) — core contract

> 🚫 **D3** no retry after a block. **D4** guard before every fill. **D2** no imitation.

**Files:**
- Modify: `bin/meta_ai_lane.py` (logic half)
- Test: `tests/test_meta_ai_lane.py`

**Interfaces:**
- Produces:
  - `ACCOUNT_COOKIES = {"c_user", "xs", "sessionid", "ds_user_id"}`
  - `guard(session) -> None`: raises `GuardRefused(reason)` on an account cookie (names only, never values) or a missing "Log in".
  - `rate_gate(state_dir, now) -> str`: `''` or the reason (`"meta.ai blocked for today (<why>)"`, `"meta.ai daily guard reached (100)"`, `"meta.ai spacing: Ns left"`).
  - `record_send(state_dir, now)`; `block_today(state_dir, why)`. State lives in `$FA_STATE_DIR/meta-ai.json` with an `fcntl` lock (the `bin/quota_ledger.py` pattern). The day boundary is local midnight.
  - `machine_lock(state_dir, timeout_s) -> ContextManager` (`fcntl` on `$FA_STATE_DIR/meta-ai.lock`).
  - `send(session, prompt) -> Delivery` (`"attachment"` or `"flattened"`): `guard` → attach the `.txt` (fall back to flattened) → press Enter.
  - `read_answer(page, timeout_s=120) -> str`: newest assistant message, stable for 3 polls, excluding the thinking content.
  - Raises `Unexpected` on a challenge or captcha text, a login wall, a 429, or a missing selector.
- [ ] **Step 1:** Write failing tests:
  - `test_guard_refuses_account_cookie` (each of the four names) and `test_guard_refuses_without_login_button`
  - `test_guard_runs_before_every_fill` (call order)
  - `test_rate_spacing_30s`, `test_daily_guard_100`
  - `test_unexpected_page_blocks_for_today` (a second call is refused by `rate_gate`)
  - `test_machine_lock_two_processes` (a subprocess holds the lock; the second times out)
  - `test_prompt_delivery_records_mode`
  - `test_answer_excludes_thinking`
  - `test_no_cookie_values_in_messages`
- [ ] **Step 2:** Run. Expected: FAIL. **Step 3:** Implement. **Step 4:** Run. Expected: PASS.
- [ ] **Step 5:** Mutation-check, one site per run: drop the `guard()` call in `send` → `test_guard_runs_before_every_fill` RED; change 30 → 0 → `test_rate_spacing_30s` RED; skip `block_today` → `test_unexpected_page_blocks_for_today` RED. Restore and `cmp` each. **Step 6:** Commit.

### Task 4: the `browser` dispatch kind (`free:session`)

> 🚫 **D5** stub the dispatch program in dispatcher tests. **D6** tmp state and settings.

**Files:**
- Create: `bin/meta-ai-dispatch.py`
- Modify: `bin/free-agent-tool.py` (`availability()` and `dispatch_entry()`: a `browser` branch beside the `cli` one), `config/dispatch-preferences.json` (insert the entry textually, directly above `extensa-qwen4-35b`, which stays last)
- Test: `tests/test_meta_ai_dispatch.py`, `tests/test_free_agent_tool_browser_kind.py`

**Interfaces:**
- CLI `meta-ai-dispatch.py --prompt-file F --outdir D [--timeout S]`. It runs on `venv_python()`; the dispatcher calls it with that interpreter. Exit 0 = `output.txt` written; 3 = unavailable (not opted in, no venv, no Chrome, guard refused); 4 = rate gate; 5 = failed (`Unexpected` → also blocks for today). The stderr verdict line starts with `✖ META-AI`.
- `availability()` `browser` reasons: `"meta.ai guest lane is off (csl → API Keys)"`, `"meta.ai browser venv missing (meta_ai_policy.py install)"`, `"Google Chrome not installed"`, plus the `rate_gate` reasons.
- `dispatch_entry()` branch: same shape as the `cli` branch (scratch dir via a context manager, the env passed explicitly, the `✖ META-AI` verdict into `DispatchFailed`).
- Entry: `{"id": "meta-ai-guest", "kind": "browser", "display": "Meta AI (meta.ai guest, experimental)", "family": "meta", "experimental": true, "paid": false, "smoke_tested": false, "timeout": 240, "roles": ["validator"], "note": "logged-out meta.ai in a throwaway Chrome; opt-in; 30 s spacing, 100/day"}`.
- [ ] **Step 1:** Write failing tests:
  - `test_availability_reasons` (each)
  - `test_entry_is_last_free_lane_above_extensa`: `meta-ai-guest` sits directly above `extensa-qwen4-35b`, and extensa is still `order[-1]`; `tests/test_extensa_lane.py` stays green
  - `test_off_by_default_never_dispatched` (every other lane fails, opt-in OFF → no `meta-ai-guest` attempt)
  - `test_on_dispatches_last`
  - `test_dispatch_program_exit_codes` (fake page via an injected launcher env hook, `FA_META_AI_FAKE=<fixture path>`, honoured only when the path exists; an invalid value aborts)
  - `test_help_runs_nothing`
- [ ] **Step 2–4:** Fail, implement, pass.
- [ ] **Step 5:** Commit with `feat(dispatch): experimental browser lane for logged-out meta.ai (last, opt-in)`.

### Task 5: the live smoke (`free:session`; real Chrome, 1 of 2 live requests)

> 🚫 **D1** check the launch with `ps -o pid,comm` that a NEW Chrome process started. **D2** no imitation.

- [ ] **Step 1:** `bin/meta_ai_policy.py install` (the real venv). Receipt: `meta-ai-venv/bin/python -c "import playwright"` exit 0.
- [ ] **Step 2:** With a tmp `FREE_AGENTS_CONFIG_DIR` where the opt-in is ON: `bin/meta-ai-dispatch.py --prompt-file <planted-bug prompt> --outdir <tmp>`. The prompt, verbatim: the Plan A Task 2 planted-bug prompt, as a two-line `def tail_lines` with real newlines.
  - Expected: exit 0; the answer mentions `n == 0` or `-0`; the receipt says whether delivery was by attachment or flattened, and whether headless worked.
  - If headless is blocked: set the default to headed in `open_page`, record why, and rerun (that rerun is the 2nd and last live request).
- [ ] **Step 3:** Fill in the unknowns from the live page:
  - the `answer` selector;
  - meta.ai's logged-in cookie name: **only if visible without logging in** (never log in to learn it). Otherwise leave it out and note it.
  - Set `smoke_tested: true`, quoting the answer in the commit.
- [ ] **Step 4:** Commit with `feat(meta-ai): live smoke OK — <delivery>, <headless|headed>`.

### Task 6: the opt-in row in csl (`free:session`)

> 🚫 **D6** pilot tests on a tmp `FREE_AGENTS_CONFIG_DIR`.

**Files:**
- Modify: `bin/session_picker_model.py` (`APIKeysScreen.actions()`: a row beside "Allow paid models as fallback"), `bin/session_picker.py` (`ConfirmPanel` with `warning_text()`; after Yes, run `meta_ai_policy.py install` through the existing suspend/run path when the venv is missing)
- Test: `tests/test_meta_ai_optin_pilot.py`
- Row label (exact): `🧪 meta.ai guest lane (EXPERIMENTAL, no login): OFF|ON`
- [ ] **Step 1:** Write failing pilot tests that assert the rendered text:
  - `test_row_present_and_off`
  - `test_on_shows_warning_first`
  - `test_escape_keeps_off`
  - `test_yes_saves_on_and_offers_install`
  - `test_off_needs_no_warning`
- [ ] **Step 2–4:** Fail, implement, pass. Take screenshots of the row and the warning (playbook rule 5) and look at them.
- [ ] **Step 5:** Commit with `feat(keys): meta.ai guest opt-in row with its warning`.

### Task 7: release (`cloud: the release needs the user's go-ahead in the driving session`)

- [ ] **Step 1:** Merge `origin/main` (never rebase), run the full suite (`-n auto`). Split every red: rerun it serially on the branch AND on a clean `origin/main` worktree. Reds on both are inherited (report them to the coordinator); reds that pass serially are load flakes; only branch-only reds are yours to fix. The release notes go under `## [Unreleased]` in CHANGELOG.md.
- [ ] **Step 2:** Set this plan's Status to `completed` (version filled in at Step 5).
- [ ] **Step 3: Human gate. Ask ONE question as plain text in the session (never AskUserQuestion: its timeout never fires in a focused window), then STOP until the user answers:**
  > "Plan B is complete: suite <N passed / inherited reds>, M1–M4 receipts above, live smoke <quote>. Ship the experimental meta.ai guest lane (off by default) in the next free-agents release?" Options: **Ship it** / **Push the branch only** / **Not yet**.
- [ ] **Step 4: Release queue (one ship at a time, machine-wide).** Only on "Ship it": push the branch. Then message the session "Coordinating concurrent free-agents release sessions" (ToolSearch `select:ListAgents,SendMessage`, use the name ListAgents shows). Give it the branch, tip, receipts and the user's verbatim answer, and ask for a slot. Wait for its "go" with the version number. **Never run rtc-ship without that go.**
- [ ] **Step 5:** On the go, follow its exact steps (the 0.105.58 sequence, 2026-12-31):
  - merge the then-current `origin/main` (CHANGELOG: yours above theirs, 0 of main's lines removed, `LC_ALL=C` for git output);
  - rerun the targeted tests;
  - push;
  - `rtc-ship.sh --bump-versions <worktree> <version> "<title>"`, then move your notes from `[Unreleased]` under the new heading, replacing the placeholder;
  - `python3 scripts/build-portable.py --check`; commit by path; push;
  - from OUTSIDE the worktree (the session cwd is the canonical checkout), run `rtc-ship.sh <worktree> <version> "<title>"` in the background, with a `✖|^EXIT:` watcher and a 10-minute silence watcher;
  - report EXIT to the coordinator.
- [ ] **Step 6: Verify.** The tag is on origin; the installed copy is the new version.
  - M4: one pinned dispatch (`"lanes": ["meta-ai-guest"]`) through the installed copy, with the opt-in ON only in a tmp `FREE_AGENTS_CONFIG_DIR` (it is the 2nd live request; skip it and say so if Task 5 already used both).
  - Never turn the opt-in on in the user's live settings.

## Quality-control milestones

Standing rule, verbatim: *"At each milestone, run /offload (free-agents:offload) — a stateless dispatch to an out-of-family reviewer — with the brief below. Treat its findings as hypotheses: run every proposed mutation; fix or rebut each finding with evidence. Do not start the next task with an open finding."* Use the playbook's brief; attach the task text, tests, fixtures and implementation; `avoid_family` = the executor's family and `meta`.

| Milestone | After | Requirements under review |
|---|---|---|
| M1 | Task 3 | no user profile; guard before every fill; account-cookie refusal; 30 s / 100 / lock; block for the day; no cookie values in messages |
| M2 | Task 4 | off by default never dispatched; last free lane (directly above extensa, which stays last); availability reasons; exit-code mapping; reached from `run()` |
| M3 | Task 6 | warning before saving; Escape = OFF; rendered copy matches the spec |
| M4 | Task 7 | installed copy, default path, live answer; no Chrome left running; the user's settings unchanged |

## Final delivery questions

1. What shipped, and in which version? Is anything only planned?
2. Which receipts ran? How many live meta.ai requests were made (≤ 2), with their answers quoted?
3. Is user state preserved (settings fingerprint, no opt-in turned on live, no Chrome profile touched)?
4. Did the run stop at the Task 7 question, with the answer quoted?
5. Did every DETECT for D1–D6 run, and did any fire?
6. Who did each task, and which model and family reviewed each milestone?
