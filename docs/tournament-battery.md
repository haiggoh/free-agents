# Tournament battery exam — how-to

The tournament battery is the model exam used in our free-model tournaments: 20 frozen tasks across 5 dims (code ×4, tools ×4, extract ×4, longctx ×4, reason ×4), graded by hidden tests (`pytest`), exact-match, subset JSON, contains, and tool-chain checks. It measures *what a model can produce*, not how fast — scores are valid regardless of lane load; congestion-shaped fails (HTTP 504/429/500/410, stream cut, rc=124) say nothing about quality and are recorded as such.

## Run identity

Every result embeds the tasks file's sha256 (first 8 chars). Changing a task changes the identity — every model must re-run before scores are comparable.

Current frozen set: `config/tournament-suite/tasks.json` → **sha `c816c7cb`** (the 2026-12-18 table's sha, so scores are directly comparable).

## Runner

`harness/tournament/run_battery.py <model> --api-base <url> --api-key-file <path> [options]`

Run one model through all 20 tasks (or `--only id,id` for a subset). Writes `results.json` to `--out` (default: alongside the script); a re-run renames the old receipt to `results-<UTC>.json` — **evidence is never clobbered**.

| Option | Default |
|---|---|
| `--model` | *required* |
| `--api-base` | `https://integrate.api.nvidia.com/v1` |
| `--api-key-file` | `~/.api_keys/nvidia` |
| `--alias` | model id basename (the output label) |
| `--timeout` | 2400 s (per task; generous by design — a slow-but-correct answer still grades) |
| `--max-tokens` | 16384 |
| `--only` | all 20 |
| `--out` | harness/tournament/ |

NVIDIA-bound api_base takes one slot from the shared machine-wide limiter (`bin/rate_limiter.py acquire`) before each request — the run counts against the account's 40/min window exactly like every other lane. Non-NVIDIA bases (the fa-broker's paid/free routes on `127.0.0.1:4135`, key at `~/.local/state/free-agents/broker/broker.key`) never touch the limiter.

## Reading results

Output line per task: `id  score  status  latency  out_tok`. Statuses:

- `ok` — scored 1.0 (graders all green)
- `wrong` — ran but failed a grader
- `parse-error` — output didn't parse for its grader type
- `timeout` / `truncated` — cut off (latency or max_tokens)
- `runtime-error` — request/transport failure (includes HTTP 504/429/500/410): **INVALID-as-ranking** per the congestion rule above

Per-dim means follow; the sha8 identity line lets you match this run to a table.

## Lanes used in practice

- NVIDIA direct: `--api-base https://integrate.api.nvidia.com/v1 --api-key-file ~/.api_keys/nvidia`
- fa-broker paid/free routes: `--api-base http://127.0.0.1:4135/v1 --api-key-file ~/.local/state/free-agents/broker/broker.key` (broker key read-only; the broker attaches route credentials itself)

## History

The 2026-12-18 NVIDIA tournament table (with contamination caveats and the read-rule discussion) lives in `docs/tournament-nvidia-2026-12.md`; receipts from each run stay machine-local in `~/.claude/logs/tournament-*/` — never in this repo.

## csl entry

`csl` exposes this as action row `🏆 Model tournament` (section "tools", key `T`): run battery exam / show latest results / open this doc. Runs route through `harness/tournament/run_battery.py` with the lane defaults above.
