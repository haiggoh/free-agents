# Per-session paid-agent grant — design (2026-12-12, rev 3)

## Intent
On a paid session the Agent/Workflow guard (`hooks/cloud-agent-intercept.py`) redirects native
subagents to free lanes. The only bypass today is `cloud_session_env.py set route agent paid`,
which lives in `settings.json` env and therefore disables the guard for EVERY session at once.
The user wants a temporary bridge: when THEY explicitly ask for Sonnet (or other paid) agents —
in chat, or for a multi-agent setup in an airtight plan — only THAT session may use them.

## Goals / non-goals / anti-goals
- Goal: a grant scoped to one `session_id`, armed only by the user's own words (proven).
- Goal (user, rev 2): **wiggle room** — unforeseen complications may take more turns than planned;
  quality is why the exemption exists, so the grant must not run dry mid-task.
- Goal (user, rev 2): arming from an airtight plan is IN scope now.
- Non-goal: a csl menu entry; auto-detecting intent from every prompt.
- Anti-goals: anything the guarded model can arm on its own initiative (no provenance check);
  a grant leaking into other sessions; a tight call/time budget that forces a fall back to free
  lanes in the middle of quality-critical work.

## Approaches (user picked A, 2026-12-12)
- **A — quoted request, verified against a transcript (picked).**
- B — fixed trigger phrase read by a UserPromptSubmit hook.
- (rejected) a settings.json flag per session — settings env is global by construction.

## Design
1. **CLI `bin/fa-paid-grant.py`** (with `--help`):
   `--quote "<verbatim user words>" [--model M] [--calls N] [--idle-hours H]`, plus
   `--plan <plan.md>`, `--show`, `--revoke`.
   **Bounds (rev 3):** the grant ends when the session ends, on `--revoke`, or after
   `--idle-hours` (default 4) with NO paid call — a sliding window, every granted call pushes the
   expiry forward. **A call cap is OPTIONAL — capped and uncapped are both legitimate**; the
   arming session (chat or planning) chooses. When it caps, `--calls N` is the ESTIMATED MINIMUM
   and the CLI stores `max(2N, N+4)` — the generous headroom is built in, not remembered — and
   prints both numbers. A user-stated exact number ("just two sonnet agents") uses `--calls-exact N`
   instead, no buffer. A cap may be per model (`--model sonnet --calls 3 --model opus --calls 1`).
   When a cap runs out, the deny reason says so and that re-arming with the same verified quote
   is allowed (logged) — the cap is a checkpoint, not a wall. No hard maximums. Invalid values
   abort loudly.
2. **Provenance — chat route** (all must hold, else exit non-zero with the reason):
   - `CLAUDE_CODE_SESSION_ID` set; transcript `~/.claude/projects/*/<sid>.jsonl` found.
   - A `"type":"user"` record (or `queue-operation`) whose OWN text — string content or `text`
     blocks, never `tool_result` — contains the quote (whitespace-normalised, case-insensitive).
   - Quote ≥ 12 chars, names paid agents (`sonnet|opus|haiku|fable|paid (sub)?agents?|native
     agents?|claude subagents?`), and contains no negation (`no|not|don't|never|without|avoid`).
     shortcut: keyword + negation regex, not intent parsing — upgrade if it misfires on real quotes.
3. **Provenance — plan route (`--plan`)**: the plan's authority matrix carries a row
   `paid-subagents: allowed [model: M] [calls: N (estimated minimum)] — source-session: <sid> — "<verbatim user words>"`
   (`calls` optional, buffered the same way as `--calls`).
   The CLI verifies that quote in the SOURCE session's transcript (same checks as 2), so a plan
   written in one session and executed by another (handover, successor) still traces to the user.
   The grant is written for the EXECUTING session (`CLAUDE_CODE_SESSION_ID`). plan-airtight gains
   the row's format in its authority-matrix guidance (separate repo: lasting-plans — a one-line
   addition, shipped alongside).
4. **Grant file** `<mark_dir>/<sid>.grant.json` (same dir as `fa_fallback_mark`):
   `{session_id, source, quote, models: {M: calls_left|null} | null (any model), estimate|null, idle_s, last_used_at, granted_at}`.
5. **Hook**: in `decide()`, after mode resolution and before the deny, on `free-first` and
   `free-only` (the user's explicit request is the newer decision): valid grant for this session
   + matching call → update `last_used_at` (and `calls_left` when capped) under `fcntl.flock`,
   pass through. Matching (rev 2): **Workflow is allowed under any grant** — it is the multi-agent
   case the bridge exists for; a model filter applies to Agent calls only (a Workflow's inner
   models are set by its script, which the hook cannot see). An Agent call under a model-filtered
   grant whose `model` differs is denied with "pass model: <m>". Any grant error → no grant
   (normal guard behaviour); the hook's overall fail-open stays as is.
6. **Visibility**: every granted call is logged one line to `<mark_dir>/grants.log`
   (session, tool, model, source) so paid use under a grant is auditable afterwards; the deny
   reason gains one line naming both arming routes — never paraphrase the quote.
7. Tests: provenance pass / quote only in assistant text / negation / other session's quote
   (chat route) / plan row with valid and forged source quote / sliding idle expiry / uncapped grant / buffered cap max(2N,N+4) / --calls-exact unbuffered / per-model caps / re-arm after cap /
   model filter on Agent / Workflow under a filtered grant / other session unaffected. Mutation-check
   the provenance tests. Portable copy rebuilt; version bump + CHANGELOG.

## Left to the builder
Exact module split (grant logic may live in `fa_fallback_mark.py` or a sibling), message wording.

## Rev 4 — QC dispatch findings (2026-12-12, out-of-family validator, stepfun)
Clarifications the implementation now pins (each with a mutation-proven test):
- §2 "never `tool_result`" means MODEL-AUTHORED tool output. An AskUserQuestion ANSWER
  (`toolUseResult.answers` on a record that also has `questions`) is the user's own typed
  words and DOES count; `queue-operation` content counts.
- Negation is checked on the quote AND on the containing user message, so a negated sentence
  ("don't use sonnet agents …") cannot donate a non-negated substring quote.
- Env: `FA_TRANSCRIPTS_DIR` is an INPUT — set-but-missing aborts with exit 2.
  `FA_FALLBACK_MARK_DIR` is the plugin's OWN state dir (same as the fallback mark's) and is
  created on demand.
