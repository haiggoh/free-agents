# Qwen Family Tournament — field table (2026-12-18)

Frozen suite sha c816c7cb (20 tasks / 5 categories), post-rerun values. overall = mean of the entry's categories;
tok/s = median decode at 4K; load = server load time; peak = max wired memory; wall = suite seconds.
Rows in measured order. The five 1.000 entries are TIED AT THE CEILING — this suite cannot order them.

| # | entry | overall | code | tools | extract | longctx | reason | tok/s | load s | peak GB | wall s | not-ok |
| 1 | qwen38-27b | 1.0 | 1.0 | 1.0 | 1.0 | 1.0 | 1.0 | 20.3 | 20.7 | 16.3 | 579.0 | - |
| 2 | ornith-1.5-think | 1.0 | 1.0 | 1.0 | 1.0 | 1.0 | 1.0 | 162.9 | 30.6 | 8.3 | 320.0 | - |
| 3 | qwen4-35b-a3b-ad4-think | 1.0 | 1.0 | 1.0 | 1.0 | 1.0 | 1.0 | 80.1 | 31.1 | 9.8 | 266.0 | - |
| 4 | qwen-3.6-operator-rapid | 1.0 | 1.0 | 1.0 | 1.0 | 1.0 | 1.0 | 13.2 | 43.1 | 25.9 | 1188.0 | - |
| 5 | qwen4-35b-a3b-ad4 | 1.0 | 1.0 | 1.0 | 1.0 | 1.0 | 1.0 | 41.7 | 62.2 | 9.8 | 155.0 | - |
| 6 | ternary-bonsai-27b | 0.992 | 0.9583 | 1.0 | 1.0 | 1.0 | 1.0 | 36.8 | 27.0 | 8.5 | 606.0 | wrong=1 |
| 7 | kat-coder-rapid-think | 0.983 | 0.9167 | 1.0 | 1.0 | 1.0 | 1.0 | 86.8 | 13.2 | 9.9 | 108.0 | wrong=1 |
| 8 | kat-6bit-xl | 0.983 | 0.9167 | 1.0 | 1.0 | 1.0 | 1.0 | 63.6 | 14.8 | 12.7 | 125.0 | wrong=1 |
| 9 | kat-coder-rapid | 0.983 | 0.9167 | 1.0 | 1.0 | 1.0 | 1.0 | 83.9 | 25.3 | 9.8 | 107.0 | wrong=1 |
| 10 | ornith-1.5 | 0.958 | 0.7917 | 1.0 | 1.0 | 1.0 | 1.0 | 147.7 | 14.4 | 8.3 | 89.0 | wrong=1 |
| 11 | qwen3-coder-next | 0.958 | 0.7917 | 1.0 | 1.0 | 1.0 | 1.0 | 42.4 | 39.7 | 16.5 | 359.0 | wrong=1 |
| 12 | kat-6bit-xl-think | 0.95 | 1.0 | 1.0 | 1.0 | 1.0 | 0.75 | 77.1 | 12.5 | 12.7 | 150.0 | wrong=1 |
| 13 | qwen38-27b-think | 0.95 | 0.75 | 1.0 | 1.0 | 1.0 | 1.0 | 31.6 | 47.4 | 16.3 | 2788.0 | truncated=1 |
| 14 | qwen36-35b-a3b | 0.95 | 1.0 | 0.75 | 1.0 | 1.0 | 1.0 | 74.5 | 208.0 | 8.0 | 155.0 | wrong=1 |
| 15 | qwen-3.6-27b-think | 0.95 | 0.75 | 1.0 | 1.0 | 1.0 | 1.0 | 14.5 | 288.5 | 25.8 | 7702.0 | truncated=1 |
| 16 | qwen-agentworld-think | 0.933 | 0.9167 | 0.75 | 1.0 | 1.0 | 1.0 | 165.8 | 28.8 | 8.3 | 524.0 | wrong=2 |
| 17 | qwen36-35b-a3b-text | 0.933 | 0.9167 | 0.75 | 1.0 | 1.0 | 1.0 | 83.8 | 103.3 | 8.3 | 152.0 | wrong=2 |
| 18 | ternary-bonsai-27b-think | 0.9 | 1.0 | 1.0 | 1.0 | 1.0 | 0.5 | 13.3 | 8.3 | 8.7 | 5670.0 | truncated=2 |
| 19 | qwen-agentworld | 0.9 | 0.75 | 0.75 | 1.0 | 1.0 | 1.0 | 117.9 | 12.4 | 8.3 | 97.0 | wrong=2 |
| 20 | qwen3-next-80b-think | 0.867 | 0.7083 | 0.625 | 1.0 | 1.0 | 1.0 | 71.9 | 57.9 | 12.8 | 3665.0 | truncated=4,wrong=1 |
| 21 | qwen36-35b-a3b-text-think | 0.85 | 0.75 | 0.75 | 1.0 | 1.0 | 0.75 | 164.1 | 12.4 | 8.3 | 1319.0 | truncated=2,wrong=1 |
| 22 | qwen36-35b-a3b-think | 0.85 | 0.5 | 0.75 | 1.0 | 1.0 | 1.0 | 156.5 | 13.2 | 8.0 | 1586.0 | truncated=2,wrong=1 |
| 23 | agents-a1-kimi-think | — | — | — | — | — | — | — | — | — | — | **FAILED_to_start** (no suite) |
| 24 | agents-a1-kimi | — | — | — | — | — | — | — | — | — | — | **FAILED_to_start** (no suite) |

## Verified findings

- THINKING MODE (user's open question) — PARTLY answered; CORRECTED 2026-12-19 after an adversarial review of the first pass
  (which said "HURTS ... not token-cap artifacts"; that did not survive the raw rows). On this 20-task suite, one run each at
  temperature 0, a difference of one task is 0.05, i.e. noise-level. What the rows support: thinking did not make any model
  score higher except possibly ornith-1.5 (0.958->1.000, one task) and qwen-agentworld (0.900->0.933); it was neutral for
  kat-coder-rapid and qwen4-ad4 (ceiling); kat-6bit-xl's plain and think rows each have exactly ONE wrong answer (different tasks).
  The five lower think scores (qwen38-27b 1.000->0.950, qwen36-35b-a3b 0.950->0.850, qwen36-text 0.933->0.850, ternary-bonsai
  0.992->0.900, and 27b-think 0.900->0.950 after the 504 rerun) are NOT wrong answers: every lost point is a task still `truncated` at the 49,152-token
  rerun budget (3x the first cap) — the model had not finished (the former Rapid-504 rows were Rapid's own 1800 s timeout, see below).
  So the finding is "these thinking runs do not terminate within 49K tokens on some code/reason tasks" (an operational cost),
  NOT "thinking lowers answer quality"; whether they would finish and be right with an unbounded budget is unmeasured.
- Speed (tok/s) is NOT comparable across entries here: the perf probe's 1-minute load average ranged 2-4 (later entries) to
  14-33 (early entries, which overlapped parallel test suites), e.g. qwen36-35b-a3b plain 74 tok/s at load ~28 vs its think twin
  156 at load ~4. The earlier "think decodes faster (MTP on)" is unsupported: only the qwen38-27b entries use a draft model.
  agentworld plain 118 vs think 166 at equal low load (~3, tight ranges) is a real, unexplained gap.
- The 80B's tool score (0.62) is a genuine broken tool loop, not the parser (the qwen3 parser fix is in): 3 of its 4 tool tasks are
  truncated (386, 34 and 378 recorded calls with only 2, 2 and 4 DISTINCT calls — identical-call loops, up to ~55K tokens); tools-02
  passed (ok, 21K tokens). tools-03 is marked `truncated` at only 4,005 tokens: that is a context/limit stop from the looping
  history, not the max_tokens cap.
- The 3 former `runtime-error` rows (27b-think code-03+reason-03, bonsai reason-04) were Rapid's OWN `--timeout` default of
  1800 s: HTTP 504 at exactly 1800 s with 0 tokens, whatever the client timeout (3600 s did not help). Verified in
  `rapid-mlx serve --help` (`--timeout`, default 1800) and by rerunning with `--timeout 5400` (fix `641b8075`; live process
  confirmed). Rerun at 49,152 tokens / 5400 s, machine load NOT controlled (1-min load 8-10 at the end): reason-03 is now `ok`
  (1.0, 30,029 tokens, 2031 s); 27b-think code-03 and bonsai reason-04 are `truncated` at the 49K cap (3518 s, 1937 s), i.e.
  still unfinished, not wrong. 27b-think: reason 0.75->1.00, overall 0.90->0.95; bonsai-think stays 0.90 (reason-04 is now
  `truncated`, not `runtime-error`). The earlier 504 results are kept as `superseded-504-merged-*.json` / `rerun504-*.json`.
- 2 entries never loaded (agents-a1-kimi, plain+thinking): Rapid refuses the architecture (recorded FAILED_to_start).
- Ceiling: 5 entries at 1.000 — the differentiating instrument is the harder suite (user-approved next step), not this run.

## Public anchors (Task 8 extraction, spot-checked)

- 80B Thinking: MMLU-Pro 82.7, GPQA 77.2, AIME25 87.8 (card, full weights)
- KAT-Coder-V2.5: SWE-bench Verified 69.40, Terminal-Bench 2.1 41.02 (base-model figures via 6bit repack)
- Qwen3.6-27B (unsloth): 35 rows incl. LiveCodeBench/AIME rows (see task8-public-benchmarks-2026-12-18.md)
- Ornith 1.5: Terminal-Bench 2.1 (Terminus-2) 67.8, avg of 5 runs
- Bonsai 27B 2-bit: MMLU-Redux/MuSR 76.96 at 1.71 bpw, EvalScope+vLLM H100
- KAT-Coder-OptiQ, Qwen4-AD-4bit (AtomicChat), Agents-A1-kimi: cards report no benchmarks

## Verdicts (mechanical rule: 'superseded' requires another model >= its score in EVERY category it leads AND no unique role)

Lane 2 order is NOT asserted among the tied five (ceiling); among the rest: bonsai > kat trio > ornith = qwen3-coder-next > ... > 35b-text-think = 35b-think.
Draft dispositions (deletion still requires per-directory user yes — Task 11):

- agents-a1-kimi (both modes): RETIRED-FAILED — Rapid cannot load the architecture; no suite result exists. Delete candidate (frees disk).
- 80B Thinking: KEEP-WITH-CAVEAT as the large-reasoner fallback; tools 0.62 is a broken tool loop, code 0.71 — not a session model.
- qwen36-text / 35b-text (text-only variants): KEEP for extraction roles (extract 1.00 in both modes), not generalists.
- All other entries: KEEP — none meets the mechanical supersede rule (every leader is tied at the ceiling or leads a unique role).

## Suite v2 field run (2026-12-22, ~10.4 h, sha 29a045af…)

The harder suite broke the v1 ceiling: scores spread **0.645–0.970** (v1 had five entries tied at
1.000), so the ranking is discriminating this time. 22 of 24 entries ran; agents-a1-kimi (both
modes) is `MISSING_ON_DISK` — its weights were deleted on 2026-12-21 per the user's Task 11 yes,
and the preflight recorded the skip cleanly. Grading note: the run used the **enforced** grader
(`max_calls` and `final_answer_exact` read since 0.99.0); the v1 field scores above were graded
with the lenient grader (the limitation was found in the 0.99.0 pre-ship review) — compare
within-suite, not across.

| # | entry | overall | code | tools | extract | longctx | reason |
| 1 | qwen4-35b-a3b-ad4 (plain) | 0.970 | 0.97 | 0.88 | 1.00 | 1.00 | 1.00 |
| 2 | kat-coder-rapid (plain) | 0.937 | 0.81 | 0.88 | 1.00 | 1.00 | 1.00 |
| 3 | kat-coder-rapid-think | 0.937 | 0.81 | 0.88 | 1.00 | 1.00 | 1.00 |
| 4 | qwen4-35b-a3b-ad4-think | 0.925 | 0.75 | 0.88 | 1.00 | 1.00 | 1.00 |
| 5 | ornith-1.5 (plain) | 0.922 | 0.86 | 1.00 | 1.00 | 1.00 | 0.75 |
| 6 | qwen38-27b (plain) | 0.917 | 0.83 | 1.00 | 1.00 | 1.00 | 0.75 |
| 7 | qwen3-coder-next | 0.915 | 0.95 | 0.88 | 1.00 | 1.00 | 0.75 |
| 8 | qwen-3.6-operator-rapid | 0.914 | 0.82 | 1.00 | 1.00 | 1.00 | 0.75 |
| 9 | kat-6bit-xl (plain) | 0.906 | 0.90 | 0.88 | 1.00 | 1.00 | 0.75 |
| 10 | qwen-3.6-27b-think | 0.900 | 1.00 | 1.00 | 1.00 | 1.00 | 0.50 |
| 11 | ornith-1.5-think | 0.900 | 0.75 | 1.00 | 1.00 | 1.00 | 0.75 |
| 12 | qwen36-35b-a3b-text | 0.885 | 0.93 | 0.75 | 1.00 | 1.00 | 0.75 |
| 13 | ternary-bonsai-27b (plain) | 0.861 | 0.93 | 0.88 | 1.00 | 1.00 | 0.50 |
| 14 | qwen36-35b-a3b (plain) | 0.852 | 0.76 | 0.75 | 1.00 | 1.00 | 0.75 |
| 15 | qwen-agentworld (plain) | 0.851 | 0.88 | 0.62 | 1.00 | 1.00 | 0.75 |
| 16 | qwen36-35b-a3b-text-think | 0.850 | 0.75 | 0.75 | 1.00 | 1.00 | 0.75 |
| 17 | qwen36-35b-a3b-think | 0.840 | 0.95 | 0.75 | 1.00 | 1.00 | 0.50 |
| 18 | qwen-agentworld-think | 0.825 | 1.00 | 0.62 | 1.00 | 0.75 | 0.75 |
| 19 | qwen38-27b-think | 0.800 | 0.00 | 1.00 | 1.00 | 1.00 | 1.00 |
| 20 | kat-6bit-xl-think | 0.725 | 0.00 | 0.88 | 1.00 | 1.00 | 0.75 |
| 21 | ternary-bonsai-27b-think | 0.710 | 0.42 | 0.88 | 1.00 | 1.00 | 0.25 |
| 22 | qwen3-next-80b-think | 0.645 | 0.47 | 0.00 | 1.00 | 1.00 | 0.75 |

**Findings on the harder suite.** (1) **Thinking is neutral-to-negative here**: the plain twins
lead their pairs everywhere except kat-coder-rapid (tied) — and three thinking runs lost their
whole code category to truncation at the 49,152-token cap (qwen38-27b-think, kat-6bit-xl-think:
code 0.00; ternary-bonsai-think 0.42). The v1 finding ("thinking does not terminate within the
budget on hard code tasks") is confirmed and strengthened on the harder tasks. (2) **The 80B's
broken tool loop is confirmed on the harder suite** (tools 0.00; it was 0.62 on v1) — the
KEEP-WITH-CAVEAT disposition stands, now with harder evidence. (3) **extract is saturated at
1.00 across the field even on v2** — extraction no longer discriminates; a future suite round
would need harder extraction tasks. (4) The overall winner is **Qwen4-35B-A3B (AD-4bit) in plain
mode** — the model this tournament was named for, on its own weights, at 9.8 GB.

**Disposition updates from v2** (mechanical rule unchanged): no entry meets the supersede rule —
the category leaders hold unique roles (qwen4-ad4 leads overall + reason at plain; ornith-1.5
leads tools; qwen-3.6-27b-think and qwen-agentworld-think lead code in their modes). Kimi is
DELETED (done 2026-12-21). Everything else: KEEP. The mistral-small4 re-download (Task 1
waypoint) remains space-blocked: 163 GB needed vs ~133 GiB free.
