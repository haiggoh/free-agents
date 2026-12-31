# Per-session paid-agent grant — Implementation Plan

**Status:** completed (shipped as free-agents 0.81.0 + lasting-plans 2.6.1, tags v0.81.0/v2.6.1 live 2026-12-12)

> **Lasting Plans:** when every task below is done, set the Status line to `completed` by running `lasting-plans complete "<this file>"` as the closing step.

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:executing-plans (NATIVE, standing user
> decision) — the executor drives every task, then one whole-branch review. Steps use `- [ ]`.

**Goal:** let ONE paid session use native paid subagents after the user's own verified request,
without flipping the global `route agent paid` switch.

**Architecture:** a grant file per session in the existing paid-fallback mark dir, written only by a
CLI that proves the user's verbatim quote from a session transcript (chat route) or from the
source session named in an airtight plan's authority row (plan route). `cloud-agent-intercept.py`
consults it before denying.

**Tech Stack:** Python 3 stdlib (`fcntl`, `json`, `argparse`, `re`), unittest via pytest.

**Spec:** `docs/superpowers/specs/2026-12-12-paid-agent-grant-design.md` (rev 3) — read it first.

## 🚨 System instructions for the executor — read first

1. Self-contained: no chat history needed. Re-read the spec, `hooks/cloud-agent-intercept.py`,
   `bin/fa_fallback_mark.py`, `tests/test_cloud_agent_intercept.py` before editing.
2. Write three strategy sentences, then run Phase 0. No edits before Phase 0's receipt.
3. Work ONLY in the worktree `~/ClaudeWorkspace/la-paid-grant` (branch `feat/paid-agent-grant`).
   The canonical checkout `~/ClaudeWorkspace/free-agents` stays on `main`, untouched.
4. TDD: every test is seen RED before its code; every provenance test gets a mutation check.
5. Highest boundary granted: **commit + push the feature branch.** Merge/tag/release = separate
   permission (question in the matrix). Stop there.
6. Stage by path; never `git add -A`. No secrets in receipts. Say "not tested" when true.

## 📌 Context

- *confirmed live 2026-12-12:* guard = `hooks/cloud-agent-intercept.py` `decide()`; modes from
  `cse.route()`; one-call mark in `bin/fa_fallback_mark.py` (`mark_dir()`, `mark_path()` sanitises
  the session id); hook runs on PreToolUse AND PostToolUse for `Agent|Workflow` (`hooks/hooks.json`);
  `portable/hooks/` is a generated copy rebuilt by `scripts/build-portable.py`; version 0.80.0.
- *confirmed live:* transcripts at `~/.claude/projects/<project-slug>/<session_id>.jsonl`.
- *decision:* one module `bin/fa_paid_grant.py` (library + `main()`), not a hyphenated CLI — it
  must be importable by the hook. Deny text names `python3 <root>/bin/fa_paid_grant.py`.
- *decision:* Workflow under a grant consumes no count (its inner calls are invisible) but is logged.
  shortcut: a capped grant does not bound Workflow fan-out — upgrade if caps must bind workflows.
- *unknown to inspect (Phase 0):* exact jsonl shape of a user text record vs a hook-injected one
  (`isMeta`, `<system-reminder>` blocks) — read 3 real records from THIS repo's newest transcript.

## 📚 Playbooks applied

- `~/.claude/plans/_PLAYBOOKS/Playbook-milestone-qc-offload-test-proof.md` (mandatory) → Task 5:
  out-of-family `/offload` dispatch after the hook lands; every proposed mutation must go RED.
- `Playbook-portable-repos.md` → Tasks 1–3: no hardcoded checkout paths; overrides via env, fail loudly.

## 🔒 Authority matrix

| Operation | Status | Gate / question |
|---|---|---|
| Read-only inspection, baseline suite | allowed now | — |
| Create worktree, edit, local commits | allowed now | Phase 0 receipt |
| Push `feat/paid-agent-grant` / lasting-plans feature branch | allowed after gate | full suite green |
| Merge to main, tag, release, plugin refresh | **permission needed** | Ask: "feat/paid-agent-grant is green (N passed, QC done). Ship free-agents 0.81.0 (and lasting-plans) now, or hold the branches?" → options: Ship both / Hold |
| Editing `~/.claude/settings.json`, real grant files in `~/.claude/free-agents/` | prohibited | tests use temp dirs only |

## 🤝 Delegated steps

| Step | Who | May touch | Rejoins | Checked |
|---|---|---|---|---|
| Task 5 QC | `free-agent-tool.py` ladder, out-of-family (not Anthropic) — resolved at run, report `model_used` | read-only (files attached) | findings → executor applies | each proposed mutation run RED by the executor |

## Global Constraints

- Defaults: idle expiry 4 h (`idle_s = 14400`), sliding; no call cap unless asked.
- Buffered cap: `--calls N` stores `max(2*N, N+4)`; `--calls-exact N` stores `N`.
- Quote: ≥ 12 chars; keyword `sonnet|opus|haiku|fable|paid (sub)?agents?|native agents?|claude subagents?`;
  negation `no|not|don't|don’t|never|without|avoid` (word-bounded, both apostrophes).
- No hard maximums; any invalid value / unknown model / set-but-missing env path ⇒ exit 2 with a message.
- Every script supports `--help` and rejects unknown flags BEFORE any side effect.

## Review Focus

1. Quote typed with a curly apostrophe ("don’t use sonnet agents") must be REJECTED → Task 2 test.
2. Quote present only inside a `<system-reminder>`/hook-injected or `isMeta` user record, or inside a
   tool_result, must NOT count → Task 2 test.
3. Two parallel PreToolUse calls on a grant with 1 call left: exactly one passes → Task 1 test.
4. Corrupt / foreign-session grant file ⇒ treated as absent, never as permission → Task 1 test.
5. Session B's Agent call while session A holds a grant ⇒ still denied → Task 4 test.

---

### Phase 0: preflight — cloud:shared-checkout-safety (needs the live canonical checkout's state)

- [ ] `git -C ~/ClaudeWorkspace/free-agents status --porcelain` → empty; `rev-parse --abbrev-ref HEAD` → `main`.
- [ ] `git -C ~/ClaudeWorkspace/free-agents worktree add -b feat/paid-agent-grant ~/ClaudeWorkspace/la-paid-grant main`
- [ ] Copy the spec and this plan into the worktree (they are uncommitted in the canonical checkout), then
      remove them from the canonical checkout ONLY after `cmp` proves the copies identical. Commit them
      first on the branch: `docs: paid-agent grant spec + plan`.
- [ ] Baseline: `pytest -n auto -q > /tmp/pg-base.log 2>&1; echo EXIT:$?` → record pass/fail counts.
- [ ] Inspect 3 real user records (Context "unknown") and write the shape into Task 2's notes.
- **Receipt:** worktree path + branch, baseline counts, record shapes.

### Task 1: grant store — cloud:security-critical (the barrier itself)

**Files:** Create `bin/fa_paid_grant.py`; Test `tests/test_paid_grant_store.py`

**Interfaces — Produces:**
- `grant_path(session_id: str) -> Path` — `fa_fallback_mark.mark_dir() / f"{safe}.grant.json"` (reuse its sanitiser).
- `buffered_cap(estimate: int) -> int` — `max(2*estimate, estimate+4)`.
- `write_grant(session_id, *, source: str, quote: str, models: dict[str, int | None] | None, estimate: dict | None, idle_s: int = 14400, now: float | None = None) -> Path` — 0o600, fsync (copy `write_mark`'s pattern).
- `use_grant(session_id: str, tool_name: str, model: str | None, now: float | None = None) -> tuple[str, str] | None` — `None` = no valid grant; `("allow", info)` / `("deny", reason)`. Under `fcntl.flock` on the grant file: check `now - last_used_at <= idle_s`, session match, model match (Agent only; Workflow always allow, no decrement), decrement a capped model, set `last_used_at = now`, append one line to `mark_dir()/grants.log` (`ts session tool model source`). Exhausted cap → `("deny", "cap reached … re-arm with the same quote")`. Model-filtered grant + Agent with other/no model → `("deny", "pass model: <m>")`.
- `revoke(session_id) -> bool`, `read_grant(session_id) -> dict | None`.

- [ ] Tests (RED first), all with `FA_FALLBACK_MARK_DIR` = temp dir:
  `test_buffered_cap` (`1→5, 3→7, 10→20`); `test_uncapped_any_model_allows_and_slides` (use at t=0 and t=3h → allow; t=3h+4h+1 → None);
  `test_idle_expiry_without_use` (t=4h+1 → None); `test_per_model_cap_decrements` (sonnet:2 → allow, allow, deny "cap reached");
  `test_model_filter_denies_other_model` (`("deny", "pass model: sonnet")` for opus and for None);
  `test_workflow_allowed_under_filtered_grant_no_decrement`; `test_parallel_last_call_one_winner` (2 processes via `multiprocessing`, 1 left → exactly one "allow");
  `test_corrupt_or_foreign_grant_is_absent` (garbage bytes; `session_id` mismatch → None);
  `test_log_line_written`.
- [ ] Implement; run `pytest tests/test_paid_grant_store.py -q` → all pass.
- [ ] Mutation: temporarily drop the session-id check → `test_corrupt_or_foreign_grant_is_absent` RED; restore.
- [ ] Commit `feat(grant): per-session paid-agent grant store`.

### Task 2: provenance — cloud:security-critical

**Files:** Modify `bin/fa_paid_grant.py`; Test `tests/test_paid_grant_provenance.py`

**Interfaces — Produces:**
- `transcripts_root() -> Path` — `FA_TRANSCRIPTS_DIR` or `~/.claude/projects`; set-but-missing ⇒ `SystemExit(2)`.
- `find_transcript(session_id: str) -> Path | None` — glob `*/<session_id>.jsonl`.
- `user_texts(transcript: Path) -> Iterator[str]` — `type=="user"` (and `queue-operation` content), skip `isMeta`, only string content or `text` blocks, never `tool_result`; strip `<system-reminder>…</system-reminder>` and other hook-injected wrappers found in Phase 0.
- `check_quote(quote: str, transcript: Path) -> str | None` — `None` = proven, else the refusal reason. Normalise whitespace + case + curly quotes on both sides.
- `parse_plan_row(text: str) -> dict | None` — regex for
  `paid-subagents: allowed [model: M] [calls: N] — source-session: <sid> — "<quote>"` (accept `-`/`—`, straight/curly quotes) → `{"models": [...]|None, "calls": int|None, "source_session": str, "quote": str}`.

- [ ] Tests (fixture jsonl files built in temp dirs): `test_quote_in_user_record_passes`;
  `test_quote_only_in_assistant_text_refused`; `test_quote_only_in_tool_result_refused`;
  `test_quote_only_in_system_reminder_or_meta_refused`; `test_negation_refused` (straight AND curly `don’t`);
  `test_no_paid_keyword_refused`; `test_short_quote_refused`; `test_other_sessions_transcript_not_used`;
  `test_plan_row_parses_variants`; `test_plan_row_missing_quote_is_none`.
- [ ] Implement; tests green. Mutation: make `user_texts` include assistant records → the assistant test RED; restore.
- [ ] Commit `feat(grant): transcript provenance for quoted requests`.

### Task 3: CLI — cloud:security-critical (decides when a grant is written)

**Files:** Modify `bin/fa_paid_grant.py` (`main(argv) -> int`); Test `tests/test_paid_grant_cli.py` (subprocess)

- Args: `--quote Q`, `--model M` (append; one of `sonnet|opus|haiku|fable`), `--calls N` (append) XOR
  `--calls-exact N` (append; count must equal `--model` count, or one value with no `--model`),
  `--idle-hours H` (float > 0), `--plan PATH`, `--show`, `--revoke`, `--help`. Env: `CLAUDE_CODE_SESSION_ID`
  (required for every action), `FA_FALLBACK_MARK_DIR`, `FA_TRANSCRIPTS_DIR`.
- `--plan`: read the file, `parse_plan_row`, prove the quote in the SOURCE session's transcript, write the
  grant for the CURRENT session with `source="plan:<path>"`. Chat route: `source="chat"`.
- Output: one line per action, e.g. `granted: session …, models sonnet (estimate 3 → cap 7), idle 4h`.

- [ ] Tests: `test_help_exits_0_no_side_effect`; `test_unknown_flag_exit_2_no_grant`;
  `test_chat_grant_written_with_buffer`; `test_calls_exact_unbuffered`; `test_refused_quote_exit_1_no_grant`;
  `test_missing_session_env_exit_2`; `test_transcripts_dir_set_but_missing_exit_2`;
  `test_plan_route_executing_session_gets_grant`; `test_plan_route_forged_quote_refused`; `test_show_and_revoke`; `test_rearm_after_cap_resets_with_same_quote` (overwrites the grant, logs `rearm`).
- [ ] Implement; green. Run `python3 bin/fa_paid_grant.py --help` and paste its output in the receipt.
- [ ] Commit `feat(grant): fa_paid_grant CLI (chat + plan routes)`.

### Task 4: hook integration — cloud:security-critical

**Files:** Modify `hooks/cloud-agent-intercept.py:127-170` (`decide`) and `build_deny_reason`; Test `tests/test_cloud_agent_intercept.py`; regenerate `portable/`

- In `decide()`, after `mode == "paid"` returns and BEFORE the fallback-mark block: when `mode in ("free-first","free-only")`, call `fa_paid_grant.use_grant(session_id, tool_name, tool_input.get("model"))` inside `try/except → None`. `("allow", _)` → return None; `("deny", reason)` → deny with that reason prepended to the normal deny text; `None` → existing behaviour. Import `fa_paid_grant` in the same guarded `try` as `fm`.
- `build_deny_reason` tail gains ONE line (both modes): `If the USER explicitly asked for paid agents: python3 "<root>/bin/fa_paid_grant.py" --quote '<their exact words>' [--model M --calls N] — or --plan <plan> for an airtight plan's paid-subagents row. Never paraphrase the quote.`
- [ ] Tests through the real hook (extend the existing `Hook` class): `test_grant_lets_agent_through_free_first`;
  `test_grant_overrides_free_only`; `test_other_session_still_denied`; `test_filtered_grant_wrong_model_denied_with_hint`;
  `test_workflow_through_under_grant`; `test_deny_text_names_grant_cli`; `--self-test` gains one grant case.
- [ ] `python3 scripts/build-portable.py`; `pytest tests/test_portable*.py -q` green.
- [ ] Mutation: make `use_grant` ignore session id → `test_other_session_still_denied` RED; restore.
- [ ] Commit `feat(grant): intercept honours per-session paid grants`.

### Task 5: milestone QC — free:dispatch

- [ ] Brief (brief-the-delegate) an out-of-family dispatch with the spec, `bin/fa_paid_grant.py`, the hook diff and the
  four test files attached: "Which spec requirement or Review Focus line is not actually proven by these tests? Propose
  one concrete mutation per gap that the suite would NOT catch." Announce route + first rung; report `model_used`/`family`.
- [ ] Run each proposed mutation; any that stays GREEN → add the missing test (RED→GREEN), commit `test(grant): QC gaps`.
- **Receipt:** model_used, mutations tried, which went red.

### Task 6: lasting-plans authority row — cloud:not worth offloading (one line in another repo)

- [ ] `git -C ~/ClaudeWorkspace/lasting-plans status --porcelain` → empty; worktree `~/ClaudeWorkspace/lp-paid-row` on `feat/paid-subagents-row`.
- [ ] In `skills/plan-airtight/references/plan-template.md` authority-matrix table add a row:
  `| Paid subagents (Sonnet/Opus…) | permission needed — only on the user's explicit request | paid-subagents: allowed [model: M] [calls: N (estimated minimum)] — source-session: <sid> — "<user's verbatim words>"; executor arms it with free-agents' fa_paid_grant.py --plan |`.
  The calls part is optional; if set, it is an estimate the tool buffers.
- [ ] Bump lasting-plans version on every surface its repo lists (its own CHANGELOG + manifest); commit.

### Task 7: docs + version — free:dispatch (draft CHANGELOG entry from the diff), executor reviews

- [ ] Draft the `## [0.81.0] — <date> — per-session paid-agent grant` CHANGELOG entry via dispatch; executor edits it until
  every claim maps to a test name.
- [ ] Bump versions with `rtc-ship.sh --bump-versions` (runs `.rtc/post-bump.sh` → portable rebuilt); skill `offload` /
  README line naming the grant as the session-scoped alternative to `set route agent paid`.
- [ ] Update `.claude/rules/dev-local-llm-plugin-idea.md` paragraph "User grants a PAID-subagent exception" in the canonical checkout's rule file (git-excluded, never ships) to point at the grant.
- [ ] Commit `chore(0.81.0): changelog + version surfaces`.

### Task 8: gate + stop at the boundary — cloud:release-permission (needs the user's answer)

- [ ] `pytest -n auto -q > /tmp/pg-full.log 2>&1; echo EXIT:$?` → compare FAILED set with the Phase 0 baseline; new failures = stop and fix.
- [ ] Whole-branch review (executing-plans' final review). Push both feature branches.
- [ ] Ask the matrix question. STOP.
- [ ] Closing: `lasting-plans complete "docs/superpowers/plans/2026-12-12-paid-agent-grant.md"`.

---

## Adversarial review

- Quote check passes on hook-injected text → model self-grants from a reminder that says "sonnet agents" → guard bypassed → strip reminders, skip `isMeta` → Task 2 tests.
- Grant read from `~/.claude/projects` in tests → green on the dev box, red elsewhere / reads real state → `FA_TRANSCRIPTS_DIR` in every test → test review.
- Portable copy not rebuilt → installed users get the old hook → `test_portable` + pre-flight.
- Hook exception in grant path blocks every Agent call → wrap in try → existing fail-open tests stay green.
- Cap bypassed via Workflow → accepted shortcut, logged; named in CHANGELOG.

## 🚫 Do-not list

- **DON'T** edit or branch in `~/ClaudeWorkspace/free-agents` → **INSTEAD** the worktree `la-paid-grant` → **DETECT** Phase 0 + Task 8 `rev-parse --abbrev-ref HEAD` = `main` in the canonical checkout → **AT** Phase 0, Task 8.
- **DON'T** let any test read real `~/.claude/projects` or `~/.claude/free-agents` → **INSTEAD** temp dirs via `FA_TRANSCRIPTS_DIR`/`FA_FALLBACK_MARK_DIR` → **DETECT** run Task 1–4 tests with `HOME` set to an empty temp dir: still green → **AT** Tasks 1–4.
- **DON'T** count a quote found anywhere in the jsonl (`grep` the file) → **INSTEAD** `user_texts()` record-level parsing → **DETECT** `test_quote_only_in_assistant_text_refused` + its mutation → **AT** Task 2.
- **DON'T** run `set route agent paid` or touch settings.json to test → **INSTEAD** hook subprocess with temp `CLAUDE_CONFIG_DIR` → **DETECT** `git diff` of `~/.claude/settings.json` empty at Task 8 → **AT** Task 4, 8.
- **DON'T** merge, tag or release → **INSTEAD** ask the matrix question → **DETECT** `git -C ~/ClaudeWorkspace/free-agents log -1 --oneline` unchanged from Phase 0 → **AT** Task 8.

**Plan-level false success:** every test green while a real session's Agent call is still denied (e.g. the hook reads `session_id` under a different key than the CLI writes). **Ruled out by:** Task 8 — a dogfood after ship (only with permission): arm a grant in a real session with a real quote and see one `Agent` call with `model: haiku` pass, plus `grants.log` line.

## Final delivery questions

Implemented vs planned? Which receipts ran? Canonical checkout untouched? Stopped at the push boundary? Each Do-not DETECT run? QC `model_used`?
