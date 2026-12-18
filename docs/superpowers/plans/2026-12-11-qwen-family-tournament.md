# Qwen-Family Tournament Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: superpowers:executing-plans (native: the session that wrote this executes every task, then one final review). Steps use checkbox (`- [ ]`) syntax.

**Goal:** Rank every Qwen-family model we have (plus Qwen4-35B-A3B and two re-downloaded 80Bs) on graded local tests and a real session trial, decide keep/supersede per model, write per-model infobox text from our findings + public benchmarks, and free disk from genuinely inferior ones.

**Architecture:** Extend `bin/tournament-dispatch.py` (Stage A smoke; already launches/kills one model at a time on a scratch port) with a `--suite` Stage B: a frozen, deterministically graded task set plus perf probes, run while the model is served. The top 3 then drive a real local Claude Code session on a fixture repo. Verdicts use the 2026-08-20 addendum's two lanes and disposition vocabulary.

**Tech Stack:** Python 3 stdlib, Rapid-MLX (resolved via `config-lib.sh`), pytest, `install/download-models.sh`.

**Spec:** this conversation (user, 2026-12-11) + `~/.claude/plans/Addendum — Expanded Tournament Candidates, Dual Deployment Lanes, and Reversible SSD Space Reclamation (2026-08-20).md`.

**Playbook:** `_PLAYBOOKS/Playbook-milestone-qc-offload-test-proof.md` (milestone QC, Task 5 + Task 9) — found by `ls ~/.claude/plans/_PLAYBOOKS/ | grep -i -e tournament -e model -e bench -e qc -e disk -e download`; no tournament/model-eval playbook exists.

**Routing:** local model runs are $0 compute on this machine; drafting the task set (Task 3) and the public-benchmark extraction (Task 8) go `free:dispatch`; the rest is small exact edits or needs this window's approvals.

## RESUME STATE (2026-12-13 02:40 CET — paused for a reboot at the user's request)

User 2026-12-13: "please don't run the actual tournament model runs from this session. I'd like to pick that work up after a reboot." No model run has produced results yet; the one end-to-end `--suite` attempt (agents-a1-kimi) was stopped before its server loaded.

- Branch `feat/qwen4-35b-a3b-catalog` in worktree `~/ClaudeWorkspace/.wt/fa-qwen4`, rebased on origin/main 2026-12-13, NOT pushed (user: don't ship yet).
- DONE: Task 0 (preflight; route for Task 7 = `bin/launch-claude-agent.sh <alias> [effort] -- -p "<prompt>" --output-format json`, added + tested this session), Task 1 deletion (mistral-small4-q4q5, user yes, room-making only — waypoint `re-download-large-models`), Qwen3-Coder-Next download (complete), Tasks 2-5 code (commits f030e331..8c62a701), suite FROZEN (sha below).
- DONE 02:41: Qwen3-Next-80B-A3B-Thinking download finished, `Validation PASSED` (42 GiB, 10 shards; 104 GB free after). The resume line below is now only needed if the directory goes missing. (Was: interrupted at ~27 of 42 GiB.) Resume: `cd ~/ClaudeWorkspace/.wt/fa-qwen4 && ./install/download-models.sh --select qwen3-next-80b-thinking-4bit --headroom-gb 30` — require `Validation PASSED`.
- DONE 2026-12-15 — QC M1 TRIAGED (GLM 5.3 Flash review checked mechanically; harness `~/.claude/logs/tournament-qwen-2026-12/mutation_check.py`, result `qc-m1-mutations-2026-12-15.out`: 20/20 mutants compile and go RED by their asserting test, each baseline green first). ACCEPTED + fixed test-first: tasks.json had no test (now shape + sha pin + GOLDEN keys independent of the file); tool loop/`_lookup`, `decode_tok_s`, full `raw`, `main()`/`--suite`/results.json, low-memory skip, thinking/parser pins, SUITE_TASKS path all now asserted; json_exact string normalisation (code); `raw` no longer truncated (code); reason-03 fault was inert at cycle 5 -> cycle 7 (re-freeze, see Task 3). Own catch while proving: my first two-sided test built its "good" answer from the key under test (mutation survived) -> GOLDEN table. REBUTTED with evidence: (a) "rapid flags may be rejected" — the 2026-12-13 e2e smoke loaded qwen36-35b-a3b on real Rapid with exactly this argv; (b) "32K longctx exceeds max_model_len" — same smoke scored longctx=1.00 incl. longctx-03 (32K); (c) "13 dirs exactly one rapid entry" — plan intends thinking variants, the test encodes one NON-thinking entry per dir; (d) partial credit vs binary — plan says score 0..1, grader tests pin it; (e) rapid_parser `qwen` for dense — registry deliberately runs qwen3_coder_xml for the whole field as one TEST CANDIDATE, now pinned; (f) "load-failed" token — plan text corrected to the implemented `FAILED_to_start`; (g) extract-01 "Room 405" / longctx-03 "03:40" fairness — the literal is in the source text and the prompt, not changed. REVIEW ERRORS found: it quoted a test string that does not exist (`" ajusokes…7731…Ӗ"`), cited the superseded sha `54cfef93`, claimed `peak_wired_sys_gb` was never asserted (it is), and said the fault is inert "for any cycle" (it diverges at cycle 6). OPEN, not widened: agentworld + Ornith chat templates carry `enable_thinking` but run non-thinking only.
- PAUSED 2026-12-15 02:39 (user: postpone the in-depth run to after the next reboot if disk is tight): Task 6 was launched at 02:36 and stopped within ~3 min on the first model (qwen-3.6-operator-rapid), no result written; free disk read 28 GiB at start, 11 GiB (100%) when stopped — cause not yet identified (not verified to be this run). RESUME: free disk first (`df -h ~`), then `./bin/tournament-dispatch.py --field qwen --suite --include-large --scratch-port 8021 > ~/.claude/logs/tournament-qwen-2026-12/task6-run.log 2>&1`. Do not start with <30 GiB free.
- DONE 2026-12-15: dead-server wait fixed (`wait_ready(..., proc)` returns at once when the launched server exited; test pins <5 s vs READY_TIMEOUT); perf now `--perf-runs 3` default: median + [min,max] per ctx, every sample + 1-min load average kept (`perf_probe_repeated`).
- (historical) Milestone QC M1 (Task 5) — REVIEW RECEIVED 02:37 (GLM 5.3 Flash, zhipu; 51 KB, ~51 WEAK/UNPROVEN/DECLARED-ONLY mentions): `~/.claude/logs/tournament-qwen-2026-12/qc-m1-review.md`, UNTRIAGED. Check every finding mechanically before acting (free reviewers' labels can be wholesale wrong — memory free-agent-dispatch-interface); run each proposed mutation (must go RED, compile-check the mutant, confirm the RED is the asserting test). Fallback only if that file is lost: if `~/.claude/logs/tournament-qwen-2026-12/qc-m1-review.md` is absent, re-dispatch: `python3 bin/free-agent-tool.py < ~/.claude/logs/tournament-qwen-2026-12/qc-m1-dispatch-task.json` (its `files` list names `/tmp/fq4-qc/plan-tasks-2-5.md` — repoint that entry to `~/.claude/logs/tournament-qwen-2026-12/plan-tasks-2-5.md`). Apply every proposed mutation (must go RED) before Task 6.
- FINDING (first field result): agents-a1-kimi (`Qwen3_5ForCausalLM`, `qwen3_5_text`) is REFUSED by Rapid-MLX (mlx-lm 0.31.3: "no loader") within 4 s — record as `load-failed`; log kept as `agents-a1-kimi-rapid-refusal.log`. The stopped 02:31 run lost nothing: it was only waiting out READY_TIMEOUT on the dead server.
- DONE 02:44: e2e smoke on qwen36-35b-a3b — pipeline works against real Rapid (load 43 s, 20/20 tasks executed, perf to 32K: 90/79/57 tok/s, TTFT 2.8/10.3/16.3 s). It found 2 harness bugs, both fixed test-first: extract-02 key (above) and memory (RSS read a flat 8.0 GB → added peak_wired_sys_gb). tools-04 = 0.00 is a GENUINE model failure (invented artifact ids after call 1). RE-RUN 02:50 under 017220a1 CONFIRMS both fixes live (extract 1.00; wired 29.1/30.9/32.0 GB at 4K/16K/32K vs RSS flat 8.2) and that SCORES repeat exactly (tools-04 failed identically) — but SPEED does not: 4K decode 90 → 69 tok/s, load 43 → 70 s between identical runs (~25%). OPEN before Task 6: one speed sample is not a property — run perf_probe ≥3× per model (report median + range) or treat tok/s as coarse bands, never as a tie-breaker on a single sample; also note what else ran on the machine during each probe. Log: `~/.claude/logs/tournament-qwen-2026-12/e2e-smoke-qwen36-35b-a3b.log`. (proves the suite against real Rapid), then Task 6 `--field qwen --suite --include-large --scratch-port 8021`.
- DONE 2026-12-18 (takeover driver 545795a9 — actually GLM 5.3 Flash per proxy 4159 log; the nvidia-mistral-large4 route is EOL since 2026-12-15 and falls back): TARGETED RERUN MECHANISM built test-first for the user-approved rerun of truncated thinking tasks (user: "Yes, rerun them"). `tournament-dispatch.py --tasks <ids> --rerun-max-tokens N --rerun-timeout S` (validated: all three required, else exit; skips perf); `run_suite(only=...)` (unknown ids exit loudly; sha stays the frozen suite's); new `bin/tournament_merge.py` (ONLY `truncated` tasks replaceable, originals kept under `rerun.original`, by_category recomputed, inputs immutable); detached driver `~/.claude/logs/tournament-qwen-2026-12/run-reruns.sh` (idempotent per alias, waits out any live dispatch on the one scratch port). Proof: 42 tests green across the three files; mutation battery `qc-rerun-mutations-2026-12-18-run2.out`: 43/43 RED incl. 10 new [R] mutants (run1 caught one vacuous mutant of mine and two anchors stale from 689faa4d — both re-anchored). QC M2 review (independent cross-family dispatch, family_avoided=true): VERDICT SOUND, FINDINGS 0; its one real note (rm-before-cp kill window in the driver) checked against the code: worst case is one alias re-running, originals never touched — accepted. Route report: gemini 429 quota -> mistral 410 EOL -> openrouter 402 -> step5 500 -> laguna RAM-refused -> codestral 400 -> groq 413 -> served by local-kat-coder-optiq (envelope `qc-rerun-review-envelope.json`). 16 truncated tasks on 6 thinking entries queued for the 49152-token/3600 s rerun.
- DONE 2026-12-18 — QC M2 (mandatory milestone QC per `_PLAYBOOKS/Playbook-milestone-qc-offload-test-proof.md`; verification gate run alongside): TEST-focused dispatch over requirements R1-R5 returned VERDICT defects / 12 findings — served by **StepFun Step 5 Preview** (remote nvidia, family stepfun, substituted=false; ladder: gemini 429 quota → nvidia-mistral 410 EOL → openrouter 402 → step5 ok; avoid_family honored vs this session's GLM). Every finding checked against the real code before acting. **Fixed test-first (red → green):** D1 driver idempotency keyed on the intermediate (`rerun-`) not the deliverable (`merged-`) — a failed merge dropped the alias silently forever; now keys on merged-, retries, logs MERGE:$? — pinned by a test incl. the D1 failure-path retry scenario. D2 `tournament_merge.py` crashed TypeError on a suite-less rerun row (the `FAILED_to_start` shape, `suite: null`) instead of its contract's named exit — now a named ValueError and a CLI exit naming the offender. D3 `--tasks ""` was falsy and bypassed the guard into a FULL default-budget run — now `a.tasks is not None` + empty-id rejection. D4 the driver's results.json path was stamped once while dispatch stamps per invocation (UTC-midnight desync = a silently lost hour-scale rerun) — now picks the newest row and verifies the row's alias before copying, logging NO-MATCHING-RESULT on mismatch. Plus the reviewer's two named surviving mutations pinned by tests (`--tasks` without `--suite`; CLI merge refusal exit), the uncovered-truncation fixture (an uncovered cut-off survives and keeps its category partial), and the driver moved into the repo (`bin/tournament-reruns.sh`, worktree self-discovery, shellcheck clean) under a real subprocess contract test (`tests/test_tournament_rerun_driver.py`: argv on disk, idempotency + retry, byte-identical originals, alias guard, port wait). **Rebutted with evidence:** R5 (ranker) — the dispatch brief omitted `bin/tournament_rank.py`; its sha-pin / shared-category / exclusion contract is already covered by `tests/test_tournament_rank.py` and RED-proven by the [T] mutants in this battery, and the real ranker run over `task6-final-rows.json` today printed the sha header, the shared-category set and both kimi exclusions with reasons. **Proof:** 25/25 in the three files (`-rfE`, no skips), shellcheck clean, battery `qc-m2-mutations-run4.out` 49/49 RED incl. 6 new [QC] mutants (one being the original D1 bug itself), load 20.23. Run3 first caught two of my own gaps (a vacuous D1 test — fixed by the failure-path scenario, obs 0307; a stale anchor) before this clean run.
- DONE 2026-12-18 — Task 8 EXTRACTION (public benchmarks, first half; the comparison step waits for Task 9's verdicts): 11 HF cards fetched to `~/.claude/logs/tournament-qwen-2026-12/hf-cards/` (agentworld and the qwen36-text variant share the 80B and 35B base cards — neither has its own upstream repo, noted). Extraction dispatched (role=reasoner, avoid_family=zhipu; served by StepFun Step 5 Preview after gemini 429 quota / mistral 410 EOL / openrouter 402): **105 table rows across 8 cards** — unsloth Qwen3.6-27B 35, 80B Thinking 23, Bonsai 20, Ornith 13, KAT-6bit-XL 11, and 1 each for Coder-Next / Qwen3.8-27B / Qwen3.6-35B-A3B; **3 cards report no benchmarks** (KAT-Coder-OptiQ repack header, AtomicChat Qwen4, Agents-A1-kimi). Artifact: `task8-public-benchmarks-2026-12-18.md` (every row carries its quoted card line). I spot-checked 3 numbers against the raw card text myself — 80B MMLU-Pro 82.7, Ornith Terminal-Bench 2.1 67.8, Bonsai MMLU-Redux/MuSR 76.96 — all verbatim. The extraction's own counts (118 rows / 6 empty cards) disagree with its table (105 / 3): the table is the artifact, the counts are recorded, not used. Expected divergence to chase at Task 9: public tables rank the 80B and KAT far above the field while our smoke run ties 5 entries at 1.000 — the ceiling, not a contradiction, is the reason, and the harder suite (user's decision) is the instrument that separates them.
- DONE 2026-12-18 — Task 9 FIRST PASS (field table + verdicts, the parts that need no new runs): `docs/measurements/2026-12-qwen-tournament.md` — all 24 entries in measured order with per-category scores, tok/s, load, peak mem, suite wall, not-ok tallies; the thinking-mode verdict per pair; the 80B broken-tool-loop finding; the 3 gateway-504 tasks marked UNPROVEN; public anchors (Task 8) with the 3 spot-checked numbers; Lane-2 order asserted only BELOW the tied five; mechanical dispositions drafted (no entry meets the supersede rule; kimi is the only delete candidate). The session-trial column and the final ordering of the tied five stay open until the harder suite exists. The harder-suite v2 design was dispatched (free, cross-family) with the ceiling table + current tasks.json attached; its graders must be verified two-sided before any freeze (Task 3's procedure), and the field-wide rerun follows the freeze.
- Artifacts (durable): `~/.claude/logs/tournament-qwen-2026-12/` — suite draft brief, raw dispatch, verified draft, reference solutions, QC payload.

## Global Constraints

- Field (13): Qwen3.6-27B-UD-MLX-4bit, Qwen3.6-35B-A3B-4bit, qwen36-35b-a3b-mlx4-text, Qwen3.8-27B-4bit (+MTP), qwen-agentworld-4bit, Qwen4-35B-A3B-MLX-AD-4bit, KAT-Coder-V2.5-Dev-OptiQ-4bit, kat-v2.5-6bit-xl, Ornith-1.5-35B-A3B-MLX-4bit, agents-a1-kimi-bf16, Ternary-Bonsai-27B-mlx-2bit, Qwen3-Coder-Next-4bit, Qwen3-Next-80B-A3B-Thinking-4bit.
- THINKING IS PART OF THE TEST (user 2026-12-15): every model whose chat template has an `enable_thinking` switch (11 of 13) runs BOTH non-thinking and thinking — reasoning-reliant models are hamstrung with it off, others may shine without it, and which is true per model is an open question the run must answer, never assume. Exceptions: Qwen3-Coder-Next (no think support) and Qwen3-Next-80B-Thinking (always thinks). A thinking run gets max_tokens 16384 and a 1200 s request timeout; a cut-off at max_tokens is recorded `truncated`, not `wrong`. Each (model, mode) is its own ranked entry; verdicts name the better mode per model.
- Rapid-MLX for every model; a failed load is a recorded FINDING (recorded token: `status: FAILED_to_start` with `log_tail`; a server that exits at once is detected immediately, not after READY_TIMEOUT).
- Task set + weights committed and sha256 recorded BEFORE the first decisive run; every result carries the sha. A task change = new sha = all models re-run.
- Parser/runtime failures are scored separately from model failures; raw output kept.
- No promotion/retirement because a model is newest or wins one benchmark.
- Never touch ports 8000-8010 or 4141-4190; scratch port 8021.
- Deleting from `~/.models` needs the user's explicit yes per directory. Catalog rows are NEVER removed.
- Public benchmarks are read only AFTER local results exist (sanity check).
- Nothing ships until the user says so.

## Review Focus

1. Thinking tags emitted while `thinking=false` — graders strip `<think>…</think>` first (Task 3 test).
2. Fenced vs bare code/JSON answers — extraction accepts both (Task 3 test).
3. A load beyond free RAM — existing preflight SKIPS with a recorded reason, run continues (Task 6 log check).
4. A hung generation — per-request timeout records `timeout`, next task runs (Task 3 test).
5. 80B at 32K context near the RAM limit — perf probe records peak memory and stops at the first failing size without losing the model's other results (Task 4 test).

---

### Task 0: Preflight — `cloud:live-state (this window's ports/RAM/disk; checkable now)`

- [ ] Baseline to `~/.claude/logs/tournament-qwen-2026-12/preflight.txt`: `df -g ~/.models`, vm_stat free RAM, `curl` 8000-8010 + 8021 (list what answers, touch nothing), Rapid bin via `config-lib.sh`.
- [ ] Settle the Task 7 launch route by reading `bin/local-session.sh` (how it starts Rapid and sets `ANTHROPIC_BASE_URL`); write the exact headless command (`claude -p --strict-mcp-config --output-format json` with that env) into Task 7. If none works headless, Task 7 uses `launch-claude-session` and grades from the transcript.

### Task 1: Make room, re-download the 80Bs — `cloud:approval (per-directory deletion yes from the user in this window)`

- [ ] Copy `mistral-small4-q4q5`'s manifest (repo, revision, alias) into a new waypoint `re-download-temporarily-deleted-models` with the exact `download-models.sh --select` line, "after the Qwen cleanup frees space".
- [ ] After the user's yes: delete `~/.models/mistral-small4-q4q5` (163 GB); verify the `df` gain.
- [ ] Catalog rows for both 80Bs in the local catalog (`qwen3-coder-next-4bit` exists; add `qwen3-next-80b-thinking-4bit`, same 10-field schema). Download both in the background, `--headroom-gb 30`; require `Validation PASSED` for each.

### Task 2: Enter the field — `cloud:spec (11 exact registry rows)`

**Files:** Modify `bin/tournament-dispatch.py` (MODELS); Create `tests/test_tournament_models.py`.

- [ ] Failing test `test_models_registry_is_consistent`: aliases unique; `serve` ∈ {vllm, mlx_lm, rapid, omlx}; each entry has `dir`, `role`, `thinking`; each of the 13 field dirs appears in exactly one `serve="rapid"` entry.
- [ ] Add the 11 missing rapid entries: thinking `"true"` only where the model card says reasoning (Next-80B-Thinking; check agentworld, Ornith); `rapid_parser` candidate `qwen3_coder_xml` for MoE, `qwen` for dense, each marked TEST CANDIDATE. Drop "OPEN" from the Qwen4 role (it loaded 2026-12-11).
- [ ] Green; commit.

### Task 3: Stage B task set + graders — `free:dispatch (draft tasks + hidden tests, checkable by running them)`

**Files:** Create `bin/tournament_suite.py`, `config/tournament-suite/tasks.json`, `tests/test_tournament_suite.py`.

**Interfaces — Produces:** `run_suite(port: int, model_id: str, tasks_path: str, timeout_s: int = 300) -> dict` returning `{"suite_sha": str, "tasks": [{"id", "category", "score": 0..1, "status": "ok|wrong|timeout|parse-error|runtime-error", "latency_s", "out_tokens", "raw"}], "by_category": {cat: mean}}`; `grade(task: dict, text: str) -> tuple[float, str]`.

- [ ] Dispatch (free) a draft of 20 tasks in 5 categories, 4 each: `code` (write a function; grader runs hidden pytest in a temp dir, score = passed/total), `tools` (sequential dependent calls, parallel independent calls, malformed-call recovery, state carried across tool results — mock tool executor in the suite, score = correct final answer AND correct call sequence), `extract` (JSON against a schema, exact field match), `longctx` (needle at 4K/16K/32K + one multi-hop), `reason` (exact numeric/logic answers). Review every task by running its grader against a known-good and a known-bad answer.
- [ ] Failing tests: `test_grade_strips_think_tags`, `test_grade_accepts_fenced_and_bare`, `test_code_grader_counts_hidden_tests` (good=1.0, one-bug=partial, syntax error=0 `parse-error`), `test_timeout_recorded_and_next_task_runs` (fake server that hangs on task 1), `test_suite_sha_is_file_sha256`.
- [x] Implement; green. Commit the task set — this is the FREEZE; write its sha256 into this plan.
  **RE-FROZEN AGAIN 2026-12-15 (QC M1 triage): sha256 `c816c7cba98559424c5b4d7bf9782236f20e58c1c93acd2fe0c560bc61b768d2`** — reason-03 now asks for cycle 7: the stuck-at-0 fault is inert through cycle 5 (simulated: first divergence at cycle 6), so a model ignoring the fault scored the same; at cycle 7 the fault-aware answer is `101`, the fault-ignoring one `111` (key unchanged). Only the smoke ran under the previous sha; no decisive result is invalidated. `tests/test_tournament_suite.py::FROZEN_SHA` pins this value — a task change is a deliberate two-place edit.
  Previous freeze (superseded): sha256 `017220a1e18fcc7e76a21eb85057a3324066e2514be85df83f6376b77df942bf` — the qwen36-35b-a3b e2e smoke exposed MY key bug in extract-02 (quantity/unit_price flattened out of `item`; a schema-correct answer scored 0.67); nested expected objects now match as a subset. Superseded: `54cfef93…` (only the smoke ran under it; no decisive result invalidated). Drafted by Gemini 3.8 Flash (free dispatch, kwaipilot avoided); verified by me: 4 code tasks vs independent reference solutions, all 20 graders two-sided (correct=1.0, wrong=0). Corrected 2 wrong drafted keys (reason-02 34→36, reason-04 20→19), un-graded 3 free-text extract fields, made tools-03 not penalise a correct first call.

### Task 4: Perf probe — `cloud:spec (small, exact)`

**Files:** Modify `bin/tournament_suite.py`; test in `tests/test_tournament_suite.py`.
**Produces:** `perf_probe(port, model_id, server_pid, sizes=(4096, 16384, 32768)) -> list[{"ctx", "ttft_s", "decode_tok_s", "peak_mem_gb", "status"}]`.

- [ ] Failing test `test_perf_probe_stops_at_first_failing_size` (fake server errors at 16K → 4K ok, 16K failed, 32K absent, no exception).
- [ ] Implement: streamed request with a filler prompt of N tokens, TTFT = first content delta, decode rate over 256 output tokens; peak memory = max `footprint`/`ps -o rss` sampled each second for the server pid (wired/Metal noted if readable — RSS alone is known to under-report on MLX). Green; commit.

### Task 5: Wire `--suite` — `cloud:spec (one flag)`

- [ ] `tournament-dispatch.py --suite` runs `run_suite` + `perf_probe` after Stage A for each model while it is served, writes them into the model's result, then kills only what it launched. Results go to `~/.claude/logs/tournament-<UTCdate>/` as today. Test via `--only` against the fake server from Task 3. Commit.
- [ ] **Milestone QC (mandatory):** out-of-family `/offload` review of Tasks 2-5 diffs + the frozen task set per `_PLAYBOOKS/Playbook-milestone-qc-offload-test-proof.md`; every proposed mutation must go RED.

### Task 6: Run the field — `cloud:live-state (orchestration only — the model compute itself is local, $0; background run + watch-until)`

- [ ] `tournament-dispatch.py --suite --include-large --scratch-port 8021` in the background (80Bs are >40G). One verdict line per model in the log; on completion check every model has `suite_sha` == frozen sha or a recorded skip/load-failed reason.
- [ ] Per model, a with/without-thinking comparison table (category scores, tok/s, wall time, `truncated` counts) — the headline output of this task, since the right mode per model is unknown beforehand.
- [ ] Rank Lane 2 aggregate = mean of category scores (equal weights, frozen in Task 3) with tok/s and peak memory as tie-breaking columns; Lane 1 = per-category leader.

### Task 6b: One suite, every transport — ladder check (user 2026-12-16) — `cloud:spec (small exact tools; remote runs need free-API quota, attended)`

Goal: an apples-to-apples ranking across local models AND remote API models, for free sessions and dispatch offloads, to see whether the measured order matches the curated ladder (`config/dispatch-preferences.json` `order`) or strongly suggests revising it.
- Built (2026-12-16, tests + mutants in `tests/test_tournament_suite.py`, `tests/test_tournament_rank.py`): `tournament_suite.run_suite(..., api_base=, api_key=, ask=)` — the SAME frozen tasks/graders/sha over a local port, any OpenAI-compatible remote endpoint, or `dispatch_ask(entry_id)` (the real `dispatch_entry` of one ladder entry; stateless, so tool tasks are `skipped-needs-tools` and absent from `by_category`, never 0). `bin/suite-run.py` writes tournament-shaped rows; `bin/tournament_rank.py` ranks every row carrying the frozen sha on the categories ALL entries share (so no transport is penalised for a limit), then reports Spearman rho vs the ladder, per-entry moves (|delta| >= 2 big) and challengers. Advisory: it never edits the ladder.
- To run (after Task 6 finishes — local ladder entries share the GPU; remote ones are quota-bound): `bin/suite-run.py --via dispatch --entry gemini-3.8-flash --entry nvidia-mistral-large4 ...` then `bin/tournament_rank.py <task6 results.json> <suite-run results.json> --ladder config/dispatch-preferences.json --map local-kat-coder=kat-coder-rapid`.
- Known limits, stated up front: dispatch rows carry no finish_reason/out_tokens (a truncated answer cannot be told from a wrong one); a free provider's rate-limit failure is a non-result, not a 0 (re-run, do not rank); the suite is only as discriminating as its spread — if top models all score 1.00 the ranking is a tie, not an order (first Task 6 model scored 1.00 in every category), which would call for HARDER tasks (a new frozen sha, all models re-run), not for trusting the order.

> DECISION (user 2026-12-16): the CURRENT frozen suite (sha `c816c7cb…`) is the FIRST-RUN SMOKE TEST for the whole field — keep it unchanged. A harder, more discriminating suite (new frozen sha, all models re-run) is designed LATER, once every model has been smoke-tested on the existing tests. Ceiling scores (1.00 everywhere) in this run are expected smoke-test output, not a defect to fix now; they only mean the order among strong models is not yet informative.

### Task 7: Session trial for the top 3 — `cloud:live-state (drives local sessions on this machine's endpoint)`

**Files:** Create `tests/fixtures/tournament-session-repo/` (tiny Python package: 3 failing tests + a one-paragraph feature request in `TASK.md`).

- [ ] For each of the top 3 Lane-2 models: copy the fixture to a fresh `mktemp -d` under `/tmp`, run the Task 0 headless command with prompt "Read TASK.md, make all tests pass, do not edit tests", 30-min cap. Grade: pytest pass count, tests unmodified (`git diff --stat tests/` empty), wall time, turns, tool-call errors.

### Task 8: Public benchmark sanity check — `free:dispatch (extraction from model cards, checkable against the source text)`

- [ ] `curl` each model's HF card (and base-model card for fine-tunes) to files; dispatch extraction of reported benchmarks (name, score, setting) into one table. Spot-check 3 numbers against the card text myself.
- [ ] Flag every case where the public ordering contradicts ours by a wide margin; re-run that pair's suite once to rule out a runtime fault before believing either.

### Task 9: Verdicts + report — `cloud:final-judgment (keep/delete calls are this plan's security-critical output)`

- [ ] `docs/measurements/2026-12-qwen-tournament.md`: field table (arch dense/MoE, active params, size, load time, tok/s, peak mem, per-category scores, session-trial result, public benchmarks), Lane 2's five verdicts (quality-first, balanced, speed-first, default, fallback), Lane 1 role winners, and a disposition per model from the addendum vocabulary with a one-line reason. "Superseded" requires: another model at ≥ its score in EVERY category it leads AND no unique modality/role.
- [ ] Waypoint updates: tournament item gets the result pointer.

### Task 10: Infobox text — `cloud:spec (one data file + one renderer line)`

**Files:** Create `config/model-notes.json` (`{subdir: "one or two sentences"}`), Modify `bin/session_picker_model.py:1729` (`info_text`), catalog labels in `config/model-catalog.psv`; test in `tests/test_session_picker_pty.py` (`LocalInfoBox`).

- [ ] Failing test `test_info_box_shows_model_note`: highlighted Qwen4 row's info box contains its note text from `model-notes.json`; a model without a note renders exactly as today.
- [ ] Write notes for all 13 from Task 9 + Task 8 (what it is, what it won/lost here, when to pick it); `info_text` appends the note as the last line. Green; commit.

### Task 11: Disk cleanup — `cloud:approval (per-directory yes)`

- [ ] Present the `propose-deletion` list with sizes; delete only what the user approves; verify `df`.
- [ ] Then, space permitting, re-download `mistral-small4-q4q5` from the Task 1 waypoint and close it with evidence. Catalog rows of deleted models stay.

### Task 12: Ship — `cloud:approval (release gated on the user)`

- [ ] Only on the user's go: CHANGELOG, version bump via rtc-ship `--bump-versions`, full suite `pytest -n auto`, ship.
