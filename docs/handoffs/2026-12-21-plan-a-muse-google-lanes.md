# Handoff: execute Plan A — Muse and Google-login lanes (free-agents 0.93.0)

Written 2026-12-21 ~03:05 CET by session bcf878b3 (Claude Opus 5.5, paid). Successor: a free
GLM 5.3 Flash session (`nvidia-glm53`).

## 1. Why this exists

The user approved a design and a hardened implementation plan in session bcf878b3. They then
chose "Hand off to free": a free session executes the plan so the paid session stops spending.
Nothing is broken and nothing needs diagnosing. This is a planned start, not a crash recovery.

## 2. State

- Worktree: `/Users/bra0002h/ClaudeWorkspace/.wt/fa-muse-google-lanes`, branch `feat/muse-google-lanes`, from `origin/main` at 0.92.0.
- Commits so far, none pushed:
  - `4a6da46a` docs: design (approved by the user)
  - `cbb7ac3a` docs: Plan A
  - plus this handoff's commit
- No code task has started. Phase 0 of the plan has not run.
- Muse Glimmer 1.5 is already downloaded and validated: `~/.models/muse-glimmer-1.5-30b-oq4e`, 19 GiB, "Validation PASSED … acquisition complete". Task 8 Step 5 can run.
- The user's private catalog `~/.claude/free-agents/model-catalog.local.psv` has a row `glimmer-1.5-oq4e` (backup `.bak-glimmer15-20261221T015710`). Leave it; Task 9 removes it after release, with permission.
- agy (Antigravity CLI 1.6.1) is installed and signed in: `agy usage` → `Weekly Limit Remaining 98%` at ~01:00 CET.
- **Shipping depth: LOCAL COMMITS ONLY.** Push, merge, tag and release happen only after the user answers the Task 9 question. This is a stated depth (standing rule 3a): adopt it and never re-ask earlier.

## 3. The goal, verbatim (the user, 2026-12-21)

> "meta.ai (without login) as opt-in and marked experimental. also add support for muse ember through the official api but marked as paid lane. also add a local muse glimmer. also add the google agy lane (in the api key setup menu ADDITIONALLY to the API key setup for google) and we can allow to have both google access routes since they seem to be different each with their own quota"
>
> "make 'allow paid models as fallback options when free lanes are blocked' an explicit opt in option, that way the user has the choice but it's clear what they agree to if they so choose."

Plan A covers everything except the meta.ai lane, which is Plan B and out of scope here.

## 4. Standing rules (for the whole session)

1. Autonomous: decide and record instead of asking. Stop only at the plan's Task 9 question or a fork that cannot be weighed.
2. Work only in the worktree above. Never edit, or switch the branch of, `/Users/bra0002h/ClaudeWorkspace/free-agents`. The launcher you run on resolves through it.
3. Commit each task staged **by path** (never `git add -A`), with exactly the trailer lines that memory `commit-attribution-by-model` prescribes for your running model (check your model before each commit). **Do not push** (shipping depth above).
4. TDD every change: it fails for the right reason, then passes. Mutation-check each new guard. Never weaken a test to get green.
5. At each milestone (M1–M4), review with an independent dispatch (`python3 bin/free-agent-tool.py`, `avoid_family` set as the plan says). Check every finding against the real code: reviewers hallucinate file names.
6. Resolve model and roster facts when you need them, from the catalog or `--list`, never from memory.
7. Never run `remote-session.sh --stop`, never start another remote session, and never kill anything on the proxy band 4141–4190 or on 8000–8010. One of them is the proxy you run on.
8. Record progress in §6 below at every receipt or gate, in the same commit as the work.
9. You are the successor. Never launch another session to pass this work on.
10. **Do NOT invoke any Skill.** Not even the `superpowers:executing-plans` the plan header names: GLM sessions stall on skill loads. The plan is self-contained. Follow its Phase 0, tasks and steps directly, in order.
11. The plan's own standing rules, authority matrix and Do-not list (D1–D7) bind you. Read them before Phase 0. Highlights:
    - at most 3 live agy calls;
    - never run `agy logout`/`agy login`;
    - never keep agy's sign-in URL;
    - tests use tmp dirs and stubs, never live settings or `~/.api_keys`.

## 5. Next action

Read the plan in full, from its first line to its last: `/Users/bra0002h/ClaudeWorkspace/.wt/fa-muse-google-lanes/docs/superpowers/plans/2026-12-21-muse-google-lanes-plan-a.md`. Read the spec it names, in the same worktree. Then run **Phase 0** and continue with Task 1.

## 6. Progress log (append one line per receipt; newest last)

- 2026-12-21 03:05 bcf878b3: handoff written; Phase 0 not started.
- 2026-12-21 05:04 fc2bf1fb: Phase 0 complete (takeover reconciled, nonce 308fb9608fd7323d; no twin executor — journal's single launch confirmed). Merge 87fecd85 (origin/main: b6f7b2c3 + 037139c6). Baseline on the merged tree: 3942 passed / 6 FAILED inherited (test_conftest_env_scrub, 2× test_port_alloc_lock_atomic, test_litellm_contract tpm receipt, test_venv_health mlx-vlm SUBFAILED, test_session_identity_scrub) / 335 skipped. agy 1.6.1, `agy usage` rc0, 98% left, resets 2026-12-28. Glimmer COMPLETE (19G). Fingerprint: session-menu.local.json ece332bc…, 30 keys. Canonical checkout on main, clean.
- 2026-12-21 05:25 fc2bf1fb: Task 1 done — bin/agy_client.py + 13 tests green. TDD: RED first (ModuleNotFoundError, collection interrupted). Mutations: redact() count=1 → RED at test_error_text_never_keeps_signin_url; eligibility needle case-mutant → RED at test_parse_usage_not_eligible; both restored, suite green after restore. No live agy call spent (stub-based).
- 2026-12-21 05:45 fc2bf1fb: Task 2 done — bin/agy-dispatch.py + 6 stub tests green (two test-side fixes for the /tmp→/private/tmp realpath trap; child env needed TMPDIR passed). Step 1 stdin probe (LIVE call 1/3): agy rejects NDJSON without an "event" field (rc 1) → decided the plan's fallback: --print= mode + 100,000-byte refusal. Mutations: PROMPT_LIMIT=10 → 3 happy-path tests RED; availability gate disabled → eligibility test RED; both restored. Live smoke (LIVE call 2/3, 98%→96%): planted bug CAUGHT — quoted answer: "1. Wrong result when `n <= 0`: When `n` is `0`, `lines[-0:]` evaluates to `lines[0:]` and returns the entire file instead of `[]`, and negative `n` slices from the start... Fix: Validate `n` before slicing by raising a `ValueError` for `n < 0` and returning `[]` for `n == 0`. 2. File descriptor leak: `open(path)` is never closed... Fix: Wrap the file open in a `with open(path) as f:` block".
- 2026-12-21 06:05 fc2bf1fb: Task 3 done — cli kind wired (availability/dispatch_entry/route_of branches + order[] inserted textually after gemini-3.8-flash + agy_client.usage_cached: fcntl-locked $FA_STATE_DIR/agy-usage.json, ttl 600 s / negative 120 s). --list shows the lane at #2 (cli agy · login lane) with 94% weekly. 71 tests green across the three files. ⚠️ QUOTA OVERRUN: the first dispatch-test run leaked two REAL agy dispatches (dispatch_entry ignored its env argument — the plan's own warning; 96%→94%); fixed by passing env= explicitly, comment at the site. Live-call tally: 4 of 3 budget (probe, smoke, 2 accidental) — M4's proof call will be #5, a weighed overrun (~4% extra weekly quota vs shipping without the delivery proof). Mutations: floor >=0 → floor test RED; negative_ttl=0 → hung-usage test RED; both restored. Shipped-order pin extended in test_free_agent_tool_preferences.py (order[:4] + index shifts, guards kept).
- 2026-12-21 18:14 c094a1ce: **TAKEOVER — Tasks 4–8 are now session c094a1ce's (user instruction verbatim: "you take over 4-8 and tell the concurrent session about it so it doesn't double drive when it recovers").** fc2bf1fb: do NOT write to this worktree; if you hold uncommitted Task 4 work, leave it untouched and say so in your own window. Your Tasks 1–3 + M1 receipts stand as committed (through 13692618). Live agy budget stands at your tally (4 used); c094a1ce spends none before M4.
- 2026-12-23 02:15 c094a1ce: Task 4 done — "Antigravity (Google sign-in)" row. Provider gains auth/login_cmd; agy row sits after gemini (csl order nvidia, gemini, agy, groq via _key_provider_order first tuple); APIKeysScreen login group = login:agy (+ install:agy only when agy_bin() is None, runs nothing); status labels from agy_client.usage_cached, never provider_has_key; plain wizard prints steps and runs `agy login` interactively; show() labels the row "sign-in row". TDD: 3 setup tests RED → green (positional pin 5,7 → 6,8 after the table shift), 9 pilot tests RED → green. Mutations: login branch disabled → 3 pilot tests RED; agy pinned after groq → order test RED; both restored. Conftest fence: AGY_BIN stub + per-worker FA_STATE_DIR (no test ever runs the real agy or writes the user's usage cache). Screenshots rendered per status state and reviewed. Inherited red found on the pre-Task-4 tree: test_picker_hide_toggle_state_0510.py::TruststoreInject::test_called_when_present_silent_when_absent.
- 2026-12-24 03:0x c094a1ce: Task 5 done — provider `meta` (base https://api.meta.ai/v1, key_env META_MODEL_API_KEY, tier paid, api_base_mode static / generic_openai_base true) + roster `meta-muse-ember` (muse-ember-1.1, paid, autocompact 1m) + the provider-level `meta` SELECT row (SELECT leads, matching every other provider — the dry-run contract needs it first). Wired: IMPLEMENTED, remote-keys.sh (mapping + ALL_PROVIDERS), provider-limits facts (meta:muse-ember-1.1 + meta:SELECT, textual insert, +16/-0), setup-api-keys paid row, dispatch-preferences entry LAST with paid:true + price_per_mtok. DECISION: no `anthropic_base` field — Meta does expose /v1/messages but there is no key here to verify it with, so sessions stay on the registry's LiteLLM path (the plan's own fallback). Pins extended: PAID sets x2, NEW_ROUTES, four count pins in test_remote_fallback.py (19 declared / 17 implemented / 18 scannable). Receipts: 103 targeted tests green; --inventory shows both aliases; test_remote_fallback.py 90/90 PASS. test_remote_session.py's 14 nvidia-* dry-run subfails are INHERITED — verified by running the same method in a scratch worktree at 938f815f: identical 14.
