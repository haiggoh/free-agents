# NVIDIA free-lane tournament, 2026-12-18 — graded under contamination

**Status: this report grades EVIDENCE OF CONTENTION, not a capability ranking.** The tournament's
streams and ~18 concurrent live sessions shared ONE per-account 40 RPM NVIDIA window (fa memory
`nvidia-contention-profiles-model-size`); the afternoon of the same day, all 18 sessions died with
the Mistral-410 → both-NVIDIA-fallbacks-429 cascade. Every congestion-shaped result below is
labelled invalid for ranking. The re-run runbook is waypoint `nvidia-ladder-tournament` (quiet
window, ONE stream and ONE model at a time, preflight counts live sessions); the Gemini baseline
follows waypoint `nvidia-ladder-tournament-run` (quota reset). Graded by takeover successor cfe483a1
(plan task 1, `~/.claude/plans/2026-12-18-free-agents-0.89.0-local-fallback.md`).

**Sources** — all under `~/.claude/logs/tournament-nvidia-2026-12/`:
`probes/<model>.json` (streaming, long-ctx needles, max-output ceiling), `stageB/<model>.log` +
`stageB/<model>/results.json` (the frozen 20-task suite, suite sha `c816c7cb`), `sessions/nvidia-queue.log`
+ `sessions/gemini-queue.log` (headless session trials, graded by `harness/grade_trial.py`),
`harness/` (suite + trial scripts). Every row below cites its file; a row without a source file is
a fail, and removing a source file must change its row.

**Queue order matters** (the contamination signature): Stage B ran sequentially — qwen4 10:16,
inkling-2-mini 10:21, nemotron-3.5-super-vl 10:25, nemotron-3-nano-omni 10:40, inkling-2-small
10:45, then the rest (glm / step-5 / kimi) after 11:00 through the account's worst window. A score
gradient that tracks run time instead of model quality measures the account, not the models.

## What stands (capability evidence that survives the contamination)

1. **qwen/qwen4-35b-a3b — Stage B 5×1.00** (`stageB/qwen4-35b-a3b.log`: code=1.00 tools=1.00
   extract=1.00 longctx=1.00 reason=1.00, sha c816c7cb, ran 10:16–10:21 UTC, rc=0). Long-ctx
   needles EXACT at both depths (`probes/qwen4-35b-a3b.json`: 128 K target → 255,992 prompt tokens
   answered exactly in 10.2 s; 245 K target → 489,850 tokens in 18.0 s — best of the day); streams
   clean both runs (ttft 0.78 s / 0.55 s, finish stop, end-line true). Its SESSION TRIAL failed
   `api_error` ×3 under saturation (`sessions/nvidia-queue.log`) — session capability still needs
   the re-run, but Stage B + probes already justify the 0.88.2 chain slot it got.
2. **nvidia/nemotron-3.5-super-vl-120b-a12b — the only full SESSION-TRIAL pass of the day**:
   rc=0, score 1.0, visible+hidden [6,6], 27 turns, "completed" (`sessions/nvidia-queue.log`).
   Stage B 0.75/1.00/1.00/1.00/1.00 (`stageB/nemotron-3.5-super-vl-120b-a12b.log`); probes ok
   (ttft 2.61 s; needles exact: 245,287 → 14.9 s, 469,283 → 31.0 s — `probes/nemotron-3.5-super-vl-120b-a12b.json`).
   **Strongest all-round evidence of the day** — it carried a real session to a perfect grade while
   the account was saturated (sparse MoE, in-flight-time hypothesis, b5).
3. **nvidia/nemotron-3-nano-omni-30b-a3b-reasoning — near-perfect Stage B** (0.92/1.00/1.00/1.00/1.00,
   `stageB/nemotron-3-nano-omni-30b-a3b-reasoning.log`); needles exact and fast (13.0 s / 27.8 s —
   `probes/nemotron-3-nano-omni-30b-a3b-reasoning.json`); stream completes to the length cap
   (done marker true, finish_reason=length). Its session trial COMPLETED 17 turns but scored 0.157
   with hidden 0/6 (`sessions/nvidia-queue.log`) — a weak negative, load-caveated, re-run before judging.
4. **Inkling long-ctx gap (real, not congestion):** both `thinkingmachines/inkling-2-mini` and
   `-2-small` pass the 128 K needle exactly (53.9 s / 186.9 s) but their 245 K rows read ok WITHOUT
   the exact flag (`probes/inkling-2-*.json`) — the needle was not answered exactly at depth. Their
   streams are the fastest of the day (mini ttft 0.43 s, 17.4 s full stream). Session trials
   api_error ×3 each under saturation — capability unknown.

## What is contamination-shaped (invalid for ranking — re-run before judging)

- **The Stage B gradient follows the queue, not quality** (`stageB/*.log`, one suite sha c816c7cb):
  qwen4 (first) 5×1.00 → super-vl 0.75 → nano-omni 0.92 → inklings 0.50 → glm-5.3-flash 0.50 →
  kimi longctx 0.25 → step-5-preview 0.25/0.00 (last, worst window). step-5 served live sessions
  all morning and then scored reason=0.00 — that is the account saturating, not the model.
- **step-5-preview**: both needles HTTP 500 ("Inference connection error", 11.8 s / 194.6 s),
  stream incomplete then http-error, maxout rejected-2M only
  (`probes/step-5-preview.json`) — fully load-crushed.
- **kimi-k3.1-pro**: stream 0 words in 376 s, both needles HTTP 500, maxout TimeoutError
  (`probes/kimi-k3.1-pro.json`) — matches the morning's "503 overloaded" probe; unusable under
  load, capability unknown.
- **glm-5.3-flash**: needles EXACT at both depths (204,665 → 87.4 s; 395,437 → 99.9 s) but stream
  ttft 290 s / 93 s and Stage B tools=0.25 (`probes/glm-5.3-flash.json`) — the known GLM door
  charge plus saturation; re-run before judging its tools score.
- **Session trials** for qwen4 / inkling-2-small / inkling-2-mini: `api_error` ×3 each at the rc
  wall (`sessions/nvidia-queue.log`) — the 429/529 shapes; glm-5.3-flash and step-5-preview trials
  rc=124 (timeout kill).
- **Valid for all models:** NVIDIA rejects max_tokens > 1,048,576 (HTTP 400 validation, every
  `rejected-2M` row in `probes/*.json`) — the 2 M-output probe is impossible on this lane; 1 M is
  the ceiling where accepted.

## Full results table (every value verbatim from the cited file)

| model | Stage B code/tools/extract/longctx/reason | stream ttft / elapsed | 128 K needle | 245 K needle | session trial |
|---|---|---|---|---|---|
| qwen4-35b-a3b | 1.00/1.00/1.00/1.00/1.00 | 0.78 s / 47.6 s ok | exact 10.2 s | exact 18.0 s | api_error ×3 |
| nemotron-3.5-super-vl | 0.75/1.00/1.00/1.00/1.00 | 2.61 s / 90.6 s ok | exact 14.9 s | exact 31.0 s | **1.0, 27 turns, [6,6]** |
| nemotron-3-nano-omni | 0.92/1.00/1.00/1.00/1.00 | 0.35 s / 157.3 s → length cap | exact 13.0 s | exact 27.8 s | completed, 0.157, 17 turns, 0/6 |
| inkling-2-mini | 0.50/1.00/1.00/1.00/1.00 | 0.43 s / 17.4 s ok | exact 53.9 s | ok, NOT exact 79.6 s | api_error ×3 |
| inkling-2-small | 0.50/1.00/1.00/1.00/1.00 | 7.97 s / 80.4 s ok | exact 186.9 s | ok, NOT exact 131.1 s | api_error ×3 |
| glm-5.3-flash | 0.50/0.25/0.75/1.00/0.50 | 290 s / 486 s incomplete | exact 87.4 s | exact 99.9 s | rc=124 timeout |
| kimi-k3.1-pro | 0.50/0.75/0.75/0.25/0.75 | 20.4 s / 376 s, 0 words | HTTP 500 | HTTP 500 | rc=1, 1 turn, 0/6 |
| step-5-preview | 0.25/0.50/0.75/0.25/0.00 | incomplete / HTTP 500 | HTTP 500 | HTTP 500 | rc=124 timeout |
| gemini-3.8-flash | (Stage B queue killed before start, 0-byte log) | — | — | — | died turn 9, mid-stream RateLimitError |
| gemini-3.6-flash | — | — | — | — | died turn 9, mid-stream RateLimitError |

(sources: `stageB/<model>.log`, `probes/<model>.json`, `sessions/nvidia-queue.log`,
`sessions/gemini-queue.log`)

## Ladder implications (caveated — confirm in the quiet-window re-run)

- **qwen4 remote stays the right 0.88.2 chain tail** — its standing evidence (5×1.00 suite, exact
  needles at both depths, clean streams) is the strongest of the day; the 0.89.0 LOCAL qwen4 tail
  keeps its slot behind it.
- **nemotron-3.5-super-vl is the day's discovery**: the only full session trial passed under
  saturation, near-perfect suite, exact fast needles. Candidate for the session chain and the
  dispatch ladder ahead of weaker members — rank it in the re-run to be sure.
- **inklings are fast-stream, shallow-depth**: great ttft, exact at 128 K, NOT exact at 245 K;
  keep them dispatch-tier candidates until the depth gap is explained.
- **kimi and step-5's day-one numbers are void** — no capability conclusion is possible from them.
- **Gemini row stays pending** (waypoint `nvidia-ladder-tournament-run`); both trial deaths at
  turn 9 corroborate the standing dispatch-only rule for Gemini on the free key.

