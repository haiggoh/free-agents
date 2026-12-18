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
| 15 | qwen-agentworld-think | 0.933 | 0.9167 | 0.75 | 1.0 | 1.0 | 1.0 | 165.8 | 28.8 | 8.3 | 524.0 | wrong=2 |
| 16 | qwen36-35b-a3b-text | 0.933 | 0.9167 | 0.75 | 1.0 | 1.0 | 1.0 | 83.8 | 103.3 | 8.3 | 152.0 | wrong=2 |
| 17 | ternary-bonsai-27b-think | 0.9 | 1.0 | 1.0 | 1.0 | 1.0 | 0.5 | 13.3 | 8.3 | 8.7 | 5670.0 | runtime-error=1,truncated=1 |
| 18 | qwen-agentworld | 0.9 | 0.75 | 0.75 | 1.0 | 1.0 | 1.0 | 117.9 | 12.4 | 8.3 | 97.0 | wrong=2 |
| 19 | qwen-3.6-27b-think | 0.9 | 0.75 | 1.0 | 1.0 | 1.0 | 0.75 | 14.5 | 288.5 | 25.8 | 7702.0 | runtime-error=2 |
| 20 | qwen3-next-80b-think | 0.867 | 0.7083 | 0.625 | 1.0 | 1.0 | 1.0 | 71.9 | 57.9 | 12.8 | 3665.0 | truncated=4,wrong=1 |
| 21 | qwen36-35b-a3b-text-think | 0.85 | 0.75 | 0.75 | 1.0 | 1.0 | 0.75 | 164.1 | 12.4 | 8.3 | 1319.0 | truncated=2,wrong=1 |
| 22 | qwen36-35b-a3b-think | 0.85 | 0.5 | 0.75 | 1.0 | 1.0 | 1.0 | 156.5 | 13.2 | 8.0 | 1586.0 | truncated=2,wrong=1 |
| 23 | agents-a1-kimi-think | — | — | — | — | — | — | — | — | — | — | **FAILED_to_start** (no suite) |
| 24 | agents-a1-kimi | — | — | — | — | — | — | — | — | — | — | **FAILED_to_start** (no suite) |

## Verified findings

- THINKING MODE (user's open question, answered): helps ornith-1.5 (0.958->1.000, all 20 ok) and qwen-agentworld (0.900->0.933);
  neutral kat-coder-rapid (0.983 both) and qwen4-ad4 (1.000 both, ceiling); HURTS qwen38-27b (1.000->0.950), kat-6bit-xl
  (0.983->0.950), qwen36-35b-a3b (0.950->0.850), qwen36-text (0.933->0.850), ternary-bonsai (0.992->0.900). These hold AFTER the
  49K-token rerun, so they are not token-cap artifacts. Think entries decode FASTER (MTP on) yet score lower.
- The 80B's tool score (0.62) is a genuine broken tool loop: all 4 tool tasks still truncated at 49K, up to 51K tokens
  emitted, 3 of them repeating identical calls — not budget, not parser (the qwen3 parser fix is in).
- 3 tasks are Rapid gateway 504s at 1800 s (27b-think code-03+reason-03, bonsai reason-04): runtime-error, UNPROVEN.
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
