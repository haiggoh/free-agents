# Muse and Google-login lanes, Plan A (agy, Muse Ember + paid opt-in, Glimmer 1.5) Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:executing-plans (native execution, standing user decision 2026-11-05): one driving session runs every task, followed by one whole-branch review. Steps use checkbox (`- [ ]`) syntax for tracking.

**Status:** completed (shipped in free-agents 0.104.4, release commit 382a1ca5, tag v0.104.4; closed out 2026-12-30)

> **Lasting Plans:** when every task below is done, set the Status line to `completed` by running `lasting-plans complete "docs/superpowers/plans/2026-12-21-muse-google-lanes-plan-a.md"` as the closing step.

**Goal:** Add three lanes to free-agents: a Google login lane that runs dispatches through Google's own `agy` CLI (beside the existing Gemini API-key lane); Muse Ember on Meta Model API as a paid lane behind an explicit paid-fallback opt-in; and Muse Glimmer 1.5 as a downloadable local model on oMLX.

**Architecture:** Each new dispatch kind is a separate program that writes `<outdir>/output.txt`, like `kind: remote` today. `bin/free-agent-tool.py` gains explicit `cli` branches in `availability()` and `dispatch_entry()`, plus one paid-lane gate in a new `bin/paid_lane_policy.py` (modelled on `bin/local_only_policy.py`). Key-menu rows come from the one table in `install/setup-api-keys.py`; a `login` auth kind is added there. Settings live in the session-menu `local_registry` section (`session_menu_state`).

**Tech Stack:** Python 3 (bin scripts, pytest + pytest-xdist via pipx), Textual (csl picker), bash 3.2-compatible shell, YAML registry with a generator.

**Spec:** `docs/superpowers/specs/2026-12-21-muse-and-google-login-lanes-design.md` (approved by the user 2026-12-21, commit 4a6da46a). Read it before any task.

**Playbooks applied:**
- `~/.claude/plans/_PLAYBOOKS/Playbook-milestone-qc-offload-test-proof.md`: mandatory; folded into the QC milestones, playbook rules 3, 5 and 6 in Tasks 4, 6 and 7.
- `Workflow — Feature Branches, Git Checkpoints, and Safe Work Preservation.md`: a worktree branch, staging by path, Phase 0's dirty check.
- Skipped: `~/.claude/plans/_PLAYBOOKS/Playbook-portable-repos.md`. The new scripts resolve paths from their own location the way neighbouring `bin/` scripts do, and introduce no checkout path.
- Found with `ls ~/.claude/plans/_PLAYBOOKS/` plus a header grep for provider|lane|dispatch|login|paid|catalog|milestone|qc|plan.

**Out of scope:** Lane 4 (meta.ai guest, experimental) is a separate Plan B, written after this one ships. This plan must not add a `browser` kind.

**Routing:** Tasks 1–8 are `free:session`: headless free sessions on the free remote lanes, each self-contained and checkable against its tests. Task 9 is `cloud:` because the release needs the user's go-ahead in the driving session. No step runs on a local model, because none needs one. Glimmer's smoke (Task 8) serves a local model; it does not use one as the executor.

## Global Constraints

- Work only in the worktree `~/ClaudeWorkspace/.wt/fa-muse-google-lanes` (branch `feat/muse-google-lanes`). The canonical checkout `~/ClaudeWorkspace/free-agents` stays on `main` and is never switched.
- Every new script supports `--help`, parses its arguments before doing anything, and exits non-zero with a usage line on an unknown flag.
- An explicit override that is set but invalid aborts with a message naming it. Example: `AGY_BIN` set to a missing file must not fall back to PATH.
- Never copy, read or print agy's OAuth credentials. The lane only runs the `agy` binary.
- **Never log, print or store the sign-in URL** that agy's eligibility error contains (`https://accounts.google.com/...plt=...`). Strip any `https://accounts.google.com/` URL from every message we keep.
- agy always runs from a fresh, empty temp directory with `--sandbox` and `--output-format json`. The prompt is attached with `=` (`--print=<prompt>`) when it goes on the command line.
- Shipped shell scripts stay bash 3.2-compatible. Stage by path, never `git add -A`.
- Registry changes go through `config/remote-registry.yaml` plus `bin/remote-registry-generate.py --write`. Never hand-edit the generated json/sh.
- Full-suite runs: `~/.local/pipx/venvs/pytest/bin/pytest -n auto` from the worktree root. Targeted runs are serial.
- Commits by a free-lane model carry that model's trailer from memory `commit-attribution-by-model`, below the Claude line.
- Copy that the user sees is fixed by the spec. Use its words for the consent text (Task 7) and status labels (Task 4).

## Review Focus

1. **agy's error contains a sign-in URL with a token.** Expected: no message we keep, log, print or put in an envelope ever contains it. Pinned by Task 1's `test_error_text_never_keeps_signin_url`.
2. **`agy usage` hangs** (network trouble). Expected: availability gives up within its timeout, reports the lane unavailable, and caches the negative briefly, so the ladder moves on. Pinned by Task 3's `test_hung_usage_times_out_and_skips`.
3. **The weekly meter is nearly empty, then resets.** Expected: below 10% the lane is skipped with a reason; after the reset, the next cache refresh makes it available again. Pinned by Task 3's `test_quota_floor_and_reset`.
4. **The "Paid providers (need credits)" display switch is ON but the paid-fallback opt-in is OFF.** Expected: Ember is never tried by fall-over. Pinned by Task 6's `test_display_switch_does_not_enable_paid_fallback`.
5. **Paid fallback is ON but no Meta key is saved.** Expected: Ember is skipped as "no key", and the dispatch reports the free lanes' failures, not a crash. Pinned by Task 6's `test_opt_in_without_key_skips_cleanly`.

## Standing rules (blunt, numbered)

1. **Highest granted boundary: local commits on `feat/muse-google-lanes`.** Nothing is pushed, merged, tagged or released without the user's answer to the Task 9 question.
2. One writer: the driving session. No parallel writers in the worktree. Milestone reviewers are stateless dispatches that cannot touch the disk.
3. Live agy calls spend the user's weekly quota (about 2% each). **At most 3 in the whole run:** Task 2 Step 1, Task 2 Step 5 and M4. `agy usage` and `agy models` are free reads and may run when needed.
4. Tests never touch live state: `FREE_AGENTS_CONFIG_DIR`, `FA_STATE_DIR`, `HOME`-derived paths and `AGY_BIN` point at tmp dirs and stubs.
5. A receipt quotes the command, the expected observation and the exit status. "Not tested" is said as such.
6. On an unexpected failure: stop that task, diagnose, fix, rerun, and show both runs.

## Facts and their status

| Fact | Status |
|---|---|
| agy JSON keys `conversation_id, status, response, duration_seconds, num_turns, usage`; answer in `response` | confirmed live 2026-12-21 |
| `agy usage` success line format; eligibility error text with sign-in URL | confirmed live 2026-12-21 |
| `agy models`: `gemini-helium-*`, `gemini-4-hydrogen-*` | confirmed live 2026-12-21 |
| One QC dispatch ≈ 2% of the weekly meter; 19,789 input tokens | dated observation, one sample |
| `availability()` / `dispatch_entry()` shape; version 0.92.0; `v0.92.0` the newest tag | confirmed live at plan time; re-check in Phase 0 |
| stdin delivery via `--input-format stream-json` | unknown to inspect (Task 2 Step 1) |
| agy's signed-out message text | unknown; never induce it (Task 1) |
| oMLX renders Glimmer 1.5's chat template | unknown to inspect (Task 8) |
| `_anthropic_base` takes Meta with no new code | unknown to inspect (Task 5) |
| User decisions: four lanes; Ember only when named or after opt-in; 30 s / 100 a day (Plan B) | decision 2026-12-21 |

## Authority matrix

| Operation | Authority |
|---|---|
| Edit + commit in the worktree; run tests; read `agy usage`/`agy models` | allowed now |
| Live agy dispatch | allowed within the 3-call budget (rule 3) |
| Serve Glimmer on oMLX | allowed after the download is COMPLETE, on an allocator-given port outside 4141-4190 and 8000-8010, stopping only that pid |
| Push the branch, merge to `main`, tag, the ship script `rtc-ship.sh` (on PATH via `~/.local/bin`, from the run-to-completion plugin), refresh the installed plugin, remove the private catalog row | **needs separate user permission**: ask at Task 9 (wording there), then STOP |
| `agy logout`/`agy login` run by the executor; reading agy's credential files; writing `~/.api_keys/*`; any request to Meta Model API; editing a plugin cache; force-push; moving a tag; stopping a process the executor didn't start | **prohibited** |

## Phase 0: preflight (read-only; no mutation before it's done)

- [x] Write three sentences linking Task 1 to the final outcome: an installed free-agents in which `free-agent-tool.py --list` shows the agy lane, and a pinned dispatch answers through it.
- [x] `git -C ~/ClaudeWorkspace/.wt/fa-muse-google-lanes status --porcelain` → empty; `rev-parse --abbrev-ref HEAD` → `feat/muse-google-lanes`.
- [x] `git -C ~/ClaudeWorkspace/free-agents rev-parse --abbrev-ref HEAD` → `main`, status clean. Record it; re-check it at every task end.
- [x] `git fetch origin && git log --oneline HEAD..origin/main | wc -l`. If main moved, merge `origin/main` into the branch (never rebase a pushed branch). → moved 2; merged as 87fecd85.
- [x] Baseline: run `~/.local/pipx/venvs/pytest/bin/pytest -n auto` and record the red set. Those reds are inherited; only new reds are this plan's. → 3942 passed / 6 inherited red / 335 skipped.
- [x] Tools: `agy --version`; `agy usage` exit 0 with its %; `~/.local/pipx/venvs/pytest/bin/pytest --version`. Missing agy pauses Tasks 2–4 (Task 1 runs on stubs). → agy 1.6.1, 98%, pytest 9.2.0.
- [x] Live-state fingerprint: `shasum` of the session-menu settings file and `ls ~/.api_keys | wc -l`. Re-check both after every task (Do-not D5). → ece332bc… / 30.
- [x] Glimmer download: is `~/.models/muse-glimmer-1.5-30b-oq4e` COMPLETE? It decides Task 8 Step 5. → COMPLETE (19G, .la-download-complete).

## Side effects (and how each is kept safe)

- **Live agy dispatch:** spends weekly quota. Capped by rule 3; every other test uses `tests/fixtures/agy-stub.sh`.
- **Glimmer serve:** spawns a process using ~20 GB of unified memory. Own port and pid; check `memory_pressure -Q` free % before starting; stop by pid.
- **Settings writes (Task 7):** tests only, in a tmp `FREE_AGENTS_CONFIG_DIR`.
- **Registry regeneration:** writes generated files. Review `git diff --stat` and commit only the expected files.
- **Release:** push/tag/release, gated by the Task 9 question.

## Delegated work

- **Who:** the driving session (resolved at Phase 0: this session or a free-lane successor launched by `free-session-handover`). There are no sub-delegates for code.
- **Reviewers:** milestone QC dispatches (`bin/free-agent-tool.py`, `avoid_family` set), stateless, with inputs via `"files"`.
- **Rejoin:** commits on the branch. A successor resumes from the last task whose receipt is in the branch log.
- **Checking:** a reviewer's finding is a hypothesis. Run its mutation; the receipt records RED/green per mutation.

## 🚫 Do-not list

- **D1 DON'T** run `agy logout`, `agy login`, or delete or read anything under `~/.gemini/antigravity-cli/`. **INSTEAD** stub agy via `AGY_BIN=tests/fixtures/agy-stub.sh`. **DETECT** `agy usage` still exits 0 at every task end. **AT** Tasks 1, 2, 4.
- **D2 DON'T** paste raw agy stderr or a usage error into a commit message, receipt, log or envelope. **INSTEAD** pass it through `agy_client.redact()`. **DETECT** `git log -p feat/muse-google-lanes | grep -c 'accounts.google.com'` → 0, and the Task 1 redaction test. **AT** Tasks 1, 2, 3.
- **D3 DON'T** edit files in, or switch the branch of, `~/ClaudeWorkspace/free-agents`. **INSTEAD** work in the worktree. **DETECT** the Phase 0 canonical check, re-run at every task end. **AT** Phase 0, every task.
- **D4 DON'T** set `smoke_tested: true` or write "works" without the live answer. **INSTEAD** quote the planted-bug answer in the commit. **DETECT** Task 3's commit message contains the quoted verdict. **AT** Tasks 2, 3.
- **D5 DON'T** let tests write the live settings file or `~/.api_keys`. **INSTEAD** use tmp dirs. **DETECT** the Phase 0 fingerprint is unchanged after each task. **AT** Tasks 4, 6, 7.
- **D6 DON'T** gate paid entries only on the normal route. **INSTEAD** gate where the plan is built. **DETECT** `test_off_never_reaches_paid` runs through `--background` and `--resume` too. **AT** Task 6.
- **D7 DON'T** start or stop servers on 4141-4190 or 8000-8010, or kill a pid you didn't start. **INSTEAD** use an allocator port and stop by your own pid. **DETECT** the receipt names the port and pid; `curl /health` on 4141 before and after is unchanged. **AT** Task 8.

**Plan-level false success:** every test is green, but the INSTALLED free-agents never routes through agy (stale cache copy, or the entry is skipped). **Ruled out by** M4: `--list` plus one pinned dispatch through the installed copy, with `model_used` = `google-agy-hydrogen` in the envelope.

## Reachability (shipped entry point → new state; line numbers as of 0.92.0)

At least one test per chain drives the entry point itself (`run()` / the CLI / the csl app), not only the leaf function.

- **cli lane skipped or available:** `bin/free-agent-tool.py` `main()` (:1809) → `run()` (:1291) → `--list` (:1512) or the filter (:753) → `availability()` (:707) → `agy_client.usage_cached()`.
- **cli lane runs:** `run()` → `build_plan()` (:1115) → `execute_plan()` (:1142) → `dispatch_entry()` (:1222 → :853) → `bin/agy-dispatch.py`.
- **paid gate:** `run()` → `build_plan()` (:1115) → `paid_lane_policy.apply_paid_gate()`. The `--background` and `--resume` routes reach `build_plan`/`execute_plan` too; the D6 test proves it.
- **sign-in row and status:** csl → `bin/session_picker.py` Nav to `m.APIKeysScreen` (:2003/:2065) → `APIKeysScreen._rebuild_groups()` (`bin/session_picker_model.py` :3728) → the `login:agy` item → `session_picker.py` `run_tool()` (:3104) → `App.suspend()` → `agy login`.
- **opt-in row and consent:** csl → `APIKeysScreen.actions()` (`bin/session_picker_model.py` :3632) → the new setting row → the confirm modal → `_put_local_registry_flag("paid_fallback_models", …)`.

## Adversarial review

- Stub-only tests → green while real agy rejects the argv → lane dead in production → live smoke before `smoke_tested: true` → D4 receipt.
- Redaction tested on one URL shape → a second shape leaks → token in logs → redact every `https://accounts.google.com/` URL → the two-URL test.
- The display switch read as paid consent → spending without consent → separate keys and a test → Review Focus 4.
- A rewrite of `config/dispatch-preferences.json` from a partial view → entries silently dropped → insert textually → `git diff` shows only added lines.
- One entry point updated (picker) while the wizard isn't → the CLI path misses the row → Task 4 tests both.
- A green-but-inert pilot test (asserting `.highlighted` or markup) → wrong UI shipped → assert rendered text plus screenshots → Task 4/7 receipts.

---

### Task 1: agy client helpers (`free:session`)

> 🚫 **D1** never run `agy logout`/`agy login` or touch `~/.gemini/antigravity-cli/`; use the stub. **D2** never keep raw agy error text; `redact()` it. **D3** never edit or switch the canonical checkout. At task end: `agy usage` exit 0, the canonical checkout is on `main` and clean.

**Files:**
- Create: `bin/agy_client.py`
- Test: `tests/test_agy_client.py`

**Interfaces:**
- Produces:
  - `UsageStatus` (dataclass): `state: str` (`"ready"|"not_signed_in"|"not_eligible"|"not_installed"|"unreachable"`), `remaining_pct: int | None`, `reset: str | None`, `detail: str` (already redacted).
  - `parse_usage(stdout: str, stderr: str, rc: int) -> UsageStatus`
  - `redact(text: str) -> str`: removes every `https://accounts.google.com/` URL, replacing it with `<sign-in link removed>`.
  - `agy_bin(env: Mapping[str, str]) -> str | None`: uses `AGY_BIN` when set (missing file raises `ValueError` naming it), else `shutil.which("agy")`.
  - `usage(env, timeout_s: float = 20.0) -> UsageStatus`: runs `<agy> usage` in a fresh temp dir. Timeout or OSError gives `unreachable`.
  - `parse_envelope(text: str) -> str`: returns `response` when `status == "SUCCESS"`, else raises `AgyError(redact(...))`.
  - `class AgyError(RuntimeError)`

- [x] **Step 1: Write the failing tests** in `tests/test_agy_client.py`, using the literal fixture strings below.
  - `test_parse_usage_ready`: stdout `"Gemini Models\tWeekly Limit Remaining\t98%\t2026-12-28T00:01:03Z\n"`, rc 0 → `state=="ready"`, `remaining_pct==98`, `reset=="2026-12-28T00:01:03Z"`.
  - `test_parse_usage_not_eligible`: stderr `"Error: Eligibility check failed: Your current account is not eligible for Antigravity. Verify your account to continue.\n\nPlease verify your account in your browser to continue:\nhttps://accounts.google.com/v3/signin/continue?plt=SECRET123&continue=x\n"`, rc 1 → `state=="not_eligible"`.
  - `test_error_text_never_keeps_signin_url`: for the eligibility fixture, `"SECRET123" not in s.detail` and `"accounts.google.com" not in s.detail`. Also `redact()` applied to a two-URL string removes both.
  - `test_parse_usage_not_signed_in`: a fixture containing `"not signed in"` or `"agy login"` (take the exact text from one real `agy logout`-state run during Step 3; until then, use the phrase `"Please sign in"`) → `"not_signed_in"`.
  - `test_agy_bin_override_missing_aborts`: `AGY_BIN=/nonexistent` raises `ValueError` whose message contains `AGY_BIN`.
  - `test_usage_timeout_is_unreachable`: a stub `agy` that runs `sleep 5` with `timeout_s=0.5` → `state=="unreachable"` in under 2 s.
  - `test_parse_envelope_success` returns the `response` value. `test_parse_envelope_failure_redacts` raises `AgyError` for `status:"ERROR"`, and the message contains no sign-in URL.
- [x] **Step 2: Run** `~/.local/pipx/venvs/pytest/bin/pytest tests/test_agy_client.py -v`. Expected: FAIL (module missing).
- [x] **Step 3: Implement `bin/agy_client.py`** with `--help` (prints the module purpose and `AGY_BIN`). **Never run `agy logout` to capture the signed-out text:** agy keeps the user's real login under `~/.gemini/antigravity-cli`. Classify as `not_signed_in` any non-zero `agy usage` whose output contains `sign in`, `login` or `not signed` (case-insensitive) and does NOT contain `Eligibility check failed`. The test fixture uses `"Please sign in"`.
- [x] **Step 4: Run** the same command. Expected: PASS.
- [x] **Step 5: Commit** `bin/agy_client.py tests/test_agy_client.py` with `feat(agy): client helpers — usage parsing, envelope parsing, sign-in URL redaction`.

### Task 2: `bin/agy-dispatch.py` (`free:session`)

> 🚫 **D1** stub agy in every test; the only live calls are Steps 1 and 5 (rule 3). **D2** the commit message quotes the answer, never raw stderr. **D4** no "works" claim without the quoted live answer. **D3** check the canonical checkout at task end.

**Files:**
- Create: `bin/agy-dispatch.py`
- Test: `tests/test_agy_dispatch.py`, stub `tests/fixtures/agy-stub.sh`

**Interfaces:**
- Consumes: `agy_client.agy_bin`, `agy_client.parse_envelope`, `agy_client.redact`
- Produces: CLI `agy-dispatch.py --model ID --prompt-file PATH --outdir DIR [--timeout S]`.
  - Exit 0 with `<outdir>/output.txt` = answer.
  - Exit 3 when agy is unavailable (not installed, not signed in, not eligible); the reason goes on stderr, redacted.
  - Exit 5 on failure: timeout, non-SUCCESS, empty answer. A one-line verdict starting `✖ AGY` goes on stderr.

- [x] **Step 1: Probe stdin delivery once (live, about 2% of the weekly meter).** From an empty temp dir, run `printf '%s\n' '{"type":"user","message":{"role":"user","content":"Reply with exactly: OK"}}' | agy --sandbox --input-format stream-json --output-format stream-json --print-timeout 60s`. Record the outcome in the task's commit message.
  - **Decision rule:** if it answers OK, deliver prompts on stdin with stream-json, and parse the final result event.
  - Otherwise use `--print=<prompt>` and refuse prompts over 100,000 bytes with exit 5 and `✖ AGY prompt too large for the command line (N bytes > 100000)`.
- [x] **Step 2: Write failing tests.** They run the real script with `AGY_BIN` pointed at `tests/fixtures/agy-stub.sh`; the stub records its argv and cwd to a file and prints a fixture envelope.
  - `test_runs_in_fresh_empty_dir_with_sandbox`: the recorded cwd is empty and not the repo; argv contains `--sandbox`, `--output-format`, `--model gemini-4-hydrogen-high`.
  - `test_answer_written_to_output_txt`
  - `test_eligibility_error_exit_3_redacted`: the stub prints the Task 1 fixture → exit 3, stderr contains `not eligible`, no URL.
  - `test_timeout_exit_5`: the stub sleeps, `--timeout 1` → exit 5 within 3 s.
  - `test_prompt_with_quotes_and_newlines_round_trips`: the stub echoes back the prompt it received, which is compared byte for byte.
  - `test_help_and_unknown_flag`: `--help` exits 0 and runs nothing; `--bogus` exits 2.
- [x] **Step 3: Run** `~/.local/pipx/venvs/pytest/bin/pytest tests/test_agy_dispatch.py -v`. Expected: FAIL.
- [x] **Step 4: Implement** per the Step 1 decision.
- [x] **Step 5: Run.** Expected: PASS. Then **live smoke**: `bin/agy-dispatch.py --model gemini-4-hydrogen-high --prompt-file <the Task 2 planted-bug prompt> --outdir <tmp>`. The answer must mention `n == 0` or `-0`. Note `agy usage` before and after in the commit message.
- [x] **Step 6: Commit** `bin/agy-dispatch.py tests/test_agy_dispatch.py tests/fixtures/agy-stub.sh` with `feat(agy): dispatch program for the login lane`.

The planted-bug prompt (use verbatim): `Code review task. Reply with a numbered list of real bugs only (max 3), each with a one-sentence fix, or reply NONE. Code (Python): def tail_lines(path, n): """Return the last n lines of a text file."""; lines = open(path).readlines(); return lines[-n:]`

### Task 3: wire the `cli` kind into the dispatcher (`free:session`)

> 🚫 **D4** `smoke_tested: true` only with Task 2's quoted live answer in this commit. **D2** the availability reasons carry no URL. Insert the `order[]` entry textually; `git diff` shows added lines only. **D3** check the canonical checkout at task end.

**Files:**
- Modify: `bin/free-agent-tool.py` (`availability()` at ~708, `dispatch_entry()` at ~853, the `--list` rendering)
- Modify: `config/dispatch-preferences.json` (`order[]`)
- Modify: `bin/agy_client.py` (add `usage_cached`)
- Test: `tests/test_free_agent_tool_cli_kind.py`

**Interfaces:**
- Consumes: `agy_client.usage`, `bin/agy-dispatch.py` (exit codes above)
- Produces:
  - In `bin/agy_client.py` (added by this task): `usage_cached(env, ttl_s=600, negative_ttl_s=120) -> UsageStatus`, stored in `$FA_STATE_DIR/agy-usage.json` (default `~/.local/state/free-agents`) with an `fcntl` lock, the same pattern as `bin/quota_ledger.py`.
  - `availability()` returns `''` for `kind: cli` only when the state is `ready` and `remaining_pct >= 10`. Otherwise it returns one of: `"agy not installed (brew install --cask antigravity-cli)"`, `"agy not signed in (csl → API Keys → Antigravity)"`, `"agy account not eligible (verify it in the browser)"`, `"agy weekly quota below 10% (N% left)"`, `"agy unreachable"`.

- [x] **Step 1: Write failing tests.** Use `monkeypatch.setenv` for env (memory: `dispatch_entry` ignores its env argument). Point `FA_STATE_DIR` at a tmp dir, and stub `agy_client.usage` or `AGY_BIN`.
  - `test_cli_entry_available_when_ready`
  - `test_quota_floor_and_reset`: 9% → reason contains `below 10%`. Advance the cache clock past ttl and stub 100% → `''`.
  - `test_hung_usage_times_out_and_skips`: the stub sleeps → availability returns `"agy unreachable"` within 25 s, and a second call within 120 s does not run the stub again.
  - `test_dispatch_entry_cli_runs_agy_dispatch`: argv contains `agy-dispatch.py --model gemini-4-hydrogen-high`; exit 3 or 5 raises `DispatchFailed` with the redacted verdict.
  - `test_ladder_position`: in the loaded `order[]`, `google-agy-hydrogen` sits directly after `gemini-3.8-flash`.
  - `test_unknown_kind_still_skipped`: the existing `unknown kind` reason is unchanged.
- [x] **Step 2: Run** `~/.local/pipx/venvs/pytest/bin/pytest tests/test_free_agent_tool_cli_kind.py -v`. Expected: FAIL.
- [x] **Step 3: Implement.** Add the `order[]` entry, inserted textually:
  `{"id": "google-agy-hydrogen", "kind": "cli", "provider": "agy", "model": "gemini-4-hydrogen-high", "display": "Google Gemini 4 Hydrogen (agy sign-in)", "family": "google", "roles": ["operator", "reasoner", "validator"], "smoke_tested": true, "timeout": 300, "note": "Google login lane via Antigravity CLI; weekly meter, ~2% per QC dispatch (2026-12-21)"}`.
  `smoke_tested: true` is allowed only because Task 2 Step 5's live smoke passed; quote it in the commit.
- [x] **Step 4: Run** the targeted tests, then `tests/test_free_agent_tool_preferences.py` and `tests/test_free_agent_tool_provider.py`. Expected: PASS. Then `python3 bin/free-agent-tool.py --list`: the lane shows as available with its weekly %.
- [x] **Step 5: Commit** `bin/free-agent-tool.py config/dispatch-preferences.json tests/test_free_agent_tool_cli_kind.py` with `feat(dispatch): cli lane kind + Google agy login lane after Gemini 3.8 Flash`.

### Task 4: "Antigravity (Google sign-in)" row in the API Keys menu (`free:session`)

> ⚠️ **EXECUTOR CHANGE (2026-12-21 18:14 CET):** Tasks 4–8 are executed by session **c094a1ce** (GLM 5.3 Flash, user instruction). **fc2bf1fb must stop here** — do not write to the worktree; your Tasks 1–3 + M1 receipts stand (through `13692618`). Any driver recovering after this notice: re-read the handoff §6 tail before touching Task 4 files.

> 🚫 **D1** the "Sign in" test asserts the argv the suspend path WOULD run, through a stub; it never runs the real `agy login`. **D5** pilot tests use a tmp `FREE_AGENTS_CONFIG_DIR`; the Phase 0 fingerprint is unchanged at task end. **D3** check the canonical checkout.

**Files:**
- Modify: `install/setup-api-keys.py` (`Provider` at line 19; `PROVIDERS` at 45; the wizard's per-provider flow)
- Modify: `bin/session_picker_model.py` (`_key_provider_order` first tuple at ~1005; `APIKeysScreen._rebuild_groups` at ~3728 and its selection handling at ~3778; `_get_provider_status`; `info_text`)
- Modify: `bin/session_picker.py` (the run path for the new `login:` item: suspend the app and run the command)
- Test: `tests/test_setup_api_keys.py` (extend), `tests/test_api_keys_login_row_pilot.py` (new)

**Interfaces:**
- Consumes: `agy_client.usage`, `agy_client.agy_bin`
- Produces: `Provider` gains `auth: str = "key"` (`"key"|"login"`) and `login_cmd: tuple = ()`. New row: `Provider("agy", "Antigravity (Google sign-in)", "https://antigravity.google/product/antigravity-cli", "<steps>", (), "dispatch only; its own weekly quota", auth="login", login_cmd=("agy", "login"))`.
  - Steps text: `Install with: brew install --cask antigravity-cli. Then choose Sign in: agy opens your browser for your Google account. A new account may first need verifying in the browser. This is separate from the Gemini API key above and has its own weekly quota.`
  - Status labels (exact): `✅ Ready (N% of the weekly quota left)`, `🔑 Not signed in`, `⚠️ Not eligible: verify your Google account in the browser`, `📦 Not installed`, `❔ Could not check`. Reuse the existing `ec.*` emoji constants where one matches, and keep single-codepoint emoji per the repo's menu rules.

- [x] **Step 1: Write failing tests.**
  - `test_agy_row_follows_gemini` (setup-api-keys): the slugs read `nvidia, gemini, agy, groq, …`.
  - `test_login_row_needs_no_key_file`: `provider_has_key("agy")` is not consulted for its status.
  - Pilot tests that assert the **rendered text** (memory: Textual OptionList traps):
    - one per status state, with `agy_client.usage` stubbed;
    - `test_sign_in_runs_agy_login`: activating "Sign in" calls the suspend path with argv `("agy", "login")` and refreshes the status afterwards;
    - `test_install_item_only_when_missing`;
    - `test_gemini_key_row_unchanged`: the Gemini row still offers "Add Google Gemini key".
- [x] **Step 2: Run** the new and extended tests. Expected: FAIL.
- [x] **Step 3: Implement.** For an `auth == "login"` row, the group items are `login:agy` ("Sign in with Google (agy login)") and, when `agy_bin()` is None, `install:agy`, which shows the brew command in the info box and runs nothing. No "Add key" item. Cache the status per screen build, so one `agy usage` runs per render, not per row. The plain wizard (`install/setup-api-keys.py` run outside csl) prints the steps and runs `agy login` interactively.
- [x] **Step 4: Run.** Expected: PASS. Render screenshots of the API Keys screen in each status state (Textual `save_screenshot` → `rsvg-convert`) and look at them (playbook rule 5).
- [x] **Step 5: Commit** the five files with `feat(keys): Antigravity sign-in row beside the Gemini API key`.

### Task 5: Meta Model API provider and the Muse Ember roster entry (`free:session`)

**Files:**
- Modify: `config/remote-registry.yaml` (provider `meta`, roster alias `meta-muse-ember`, provider-level `SELECT` row), then regenerate with `bin/remote-registry-generate.py --write`
- Modify: `bin/remote_provider_registry.py` (`IMPLEMENTED`), `bin/remote-keys.sh` (provider → env var), `config/provider-limits.json` (a facts entry, inserted textually), `install/setup-api-keys.py` (a paid row), `config/dispatch-preferences.json` (entry, `paid: true`)
- Test: `tests/test_registry_paid_tier.py`, `tests/test_remote_session.py` (`NEW_ROUTES`), `tests/remote/test_remote_fallback.py` (provider-count pins), `tests/test_model_facts_complete.py`, `tests/test_model_names.py`. Extend each as the checklist memory `provider-lane-add-checklist-and-inherited-reds` says.

**Interfaces:**
- Produces:
  - Provider `meta`: `base_url: https://api.meta.ai/v1`, `chat_path: /chat/completions`, `models_path: /models`, `key_env: META_MODEL_API_KEY`, `tier: paid`. Its key file is `~/.api_keys/meta`, which does not exist on this machine (the user has no Meta key). Tests use a tmp `LA_API_KEYS_DIR` and never create the real one.
  - Roster `meta-muse-ember`: `model_id: muse-ember-1.1`, `display: Meta Muse Ember 1.1`, `tier: paid`.
  - Dispatch entry: `{"id": "meta-muse-ember", "kind": "remote", "provider": "meta", "model": "muse-ember-1.1", "display": "Meta Muse Ember 1.1 (paid)", "family": "meta", "paid": true, "price_per_mtok": {"in": 0.07, "out": 0.35}, "smoke_tested": false, "roles": ["operator", "utility"], "note": "Meta Model API, pay-as-you-go; runs only when named or with the paid-fallback opt-in"}`.
  - `Provider("meta", "Meta Model API (Muse)", "https://dev.meta.ai", "<steps>", ("meta",), paid=True)`. Steps: `Sign in at dev.meta.ai with a Meta account, open the Model API dashboard, add a payment method (pay-as-you-go), then Create API key; keys start with LLM_.`
- [x] **Step 1: Write failing tests:**
  - `test_meta_provider_is_paid_tier`;
  - the `NEW_ROUTES` row `("meta", "META_MODEL_API_KEY", "https://api.meta.ai/v1")`;
  - the provider-count pins +1;
  - facts entry present (null plus `reason: "paid-only; not probed without a key"` is allowed);
  - display maker-first (`Meta …`).
- [x] **Step 2: Run** those files. Expected: FAIL.
- [x] **Step 3: Implement**, then regenerate the registry. Whether csl sessions can use Meta's Anthropic-compatible `/v1/messages`: only if `_anthropic_base meta` works with an `anthropic_base: https://api.meta.ai` field and no new code. Otherwise leave sessions on the LiteLLM path the registry already uses for OpenAI-format providers.
- [x] **Step 4: Run** the files from Step 1, then `remote-session.sh --inventory | grep meta-muse-ember` (from the worktree): the alias is present.
- [x] **Step 5: Commit** with `feat(meta): Meta Model API provider + Muse Ember (paid)`.

### Task 6: the paid-lane gate (`free:session`)

> 🚫 **D6** gate where the attempt plan is built, and prove it for `run()`, `--background` and `--resume`. **D5** settings come from a tmp `FREE_AGENTS_CONFIG_DIR`. No request to Meta Model API, ever (prohibited); stub the remote dispatcher. **D3** check the canonical checkout.

**Files:**
- Create: `bin/paid_lane_policy.py`
- Modify: `bin/free-agent-tool.py` (where `order[]` is turned into the attempt plan, ~1125; the result envelope)
- Test: `tests/test_paid_lane_gate.py`

**Interfaces:**
- Consumes: the `paid: true` flag (Task 5), `session_menu_state` (`sms.load(sms.config_dir()).local_registry`)
- Produces:
  - `PAID_FALLBACK_KEY = "paid_fallback_models"`
  - `paid_fallback_enabled() -> bool` (unreadable settings read as OFF)
  - `apply_paid_gate(order: list[dict], pinned: list[str] | None, enabled: bool) -> list[dict]`: removes paid entries unless pinned or enabled. When kept, paid entries move after every free entry, sorted by `price_per_mtok.in`. Pinned order keeps free pins first.
  - CLI `paid_lane_policy.py show | set {0,1} [--yes]`. `set 1` prints the Task 7 consent text and refuses without `--yes`.
  - The envelope gains `"paid": true|false`.

- [ ] **Step 1: Write failing tests.** Drive them through `run()` / the CLI, not only `apply_paid_gate`, so the default wiring is covered (playbook rule 3).
  - `test_off_never_reaches_paid`: every free lane stubbed to fail, opt-in OFF → the attempts never include `meta-muse-ember`, and the outcome is the free failure.
  - `test_on_reaches_paid_last`: opt-in ON → `meta-muse-ember` is the final attempt, and the envelope has `paid: true`.
  - `test_pinned_runs_without_opt_in`: `"lanes": ["meta-muse-ember"]`.
  - `test_mixed_pin_tries_free_first`
  - `test_display_switch_does_not_enable_paid_fallback`: Review Focus 4.
  - `test_opt_in_without_key_skips_cleanly`: Review Focus 5.
  - `test_cli_set_requires_yes`
  - `test_background_and_resume_are_gated` (D6): with the opt-in OFF, `--background RUN_DIR` writes a `plan.json` without `meta-muse-ember`. A `plan.json` hand-edited to include it is refused or skipped by `--resume`, never dispatched.
- [ ] **Step 2: Run** `~/.local/pipx/venvs/pytest/bin/pytest tests/test_paid_lane_gate.py -v`. Expected: FAIL.
- [ ] **Step 3: Implement.** The gate runs once, where the plan is built, so every route (normal, `--background`, `--resume`) passes through it.
- [ ] **Step 4: Run** the new tests, then the existing paid tests (`tests/test_paid_grant_*.py`, `tests/test_fa_broker_paid.py`), unchanged. Expected: PASS. Mutation-check, one site per run: delete the gate call → `test_off_never_reaches_paid` goes RED; invert `enabled` → `test_on_reaches_paid_last` goes RED.
- [ ] **Step 5: Commit** with `feat(dispatch): paid lanes run only when named or after the paid-fallback opt-in`.

### Task 7: the opt-in row and consent screen in csl (`free:session`)

> 🚫 **D5** every pilot test runs on a tmp `FREE_AGENTS_CONFIG_DIR`; the live settings fingerprint is unchanged at task end. **D3** check the canonical checkout.

**Files:**
- Modify: `bin/session_picker_model.py` (`APIKeysScreen.actions()` at ~3700, beside the "Paid providers (need credits)" setting)
- Modify: `bin/session_picker.py` (the confirm modal, using the picker's existing selectable yes/no idiom; Escape = No)
- Test: `tests/test_paid_fallback_optin_pilot.py`

**Interfaces:**
- Consumes: `paid_lane_policy.PAID_FALLBACK_KEY`, `_put_local_registry_flag(key, value)`
- Produces:
  - Row label (exact): `💳 Allow paid models as fallback when free lanes are blocked: OFF|ON`, directly below the Paid providers row.
  - Consent text (exact; the model list and prices are built from the `paid: true` entries):

    ```
    Allow paid models as fallback?

    When every free lane is blocked, free-agents may send the dispatch to:
      • Meta Muse Ember 1.1 — $0.07 in / $0.35 out per million tokens (about $0.002 for a typical QC dispatch)

    These requests bill YOUR own account with that provider (Meta Model API, pay-as-you-go).
    Free lanes are always tried first. Turn this off any time with the same row.

    Allow paid fallback?   [ No ]  [ Yes, allow paid fallback ]
    ```

- [ ] **Step 1: Write failing pilot tests** that assert the rendered text:
  - `test_row_below_paid_providers_row`
  - `test_turning_on_shows_consent_first`: nothing is saved before the answer.
  - `test_escape_and_no_keep_it_off`
  - `test_yes_saves_on`: `paid_fallback_enabled()` becomes True through the real settings file in a tmp `FREE_AGENTS_CONFIG_DIR`.
  - `test_turning_off_needs_no_consent`
  - `test_consent_lists_every_paid_entry`: add a second fake paid entry and see both listed.
- [ ] **Step 2: Run.** Expected: FAIL.
- [ ] **Step 3: Implement.**
- [ ] **Step 4: Run.** Expected: PASS. Take screenshots of the row and the consent modal and look at them.
- [ ] **Step 5: Commit** with `feat(keys): paid-fallback opt-in with a consent screen`.

### Task 8: Muse Glimmer 1.5 on oMLX (`free:session`; serving uses its OWN port only)

> 🚫 **D7** use an allocator port outside 4141-4190 and 8000-8010; record port and pid; stop only that pid; `curl -s localhost:4141/health/liveliness` gives the same answer before and after. Check `memory_pressure -Q` free % before serving, and skip the smoke if it's under 30%. **D3** check the canonical checkout.
>
> Dated observation 2026-12-21: the download completed with "Validation PASSED … acquisition complete" (19 GiB at `~/.models/muse-glimmer-1.5-30b-oq4e`), so Step 5 can run.

**Files:**
- Modify: `config/model-catalog.acquisitions.omlx.psv` (one row)
- Create: `tests/test_acquisition_catalogs.py`. No test reads the `config/model-catalog.acquisitions.*.psv` files today (confirmed live 2026-12-21: `grep -l acquisitions tests/*.py` finds none). The new test covers every row of all three files, not just the new one.

**Interfaces:**
- Produces: the catalog row `glimmer-1.5-oq4e|Muse Glimmer 1.5 30B dense oQ4e — Meta, Apache 2.0, 1M ctx, distilled from Muse Wonder; muse_glimmer loads on oMLX only|mlx-community/Muse-Glimmer-1.5-30B-oQ4e|a1db109ecb5c61a0d95db69aa093311d5c7a0165|muse-glimmer-1.5-30b-oq4e|20.6|acquisition,omlx,muse,glimmer|evaluation||omlx`.
  - Same alias, revision and subdir as the private row the user's local catalog got on 2026-12-21 (`~/.claude/free-agents/model-catalog.local.psv`, backup `.bak-glimmer15-20261221T015710`), so the downloaded folder is reused.
  - After release (Task 9), remove that private duplicate row, with a fresh backup first, and confirm `install/download-models.sh --list` shows the alias once.

- [ ] **Step 1: Write a failing test**: the row parses with 10 fields, the revision is a 40-hex sha, and the runtime is `omlx`.
- [ ] **Step 2: Run.** Expected: FAIL. **Step 3:** add the row. **Step 4:** run. Expected: PASS.
- [ ] **Step 5: Smoke (only if `~/.models/muse-glimmer-1.5-30b-oq4e` is COMPLETE).** Serve it on oMLX on a port that `la-ports`/the allocator gives you, never 4141-4190 or 8000-8010. Send one real generation (readiness means a generation, not `/v1/models`), then a tool-call prompt. Record whether the chat template rendered correctly (no raw template tags in the output). Stop only the server you started, by its own pid.
  - If the template is broken, change the row's status to `deferred` with the reason in its label. **Do not** add Glimmer to the dispatch ladder either way.
- [ ] **Step 6: Commit** the catalog and its test with `feat(catalog): Muse Glimmer 1.5 oQ4e (oMLX) — <smoke verdict>`.

### Task 9: release 0.93.0 (`cloud: release crosses push/merge/tag boundaries that need the user's go-ahead in the driving session`)

- [ ] **Step 1:** Run `git fetch origin --tags` and `git ls-remote --tags origin | grep v0.93.0`. If 0.93.0 exists, merge `origin/main` and bump to the next free patch.
- [ ] **Step 2:** Run the full suite (`-n auto`). Split any reds into inherited vs introduced with a baseline worktree at the branch's fork commit (memory checklist).
- [ ] **Step 3:** Bump every version surface named in `rtc-ship.json`. Write release notes: three new lanes, the paid-fallback opt-in OFF by default, and the agy weekly-quota note.
- [ ] **Step 4: Human gate. Ask ONE question (AskUserQuestion), then STOP until it's answered:**
  > "Plan A is complete: full suite <N passed / inherited reds listed>, M1–M4 receipts above. Ship free-agents 0.93.0 (push, merge to main, tag, release), and remove the private duplicate Glimmer catalog row afterwards?" Options: **Ship 0.93.0** / **Push the branch only** / **Not yet**.
- [ ] **Step 5:** Only on "Ship 0.93.0": run `rtc-ship.sh <worktree> 0.93.0 "<title>" --no-reap`.
  - Verify the tag is visible with `get-haiggoh plan`, re-checking once after a short delay before calling it missing.
  - Refresh the installed copy.
  - Dogfood (M4): run one real dispatch pinned to `google-agy-hydrogen` through the installed copy, and check `model_used` in the envelope.
  - Then back up and remove the private Glimmer row (Task 8). "Push the branch only" grants the push alone, never a merge.

## Final delivery questions (answer each in the closing report)

1. What is implemented and released, and what is only planned (Plan B: meta.ai)?
2. Which receipts actually ran (quote them), and which steps were "not tested"?
3. Is user state preserved? Check: `agy usage` exit 0; settings fingerprint; `~/.api_keys` count; the canonical checkout on `main` and clean.
4. Did the run stop at its authority boundary (Task 9 question asked, answer quoted)?
5. Did every Do-not line's DETECT run (D1–D7), and if one fired, was that task stopped and fixed?
6. Which agent did each task, and how was its work checked (milestone dispatches: model and family used, mutations run)?
7. How many live agy calls were made (≤ 3), with the weekly % before and after?

Closing step: `lasting-plans complete "docs/superpowers/plans/2026-12-21-muse-google-lanes-plan-a.md"`

## Quality-control milestones

Standing rule for the executor, verbatim: *"At each milestone, run /offload (free-agents:offload) — a stateless dispatch to an out-of-family reviewer — with the brief below. Treat its findings as hypotheses: run every proposed mutation; fix or rebut each finding with evidence. Do not start the next task with an open finding."* The brief is the playbook's "dispatch brief". Attach the task text, the tests, the fixtures and the implementation. "Out of family" means not `google` for M1/M2 (agy is Google) and not the executor's own family.

| Milestone | After | Requirements under review | Test files |
|---|---|---|---|
| M1 | Task 3 | sign-in URL never kept; fresh empty cwd + `--sandbox`; availability reasons and quota floor; hung usage skips; ladder position | test_agy_client, test_agy_dispatch, test_free_agent_tool_cli_kind |
| M2 | Task 4 | sign-in row beside the Gemini key row; status labels rendered; Sign in runs `agy login` from the default path | test_setup_api_keys, test_api_keys_login_row_pilot |
| M3 | Task 7 | paid never reached by fall-over when OFF; consent before saving; Escape = OFF; the display switch is independent | test_paid_lane_gate, test_paid_fallback_optin_pilot |
| M4 | before Task 9 | whole branch, delivery-shaped: one real pinned agy dispatch via the installed copy; `--list` shows the lane | all of the above |

Playbook rule 6 applies: when a free-lane model wrote a task, its milestone receipt includes at least one delivery-shaped probe run by a different model or by the reviewing session.
