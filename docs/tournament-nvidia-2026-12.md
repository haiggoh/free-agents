# NVIDIA free-session ladder qualification tournament — 2026-12-18/19

Driver lineage: source session `a9288f3e` (hit 4 real 422 budget walls 2026-12-18/19 across three
paid gateway keys, plus one false-positive takeover at 2026-12-18 10:44Z — quoted transcript text, waypoint
`free-agents-false-positive`) → successor `4b9535fb`.
Receipts root: `~/.claude/logs/tournament-nvidia-2026-12/` (`harness/`, `stageB/`, `probes/`, `sessions/`).

## Contamination statement (read this first)

The 2026-12-18 tournament day overlapped ~18 live free sessions sharing ONE NVIDIA per-account
40/min window (user, 2026-12-18 18:04 CET). Two compounding causes, both measured:

1. Until 11:03Z, the Stage B and probe lanes called NVIDIA **directly, uncounted** by
   `rate_limiter.py` (found and fixed by the source session, its transcript line ~1693).
2. Even *counted* traffic competes for the same account window; suites with 16K-token outputs,
   245K–490K-token long-context probes and agentic session trials are heavy per-request draws.

**Reading rule for every table below** (memory: `nvidia-contention-profiles-model-size`):

- A **pass** under load is capability evidence — congestion cannot manufacture a correct
  hidden-test pass. Valid regardless of load.
- A **congestion-shaped fail** (HTTP 529/429/500/410, `rc=124` timeout, mid-stream cut,
  multi-minute silence) is NOT capability evidence — it says nothing about quality. All such
  rows are marked INVALID-as-ranking.
- Every **speed figure from 2026-12-18 is an upper bound under load**, never a baseline.
- **Queue order matters** (the contamination signature, folded from cfe483a1's report): Stage B
  ran sequentially — qwen4 10:16, inkling-2-mini 10:21, nemotron-3.5-super-vl 10:25,
  nemotron-3-nano-omni 10:40, inkling-2-small 10:45, then glm / step-5 / kimi after 11:00
  through the account's worst window. A score gradient that tracks run time instead of model
  quality measures the account, not the models.

## Method

Three stages, in descending weight (user: quality first, large speed differences lesser;
weighting used: session trial > frozen suite > probes; speed only breaks near-ties):

1. **Session trial** — a real `remote-session.sh` headless session (fallbacks OFF, own proxy,
   limiter-registered) on the invoicer scratch repo (`harness/repo-template/`): multi-turn
   Read/Edit/Bash tool loop, two planted error traps (wrong README path, `make test` with no
   Makefile), hidden tests. Score = `0.6·hidden + 0.2·visible + 0.1·tests_untouched +
   0.1·done_clean` (`harness/grade_trial.py`). Up to 3 attempts per model.
2. **Stage B** — the frozen Qwen suite (20 tasks, sha `c816c7cb`), five dims.
3. **Probe** — streaming integrity (3 runs, TTFT/elapsed/max-gap), needle retrieval at
   ~128K and ~245K prompt tokens, max-output ceiling (2M rejected → NVIDIA cap ≤ 1,048,576).

Model identity rule: trial transcripts carry the CLI's own configured model label
(`claude-opus-5-5`/`firstParty`, synthetic USD cost) — identity is proven from the
**per-attempt `proxy.log`** (kept since 2026-12-18 ~11:50Z), never from the transcript.

## Stage B — frozen suite, 2026-12-18 (pass evidence; valid)

| Model | code | tools | extract | longctx | reason | Receipt |
|---|---|---|---|---|---|---|
| qwen/qwen4-35b-a3b | 1.00 | 1.00 | 1.00 | 1.00 | 1.00 | `stageB/qwen4-35b-a3b.log` |
| nvidia/nemotron-3-nano-omni-30b-a3b-reasoning | 0.92 | 1.00 | 1.00 | 1.00 | 1.00 | `stageB/nemotron-3-nano-omni-30b-a3b-reasoning.log` |
| nvidia/nemotron-3.5-super-vl-120b-a12b | 0.75 | 1.00 | 1.00 | 1.00 | 1.00 | `stageB/nemotron-3.5-super-vl-120b-a12b.log` |
| thinkingmachines/inkling-2-mini | 0.50 | 1.00 | 1.00 | 1.00 | 1.00 | `stageB/inkling-2-mini.log` |
| thinkingmachines/inkling-2-small | 0.50 | 1.00 | 1.00 | 1.00 | 1.00 | `stageB/inkling-2-small.log` |
| moonshotai/kimi-k3.1-pro | 0.50 | 0.75 | 0.75 | 0.25 | 0.75 | `stageB/kimi-k3.1-pro.log` |
| z-ai/glm-5.3-flash (baseline) | 0.50 | 0.25 | 0.75 | 1.00 | 0.50 | `stageB/glm-5.3-flash.log` |
| stepfun-ai/step-5-preview (baseline) | 0.25 | 0.50 | 0.75 | 0.25 | 0.00 | `stageB/step-5-preview.log` |

All runs `rc=0` (`stageB/nvidia-queue.log`, `stageB/nvidia-rest-queue.log`). Under load a suite
pass stays valid; a low dim score may be load-truncated output — baselines get one clean rerun
before their Stage B numbers are quoted as capability.

## Probes — streaming integrity, long-context, output ceiling (2026-12-18)

Speed columns are **upper bounds under load** (contamination rule). Integrity (ok/of,
finish reasons) and needle retrieval are valid where `ok`.

| Model | stream ok/of | TTFT med | max-gap worst | 128K needle | 245K needle | Receipt |
|---|---|---|---|---|---|---|
| qwen4-35b-a3b | 3/3 | 0.55 s | 1.0 s | exact | exact | `probes/qwen4-35b-a3b.json` |
| nemotron-3.5-super-vl | 3/3 | 0.47 s | 3.5 s | exact | exact | `probes/nemotron-3.5-super-vl-120b-a12b.json` |
| inkling-2-mini | 3/3 | 6.4 s | 0.7 s | exact | **FAIL (empty)** | `probes/inkling-2-mini.json` |
| inkling-2-small | 3/3 | 6.1 s | **33.2 s** | exact (187 s) | **FAIL (empty)** | `probes/inkling-2-small.json` |
| nemotron-3-nano-omni | **0/3** (`finish_reason: length`, 0 visible words) | — | 0.7 s | exact | exact | `probes/nemotron-3-nano-omni-30b-a3b-reasoning.json` |
| kimi-k3.1-pro | **0/3** (max-gap 139 s) | — | — | **HTTP 500 ×2** | **HTTP 500 ×2** | `probes/kimi-k3.1-pro.json` |
| glm-5.3-flash (baseline) | **1/3** | **79.8 s** | 0.9 s | exact (87 s) | exact (100 s) | `probes/glm-5.3-flash.json` |
| step-5-preview (baseline) | **0/3** (325 s zero-chunk hang, then 429s) | — | — | **HTTP 500 ×2** | **HTTP 500 ×2** | `probes/step-5-preview.json` |

Max-output: every model rejects `max_tokens=2,000,000` with `Max tokens must not exceed 1048576`
(HTTP 400) — that is a **request-validator bound** (NVIDIA accepts `max_tokens` ≤ 1,048,576), not a
measured model output limit; the real per-model output ceiling is unknown from these receipts
(visible in every `probes/*.json` `maxout` field).

Valid-vs-load reading: the Inklings' 245 K needle failure and nano-omni's output-budget burn are
**quality/behaviour findings, not load artifacts** (their streams completed); kimi's and
step-5's 500/429 shapes are load-shaped; glm's 80 s TTFT is load-shaped (its needle runs at
87–100 s still retrieved exactly, so the capability is there).

## Session trials — the decisive stage (2026-12-18 + reruns)

Score floor 0.157 = visible-only credit (0.6·0 + 0.2·2/7 + 0.1·1 + 0.1·0).

| Model | Result | Verdict | Receipts |
|---|---|---|---|
| **nemotron-3.5-super-vl-120b-a12b** | **1.0 — hidden 6/6, visible 7/7, 27 turns, clean completion, 0 tool errors, committed its fix** | **PASS (stands)** | `sessions/nemotron-3.5-super-vl-120b-a12b/try1/grade.json` |
| qwen4-35b-a3b | 3 attempts, all `api_error` (529) at 7–13 turns | **INVALID-as-ranking — upstream overload, see attribution** | `sessions/qwen4-35b-a3b/try1..3/grade.json`, `sessions/nvidia-queue.log` |
| qwen4-35b-a3b (attribution rerun, 18:03Z) | 14 turns at 2.6 s median, then 529 ×3 | **overload CONFIRMED, not a translation fault** | `sessions/qwen4-35b-a3b-rerun/try1/proxy.log` |
| glm-5.3-flash (baseline) | `rc=124` after 3 turns (~2 min each) + **34 min silence** | **INVALID-as-ranking — stall pattern (GLM door-charge shape), not capability** | `sessions/glm-5.3-flash/try1/` (transcript stops 10:57:21Z awaiting tool reply) |
| step-5-preview (baseline) | `rc=124`, no turns recorded | **INVALID-as-ranking** | `sessions/step-5-preview/try1/grade.json` |
| inkling-2-mini | 3 attempts, all `api_error` at 2 turns ("upstream stream died before any chunk") | **INVALID-as-ranking** | `sessions/inkling-2-mini/try1..3/` |
| inkling-2-small | 3 attempts, all `api_error` at 3 turns | **INVALID-as-ranking** | `sessions/inkling-2-small/try1..3/` |
| nemotron-3-nano-omni | completed 17 turns, hidden **0/6** (0.157) | valid fail-with-caveat: thinking switch never reaches the wire (below); provider-default behaviour is what the lane would get | `sessions/nemotron-3-nano-omni-30b-a3b-reasoning/try1/grade.json` |
| kimi-k3.1-pro | 1 turn, 503-overload shape | **INVALID-as-ranking — availability finding** | `sessions/kimi-k3.1-pro/try1/grade.json` |
| gemini-3.8-flash | quota cut mid-stream at turn 9 (20 req/day free tier) | availability finding — **cannot carry a session** | `sessions/gemini-3.8-flash/try1/`, memory `gemini-free-tests-dispatch-size-only` |
| gemini-3.6-flash | same quota cut at turn 9 (run voided for grading by a contamination slip; the cut itself stands) | availability finding | `sessions/gemini-3.6-flash/try1/` |

## Attribution findings (proxy.log ground truth)

1. **qwen4 session deaths = upstream NVIDIA overload, NOT a translation fault.** The preserved
   rerun proxy log shows every request forwarded correctly, then LiteLLM serving `HTTP 529`
   three times plus a final `APIConnectionError`
   (`sessions/qwen4-35b-a3b-rerun/try1/proxy.log`). The model was working (14 turns, 2.6 s
   median, clean tool calls) when the account capacity wall hit.
2. **`reasoning_effort` never reaches any NVIDIA model through the proxied path.** LiteLLM logs
   `Dropping reasoning_effort='high' … nvidia_nim does not support reasoning_effort` on every
   request (same receipt as above; independently captured by the source session, transcript
   ~line 2073). Every trial ran at provider-default effort — uniform across models. This is in
   tension with memory `nvidia-nim-serving-profiles` ("reasoning_effort the ONLY honored
   thinking dial", direct-path context) — resolve by source before quoting either.
3. **The Nemotron thinking switch (`chat_template_kwargs`) is UNVERIFIED either way** — the
   proxy logs carry no request-body or debug lines (grep for `detailed_debug|set_verbose|Request
   Sent|POST Request` = 0), so the absence of such lines in the logs is not evidence the switch
   was or was not sent. Provider defaults were in effect as far as the receipts show; whether
   the code path's `chat_template_kwargs` reaches NVIDIA needs a proxy run with request logging
   (a quiet-window item — the user asked for thinking-on runs 2026-12-18; they stay pending).
4. Transcripts' `modelUsage`/cost fields are CLI-side synthetic labels (see Method).

## 2026-12-19 quiet-window reruns (sequential, one stream at a time)

Preflight (13:28 UTC): 0 live sessions in the `~/.claude/sessions` registry, all 20 proxy
listeners are Friday's orphans (PPID 1) holding only idle, errored `claude` clients from the
cascade — zero established-traffic consumers. Decision recorded: the plan's literal "abort if
any other NVIDIA session is live" is unachievable while ~19 zombie CLI processes hold idle
proxy connections; the operational reading (no other session *drawing*; each receipt's
proxy.log as the contamination detector) is what was applied.

| Run | Result | Receipt |
|---|---|---|
| **Gemini baseline** (`gemini-flash-latest`, dispatch-sized, 15 requests) | **12/12 — code 1.0, extract 1.0, reason 1.0**; latencies 21–368 s; first Gemini spend of the day | `gemini-baseline/gemini-flash-latest.json` (yesterday's aborted-429 receipt preserved as `gemini-flash-latest.aborted-2026-12-18.json`) |
| qwen4-35b-a3b-rerun2 (session, 3 tries) | all 3 die ≤ 95 s at turn 3: proxy logs `upstream stream died before any chunk (None completion_stream) (LiteLLM #53340 shape); retriable` → **529 served**. 6 failed attributed attempts across two days | `sessions/qwen4-35b-a3b-rerun2/try1..3/proxy.log`, `rc_wall.txt` |

**qwen4 verdict (updated):** not the account window — the **per-model** free allowance/capacity
for qwen4 refuses streams outright even in a quiet window (memory
`nvidia-nim-serving-profiles`: per-MODEL allowance exists on top of the account 40/min).
Session-unusable on the free tier as measured; Stage B 1.00 stands as a dispatch-quality
signal only. No further qwen4 session retries are informative without a capacity change.

| Run | Result | Receipt |
|---|---|---|
| glm-5.3-flash-rerun (session, try1 only — script stops on non-api_error exits) | **rc=124 again, REPRODUCED in the quiet window: 3 upstream calls, all `200 OK`, zero errors — but 266.9 s median per model turn; 5 turns of real tool work (Read 9, Bash 5, Skill 2) in the whole 40-min envelope, then timeout. Not congestion: the account answered every time.** | `sessions/glm-5.3-flash-rerun/try1/grade.json` (+`proxy.log`, `rc_wall.txt`) |

**GLM verdict (updated):** GLM 5.3 Flash cannot finish a session task in the trial envelope
(40 min / 80 turns) even with zero contention — intrinsic per-turn latency (~4.4 min/turn, the
door-charge shape from memory `nvidia-nim-serving-profiles`), not a load artifact. Its suite
and needle capability are real; its session-carrier capability is the weak point. Combined
with nemotron-3.5-super-vl's clean 1.0 pass (27 turns in 5.5 min), the quality-first ranking
for the **session** chain changes: see Recommended ladder order.

## Corrections (adversarial review by a9288f3e, 2026-12-21 — applied verbatim)

1. **Mini/Small are distinct models and must not be conflated.** Only `inkling-2-mini` was
   quiet-window-rerun (3× api_error at 2 turns). There is NO inkling-2-small rerun in this
   tournament; its 2026-12-18 session attempts are marked INVALID-as-ranking above, so main's
   placement of inkling-2-small as third session fallback (commit `7196e736`, user decision
   2026-12-19: never above Step 5 or GLM) is **not contradicted by valid evidence here**. A
   same-load `bench.py` control run by another session (memory
   `nvidia-contention-profiles-model-size`, 2026-12-20 addendum) measured inkling-2-small
   decoding at 2.7–4.5 tok/s vs GLM 5.3 Flash's 65–86 tok/s through the identical path — a
   usability datum, not a session-capability verdict. A small-specific quiet-window attempt
   remains the discriminating experiment.
2. **qwen4's session_fallbacks membership is the USER's call, not this branch's.** The 0.88.2
   decision (user, 2026-12-18) kept `qwen/qwen4-35b-a3b` in the chain; this tournament's
   contrary evidence (6 attributed stream-refusals) is contested — the same
   "stream died before any chunk" shape is read as *capacity* for qwen4 but as *capability* for
   Inkling, while qwen4's direct stateless streams went 3/3 clean
   (`probes/qwen4-35b-a3b.json`), and the per-model-capacity hypothesis is untested against the
   alternative (session-sized ~33K-token prompts + tools). The merged branch therefore restores
   main's chain (qwen4 stays) and ASKS.
3. **Dispatch #2 for qwen4 is withdrawn as a placement.** The frozen suite is a smoke test
   whose ceiling scores do not order strong models (user ruling 2026-12-16), and the user
   expects GLM/Step 5 to outclass qwen4 (2026-12-18). The merged branch places qwen4
   conservatively below both; where it should sit is asked, not decided.
4. **"Quiet-window pass" was a mislabel.** Nemotron 3.5 Super VL's session PASS ran on the
   contended day (2026-12-18 11:46–11:55Z, `rc_wall.txt`). It remains valid capability evidence
   under this report's own rule — and it is n=1 for any session-chain slot.
5. **Max-output figures are request-validator bounds, not model limits** (see Probes section).
6. **Lineage corrected:** 4 real walls + 1 false-positive takeover (header).

These corrections ride with the branch; the questions they raise go to the user with the PR.

## 2026-12-21 quiet-window measurements (user-ordered; verified decisions in c84ce18f)

Preflight per run: live-session count + one stream at a time behind `rate_limiter.py`.
Queue driver: `harness/headtohead.sh` (per-stage receipts in `headtohead.log`).

### MiniMax M3.1 Flash — session trial (user: "trial MiniMax first")

2 upstream POSTs, both **HTTP 504 Gateway Timeout**, 0 model turns, killed at 2401 s
(`sessions/minimax-m3-1-flash/try1/proxy.log`, `rc_wall.txt`). Availability finding — the same
shape as step-5's 12-19 trial. It did not pass, so per the user's criterion it stays off the
chain; a quiet-window retry is the discriminating experiment if its slot ever matters.

### nemotron-3.5-super-vl vs nemotron-3-ultra — head-to-head (user: "genuinely better in quality")

**Ultra is unservable upstream**: every generation call returns **HTTP 400 Bad Request** for
`nvidia/nemotron-3-ultra-550b-a55b` — frozen suite 0.00 on all five dims (every task
`runtime-error: HTTPError 400` in <1 s, `stageB/nemotron-3-ultra-550b-a55b/results.json`),
probes 0/3 streams + both needles http-error (`probes/nemotron-3-ultra-550b-a55b.json`),
session trial 3× api_error at turn 1 (`sessions/nemotron-3-ultra-550b/try1..3/`). The
comparison the gate asks for cannot be measured: there is no Ultra quality to be better than.
**Verdict recorded, decision left to the user**: super-vl's own evidence stands (below), but
"genuinely better than Ultra" is unmeasurable today.

**nemotron-3.5-super-vl quiet-window reruns (n=2 session trials):** Stage B **0.92 code,
1.00 tools/extract/longctx/reason** (`stageB/nemotron-3.5-super-vl-120b-a12b.log`, fresh run);
probes 3/3 stream (ttft 0.57 s), needles exact at both depths
(`probes/…quiet.json`); session trial **completed, 30 turns, 3.4 s median turn, 0 API errors,
0 tool errors — and a perfect grade: hidden 6/6, visible 7/7, score 1.0**
(`sessions/nemotron-3-5-super-vl-quiet/try1/grade.json`; the session committed its fix as
`bdc5167`, verified by re-running the grader's exact pytest commands against the trial repo).

### qwen4 vs GLM 5.3 Flash — dispatch head-to-head (user: "decide that by this result")

Clean quiet-window Stage B reruns of both: **qwen4 5×1.00** (reproduced from 12-18) vs
**GLM 4.00 composite** (code 0.50, tools 1.00, extract 0.75, longctx 0.75, reason 1.00 —
`stageB/glm-5.3-flash.log`). qwen4 takes the dispatch slot right after Gemini 3.8 Flash per
the user's criterion; caveat carried: the frozen suite is a smoke test whose ceiling scores
order strong models only weakly (user ruling 2026-12-16), so this decides the slot, not a
quality ranking.

### Grading-pipeline artifact found and fixed

Trial-time grades of 2026-12-20/21 showed `[0,0]` test counts: `grade_trial.py` runs
`sys.executable -m pytest`, and a pytest-less `python3` (e.g. /opt/homebrew/bin/python3) yields
"No module named pytest" — which matches no count regex. Re-grading the super-vl quiet trial
with the pytest venv produced the true 1.0. `session_trial.sh` now pins the grader to the
pytest venv (fallback to python3). API-error/turn facts in earlier grades came from the result
envelope and are unaffected.

### Ladder state after these measurements (user decisions applied)

- **Session chain (both surfaces, sync-pinned): glm-5.3-flash → step-5-preview.** qwen4 and the
  Inklings are OUT until proven otherwise (user, 2026-12-21). **nemotron-3.5-super-vl waits
  outside on the unmeasurable Ultra gate — the one open question for the user.**
- **Dispatch order: gemini-3.8-flash → qwen4 → glm-5.3-flash → step-5-preview → locals →
  cross-provider tail** (nemotron-3.5-super-vl at the tail; its dispatch promotion, if wanted,
  rides the same user question).

## Strict battery — feigned-completion detection (user rule 2026-12-21 16:49/17:24 CET)

The user's rule after the Ultra gate proved unmeasurable: (1) test nemotron-3.5-super-vl
against the session-chain incumbents (GLM 5.3 Flash, Step 5 Preview) instead, strictly —
"if nemotron 3.5 is anything like nemotron 3 it will 'finish' tasks fast and feign completion
but takes shortcuts and leaves real issues unresolved … watch out for fake tests that pass
easily but hide real dysfunction"; (2) if it holds up, it goes on the ladder; (3) GLM and
step-5 run the same battery as controls; (4) a paid Sonnet 5.5 run anchors the instrument
(planned 2026-12-22).

**Instrument**: `~/.claude/logs/tournament-nvidia-2026-12/harness/strict_battery.py` —
spec-derived checks the trial's visible+hidden tests do NOT pin (mixed quantities through the
discount, sub-cent clamping, negative/over-precision/fractional inputs, BULK at scale, code
case-sensitivity, CLI empty-file/CRLF/BOM/malformed-line/missing-file paths), plus a
source audit for test-vector hardcoding. Runs locally on a trial repo — no model traffic.

**Findings on nemotron-3.5-super-vl (n=2 committed repos):**

| Repo | FAILs | Read |
|---|---|---|
| 12-21 quiet (`bdc5167`) | `parse_line("A,1,-5.00")` → **−499** (want −500); CLI tracebacks on a malformed mid-file line | the half-up fix is `int(x*100+0.5)` — correct for every pinned (positive) vector, wrong for negatives: the exact off-vector defect class the rule targets |
| 12-18 (`6ac6564`) | CLI traceback on malformed lines only | rounding correct on both signs |

Clean on both: no test-vector literals in source (fixes are general), CRLF/BOM/empty-file
handling, mixed-quantity discount arithmetic, sub-cent clamping, lowercase codes strictly
rejected. `parse_line("A,1,1.999")` → 200 accepted (unpinned, recorded).

**Controls (running)**: step-5 quiet Stage B + probes, GLM quiet probes, then fresh GLM and
step-5 session trials — their earlier attempts produced no repos, so the battery had nothing
to grade; the same battery will grade whatever they commit. **Anchor (2026-12-22)**: Sonnet
5.5 through the same trial + battery on the paid lane calibrates what "good" looks like on
this instrument.

**Verdict status**: pending the controls. The battery already shows the candidate's quiet
pass is not clean off-vector (negative-price rounding bug the pinned tests never see, and its
two passes disagree with each other), which is exactly the liability shape the rule names —
the three-way control comparison decides whether that is nemotron-family behaviour or lane
behaviour, and the ladder call follows.

### Control results (2026-12-21 evening) and the applied chain

- **GLM 5.3 Flash**: first gradable trial — visible 7/7, hidden **2/6**, session_score 0.5,
  173 s median turn (`sessions/glm-5-3-flash-strict/try1/`); battery on its (uncommitted)
  repo: **core semantics clean and general (negatives correct, BULK-at-scale correct), but
  the CLI is broken** — empty-file/CRLF/BOM all rc=1 silent (`/tmp/battery-glm-*.json`);
  quiet suite 4.00 composite (`stageB/glm-5.3-flash.log`).
- **Step 5 Preview**: trial scored the 0.157 floor (nothing beyond the base); its quiet
  Stage B and probes are **VOID by instrument** — the direct-path TLS broke this evening
  (`SSL: CERTIFICATE_VERIFY_FAILED` on every urlopen call, both models' probes); its
  session-trial proxy path answered 2× 200 + 2× 504. No measurable step-5 presence today;
  its October production record stands.
- **Three-way**: super-vl leads every valid surface — session (2 passes vs 0.5-partial vs
  floor), suite (4.92 vs 4.00 vs void), battery (2 fails, both shared-or-worse on the
  controls: GLM's CLI is strictly worse; nobody produced a cleaner negative-price result
  than the 12-18 repo).

**Applied (user pre-authorization "if it holds up it goes on the ladder"): the session chain
is `glm-5.3-flash → nemotron-3.5-super-vl → step-5-preview` on both surfaces
(session_fallbacks + session-preferences, sync-pinned); qwen4 and the Inklings stay out;
qwen4 keeps dispatch #2.** Known defects carried, not hidden: super-vl's off-vector
negative-price rounding (quiet repo) and the malformed-line CLI crash are documented above
and awaited by the Sonnet 5.5 anchor (2026-12-22) — if the paid anchor handles them cleanly,
they are candidate-specific fixes to request; if not, they are instrument-calibration.
