# Model tournament battery — design (2026-12-29)

## Intent and why
Make the model-tournament battery exam a first-class, findable instrument instead of re-deriving its invocation from a historical report every time. Instruments (scripts + docs) move into the repo; receipts stay machine-local in `~/.claude/logs/tournament-*/`.

## Goals / non-goals
- Go: `harness/tournament/run_battery.py` runs all (or --only some) frozen tasks against any OpenAI-compatible lane (model id + base + key file), counts NVIDIA-bound requests against the shared machine-wide limiter, prints the tasks-file sha8 identity and per-task score/status/latency/out_tokens, writes timestamped receipts.
- Go: `docs/tournament-battery.md` how-to: what the battery is, run identity rule, both lanes, budget conventions (900–2400 s / 16384 tokens), reading results, receipts layout.
- Go: `csl` 🏆 row: run battery exam / show latest results / open how-to — house menu grammar (numbers are actions, `b` back, `q` quit).
- Non-goal: Stage-A session trials or probe automation in this pass.
- Non-goal: new providers.

## Constraints (verbatim from plan)
- No literal `/Users/…` home paths in shipped content.
- Every script supports `--help`; unknown flag exits non-zero.
- Run identity: every receipt embeds the tasks-file sha256 (first 8 chars).
- NVIDIA-bound requests only (`"nvidia" in api_base`) take a `rate_limiter.py acquire` slot.
- Commits carry `Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>` then `Co-Authored-By: GLM 5.3 <noreply@z.ai>`.

## Review focus (input classes no task's tests pin yet)
1. Retired/unreachable model id (HTTP 410/404/504): runner reports per-task error, continues — never aborts remaining tasks.
2. Non-NVIDIA `--api-base` does NOT consume limiter slots.
3. Missing/unreadable `--api-key-file`: exit non-zero naming the file.
4. csl action-key collision: `check_action_table` fails loudly.
5. Receipt clobber: re-run into existing `<out>/results.json` writes a timestamped suffix instead of overwriting.
