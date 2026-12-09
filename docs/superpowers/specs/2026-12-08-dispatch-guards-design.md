# Dispatch guards — fail fast, never substitute silently, never write a lane off by accident

**Status:** design approved by the user 2026-12-08 (six points below). Next: implementation plan.
**Origin:** memory-index playbook run 8 (session e77fb81b), where every failure shape below happened in
one session. Evidence: `~/.cache/memcls/run-20261208/` (`shorten.log`, `shorten/err-*.txt`,
`qc-err.txt`, `qc-glm-err.txt`).

## Intent and why

free-agents users should not have to rediscover these failures. Today the protection lives in one
user's memory notes; it must live in free-agents itself — code, config defaults, skills, the
SessionStart primer — so every installation gets it.

## The failure shapes (all observed 2026-12-08)

| # | Shape | Observed |
|---|---|---|
| A | A caller's tight cap overrides the machine tier (`FA_DISPATCH_TIMEOUT_TIER=patient`) and a slow-but-working lane is written off as incapable | 420 s per-attempt cap → 8/12 batches "timed out", misread as "lanes can't take 14 KB batches" |
| B | Liveness (a ping's latency) is treated as capability, and even used to pick a reviewer | Step 5 / Mistral answer "OK" in seconds, then time out on batches; QC lane picked by ping speed |
| C | A pinned lane is silently substituted: `run()` always passes `local_fallback=True` (`bin/free-agent-tool.py` ~L1149), so after the pinned lane fails, csl-registered locals answer under the requested name; nobody checks `model_used` | GLM 429 in 1 s → 13 local attempts; a GPT-OSS answer was taken as "the QC" |
| D | A local server replies `{"detail": "model loading"}`; `_local_chat` (~L418-439) raises "Failed to parse response" instead of waiting; readiness (`wait_ready` in `local-llm-hotswap.sh`) polls `/v1/models`, which answers 200 before the model is loaded | 10 of 13 local attempts |
| E | `local-llm-hotswap.sh` prints `Preflight warmup OK … SUCCESS_PORT=800x`, then exits 1; the caller trusts the exit code | 2 vLLM attempts |
| F | The first real error is in stderr within seconds, but nothing wakes the caller until the process exits (12 min; 5 h overnight); a watcher that matches "anything happened" cannot tell failure from success | QC run; overnight rewrite run |

Also: "✓ available" in `--list` means configured + on disk, not "answers correctly" (local DeepSeek
has no recent verified generation; NVIDIA DeepSeek V4.1 Flash is EOL, already in
`config/broken-nvidia-models.json`). And role tags reorder the ladder: `candidates()` (~L675) puts
every role-matching entry before every other one, so an uncurated tag can skip a proven model
(2026-11-05: `operator` skipped DeepSeek/Nemotron, leaving the smallest local model).

## Goals

1. **Fail fast on real errors (F — top priority).** The dispatch tool emits a fixed, documented status
   line per event that a watcher can key on, distinguishing FAILED (lane + error class) from DONE
   (served-by lane). free-agents ships a ready watcher recipe/flag for it, so callers stop hand-rolling
   regexes, and the watcher's verdict says which it was. Long timeouts remain only as the hang backstop.
2. **Caps never quietly write a lane off (A).** A caller cap below the machine tier stays ALLOWED but
   is flagged loudly (stderr at start + in the envelope), and every timeout result names the cap that
   cut it ("cut at caller cap 420 s; tier allows 1800 s"). *Builder's call made by the designer:*
   allowed-but-flagged, not refused (user approved the plan containing this proposal).
3. **Liveness ≠ capability (B).** Probes report liveness only. Each curated ladder entry carries a
   "last verified" record (date, payload size, outcome of a REAL generation); `--list` shows
   "unverified since <date>" instead of a bare ✓.
4. **No silent substitution (C).**
   - The curated ladder order (`config/dispatch-preferences.json`) is the authority on quality. Role
     tags stop reordering it.
   - Hard capability facts filter (can run a tool session, context size, rate limits such as Groq's
     8k TPM vs payload size).
   - Task-specific exceptions exist only where the user curated one, each with its evidence. Today
     exactly one: **QC/review → GLM 5.3 Flash above Mistral Large 4** (evidence: ri-picked-up-92 QC
     verdict; GLM runs full tool sessions, e.g. `/code-review:code-review`). For stateless dispatches
     Gemini stays first while its quota lasts.
   - Two pools: the curated ladder (proven) and the auto-generated csl locals (unvetted). Walking down
     the ladder is always fine. Crossing into the unvetted pool: on as last resort for an ordinary
     dispatch; OFF when the caller named its lanes, unless it opts in.
   - The envelope always records: requested lanes, served-by, pool, substituted (bool).
5. **Locals load before they are judged (D/E).** `model loading` → bounded wait/poll, not failure.
   Readiness = a real minimal generation, not `/v1/models`. Trace and fix the hotswap exit-1-after-success.
6. **Ladder hygiene.** Remove Nemotron 3 Ultra from the runtime ladder (user decision 2026-12-07,
   evidence ri-picked-up-92; waypoint `remove-nvidia-nemotron-ultra`) as a curated exclusion entry
   with its reason. Phase 0 runs a real generation on every ladder entry (settles local DeepSeek); its
   results become the first "last verified" records.

## Non-goals

- The NVIDIA API model tournament (separate project, waypoint `nvidia-model-tournament-find`; it runs
  AFTER this so its scores are honest).
- Re-ranking the overall ladder (it "usually holds up quite well", user).
- Changing the user's personal `~/.cache/memcls` runners (they adopt the new contract later).

## Anti-goals (would be failure even if it technically works)

- A guard that WARNS where it must refuse, or refuses where the user wanted fallback (local fallback
  remains valid for ordinary dispatches).
- A substitution that is visible only if the caller remembers to look.
- Breaking existing envelope consumers: add fields, never rename/remove `content`, `model_used`,
  `route`, `attempts`.
- Machine-specific paths or aliases in shipped code/config (portable-repos playbook); per-machine
  ladder entries stay in `config.local.sh` / overlays.

## Constraints

- The canonical checkout's `config.local.sh` is LIVE; ladder/runtime changes land on `main` via the
  normal ship loop (rtc-ship from a worktree), never by switching the canonical checkout's branch.
- Never stop/restart endpoints serving sessions (proxy band 4141-4190, ports 8000-8010) in tests or
  Phase 0; Phase 0 locals use one-shot holders and `la-evict.sh --tier 0` after.
- Tests never read real machine state (conftest fences `LA_USER_STATE_DIR`); every guard gets a
  test seen RED first and a planted-positive for each negative claim.
- The 2026-11-18 decision "caller override is authoritative" (~L1033) is revised, not deleted: the
  override is still honoured; what changes is that it is announced and named in the verdict.
- Phase 0 dispatches use the machine tier (no tight overrides) plus the fail-fast watcher.

## Approaches considered (substitution — the decision that shaped the rest)

1. *Pinned means pinned* — simple, but every caller must remember to opt in to fallback.
2. *Fallback stays, loud envelope* — nothing lost, but relies on every caller checking.
3. *Role decides* — rejected in its role-tag form: the tags were never consciously curated per model,
   and role-first ordering has already skipped proven models for inferior ones.
**Chosen:** the curated ladder decides (with capability filters and curated task exceptions), the
proven/unvetted pool boundary is the substitution line, and the envelope is always loud (2's
envelope + a fixed boundary).

## Surfaces to update

`bin/free-agent-tool.py` (status lines, cap flagging, candidates()/run() pool + exceptions,
`_local_chat` loading wait, envelope fields, `--list` verification column);
`bin/local-llm-hotswap.sh` (readiness by generation, exit-code bug);
`config/dispatch-preferences.json` (task exception, Nemotron exclusion, verification records or a
sibling state file); `bin/watch-until` or a free-agents wrapper (shipped fail-fast recipe with
distinct verdicts); skills `offload`, `verify-delegated-work`, `brief-the-delegate` (check
served-by/pool; never pick by ping; never tighten caps for durable work); the SessionStart primer
(one terse line per shape); tests per shape; CHANGELOG.

## Builder-check answers (2026-12-08, GLM 5.3 Flash review; designer's calls marked)

1. **Role tags (designer's call).** Two meanings are split. The REQUEST role (the task kind a caller
   asks for; callers already send e.g. `validator` for QC) stays an input and keys the curated QC
   exception. The MODEL role tags stop influencing order. "Can run a full tool session" becomes a new
   curated capability field on the entry, not derived from tags.
2. **Phase 0 failures (designer's call).** Never auto-remove a lane: a failed real generation marks
   the entry "failed since <date>" and is reported to the user. Removal/exclusion is the user's
   curated decision (consistent with the "no re-ranking" non-goal).
3. **"Last verified" write policy (designer's call).** Every successful real dispatch updates the
   record (machine-local state, outside the repo). A lane counts as verified only up to the LARGEST
   payload it has succeeded on; it shows "unverified since <date>" after N days without a success
   (N left to the builder, documented and test-pinned).
4. **Watcher semantics (designer's call).** Notify-only — it never kills the dispatch. A lane failure
   is an EVENT; the final verdict is FAILED only when no lane answered (or a pinned dispatch reached
   the pool boundary). Fail-fast for pinned dispatches comes from the pool boundary itself: the
   dispatch ends instead of crossing into the unvetted locals.
5. **Callers relying on silent fallback (designer's call).** Plan Phase 0 greps every caller of
   `free-agent-tool.py`. Default: hard cutover with a CHANGELOG migration note + an explicit opt-in
   flag — a caller depending on silent substitution is the defect being fixed.
6. **Status-line stream (answered by the project).** stderr: the tool's `free-agents: …` progress
   lines already go there; stdout stays the envelope only.
7. **Gemini quota — SUPERSEDED by user decision R1 (2026-12-09T01:29:00Z, verified in source
   transcript e77fb81b).** The old 0.62.0 C7 capacity-weighted spread (which randomly promoted
   lower entries whenever headrooms differed) is REMOVED from `candidates()`. Now only a provider
   that is actually throttled — active 429 cooldown (`load_detected`) or headroom ≤ 0.05 — is
   demoted, behind the unthrottled entries, per provider ROUTE. The demotion is transient:
   re-evaluated from live throttle state on every dispatch, never persisted; when the throttle
   ends the provider returns to its curated slot. Otherwise the curated order holds exactly —
   no random promotion, and Gemini keeps its curated first slot while its quota lasts.
8. **Hotswap exit-1-after-success (designer's call).** The plan's task starts with a reproduction
   step; if it does not reproduce on demand it is split from the readiness work into its own release.

Evidence from the check itself: the ladder walk behaved as designed (Gemini 503 → Mistral Large 4 timed
out at the full 1800 s patient cap → OpenRouter 402 → GLM answered) — some lane limits are real, not
only cap artifacts.

## Left to the builder

- Exact status-line grammar and envelope field names (must be documented and test-pinned).
- Where "last verified" records live (prefs file vs a sibling state file outside the repo) —
  decide by portability: machine-specific results must not ship in the repo.
- The bounded wait for `model loading` (duration, poll interval) and how readiness generation is sized.
- Whether the fail-fast recipe is a `free-agent-tool.py --watch` flag, a wrapper, or a documented
  `watch-until` invocation — it must be one command a caller can copy.
- Release slicing (one release or several).
