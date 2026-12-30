---
name: offload
description: 'Use when PLANNING or decomposing ANY multi-step task, and whenever your plan involves reading, searching, summarizing, transforming, drafting, extracting, or editing across files — regardless of whether cost is mentioned. Routes delegatable work to a $0 lane — a LOCAL model or a REMOTE free API — instead of cloud tokens, choosing per task between a stateless dispatch (one request: review/extraction/drafting/cross-check; inputs via "files" since a dispatch cannot read the disk), a headless free SESSION in the background (multi-step tool work while you stay in this session), and a paid subagent only with a stated reason. Explicit triggers: starting a multi-step plan (especially under a budget constraint / Credit Efficient Mode), "save cost/tokens", "offload this", "use the local model for this", or any delegation once free/local agents are mentioned — the Agent/Task tool cannot reach a free model and defaults to a full-price subagent. Note free REMOTE APIs reach far larger models than local, so difficulty alone is not a reason to stay on the paid gateway. Do NOT use it to offload architecture, security-critical, or final-review work. A HANDOVER (successor session the user types into) is never launched from here headless — that is the free-session-handover skill, always interactive in its own window.'
---
# offload — send the legwork to a $0 lane (local model or remote free API)

The biggest cost saving in Claude Code is not a cheaper cloud model — it's **$0 compute on a free
lane**. Keep a capable cloud model for judgment; delegate bulk/mechanical legwork to a free lane —
a local model (private, unlimited) or a remote free API (bigger models) — via dispatch. This applies
with or without a spending cap.

**Already on a FREE session?** (`ANTHROPIC_BASE_URL` is `localhost` — check the endpoint, never a
label or a document.) Offloading then saves no money; the reason that still holds is QUALITY: an
adversarial review or independent cross-check from a different model family (see *Council routing*)
often finds what this session's own model misses.

## ⛔ READ THIS FIRST — the built-in `Agent` tool CANNOT reach a free model

In a CLOUD (paid) session, `Agent`/`Task` accepts only first-party paid tiers; `model="local"` or
`"free"` is rejected, and **omitting `model` runs a FULL-PRICE subagent** — the illusion of
delegation. (Exceptions since 0.27.0: inside a FREE session, subagents already run on that free
endpoint; and with `FA_REPLACE_AGENTS=1` a hook redirects a cloud `Agent` call to
`bin/free-agent-tool.py` — check the task shape yourself first: a stateless dispatch cannot read
the disk.) The only free routes are HTTP dispatch or a free session:

```bash
bin/free-agent-tool.py        # stdin {"prompt","files"} → maintainer's model order, fails over; --list
bin/remote-agent-dispatch.py  # → free REMOTE API model (bigger + smarter)
bin/librarian-dispatch.py     # long/streaming generations (SSE)
bin/lowkey-cli.py             # (alias lk) free LOCAL model
bin/csl                       # a full interactive session on either free lane
```

Persist a dispatch result with `free-agent-tool.py --out FILE` — it writes the FULL envelope (`content`, `model_used`, `route`, `attempts`, …) atomically; never save `content` alone.

Self-check before you claim you offloaded anything: **name the process that ran the tokens.** If
the answer is not "a localhost port" or "a free provider's API", it was not free.

<!-- fa:routing:begin — SINGLE SOURCE OF TRUTH for the routing text the hooks emit verbatim.
     0.54.0: hooks/cloud-agent-intercept.py and hooks/offload-nudge.py read this block via
     bin/offload_routing.py; editing it changes the hooks. Keep under 1,500 bytes. No model
     NAMES here (rosters rot — point to `bin/free-agent-tool.py --list`). Tests pin exact
     phrases by substring: BEFORE editing, `grep -rn assertIn tests/ | grep -i -e routing -e nudge`
     for the full list — a line wrap inside a pinned phrase breaks it (2026-11-27). -->
## Default routing on a PAID session — decide the route BEFORE the call

1. **Shape test: text in / text out, or must it read files / run commands?** Three free routes:
   - `free:dispatch` — STATELESS, text only: `python3 bin/free-agent-tool.py` with
     `{"prompt": ..., "files": [paths]}` (no disk; `--list` = preference order).
   - `free:session` — files/commands: a headless SESSION, `run_in_background`:
     `remote-session.sh <alias> --prompt-file <brief.md> -- -p --output-format json < /dev/null`.
   - `free:handover` — interactive successor window: `free-session-handover`.
2. **Plans: tag EVERY task** `free:dispatch|session|handover` or `cloud:<checkable reason>`;
   tool use is never a cloud reason. Untagged plans are refused (opt out:
   `cloud_session_env.py set plan_check 0`).
3. **Announce the ROUTE + first rung BEFORE; report `model_used`/`family` from the
   result envelope AFTER** (fall-over ladder — obs 0227). Brief with `brief-the-delegate`;
   system prompt: `config/remote-agent-system-prompt.txt`; fan-out:
   `superpowers:dispatching-parallel-agents`.
4. **A paid subagent only with a stated reason** (security-critical, final check), once the
   task's OWN free route is exhausted (`"paid_fallback_allowed": true`):
   exhaustion alone never permits paid; the mark lets the ONE stated-reason call through.
   A failed dispatch chain is not by itself a reason — try the OTHER free route first.
<!-- fa:routing:end -->

Notes outside the pinned routing block: `free:session` lives only as long as THIS session — a
run that must outlive it (long, overnight, budget pressure) is a `free:handover`; and a
headless `-p` session has no inbox (SendMessage is refused), so every instruction goes in the
brief and progress is watched with `watch-until --session-progress <sid> --stall 30` (obs
0207). Free session, paid agents wanted? (0.81.0) `bin/fa_paid_grant.py --quote '<user's exact
words>'` arms paid calls for that ONE session — no global `set route agent paid`.

## Reporting background offloads — two visible reports, never thinking-only

A background (`run_in_background`) completion notice shows only the Bash `description` and
the exit code, so: (1) at launch put the resolved model in the description —
`free dispatch: <task> — <model> @ <provider> (effort <lvl>)` (`remote-session.sh --list` /
`free-agent-tool.py --list` resolve them; never guess ids); (2) say what you launched in your
VISIBLE reply, not only in thinking; (3) when it returns, report in one visible line: model,
provider, effort, `exit code 0` = success, where the result lives (`--out FILE`, or
RUN_DIR/result.json for `--background`); non-zero: what failed and what you did.

## Waiting on a background offload — arm the watcher, never poll

`watch-until --session-progress <session-id> --regex '<handoff path>' --deadline 15m` for
"started", then `watch-until --session-progress <session-id> --stall 30 --proxy-log
"$TMPDIR/local-agents-remote/proxy-<port>.log" --deadline 8h` for "still alive" (never below 30 — watch-until refuses it, obs 0237) — both with
`run_in_background`; never a foreground `sleep`, never a polling loop. A STALL verdict names
the proxy-log cause (e.g. "NVIDIA 429") — propose `remote-session.sh --swap-model <port>
<alias>`; do not swap unasked. Report the verdict line visibly when it exits (section above).

For a dispatch log: `watch-until --file-regex <dispatch-log> 'FA_STATUS: (FAILED|DONE)' --deadline 2h` (details: `references/offload-in-depth.md`, "Watching a dispatch").

## Decide at decomposition — annotate every step before reading any input

Annotate each plan step `local:<role>` (free local model, default `operator`), `remote:<provider>`
(free remote API — also $0; reach for it when a step needs more brains than local has),
or `cloud:<reason>` (paid; the minority — the reason must be checkable and name its expiry).
Waiting until mid-work means the cloud tokens are already spent. A plan that comes out with
**zero** local/remote steps owes one explicit sentence at plan level saying why nothing qualified.

**What qualifies for local — the positive test:** a self-contained transformation over many
similar inputs whose output is **checkable against the source** — extraction, classification,
mechanical edits, first-pass drafts that get reviewed anyway. "Too hard to delegate" is a SPEC
gap, not a model limit: split it into `cloud:spec` (write the design) + `local:` (the slices it
produces). `quality-critical` and `not worth offloading` are jointly exhaustive escape hatches —
watch the distribution, not each step. Inputs too big to attach: split the work into a
deterministic extractor (rows with `file:line`) plus a dispatch that only CLASSIFIES those rows —
the model judges rows, it never recalls them, and every label is checkable (obs 0229).

## Local server lifetime — decide it when you dispatch

A dispatch that lands on a LOCAL model holds that model's server only as long as it declares:
`"server": "once"` (the default) stops it right after the reply, on success or failure, unless
someone else holds it; `"server": "run"` keeps it for the rest of THIS session (released at
SessionEnd, or early with `free-agent-tool.py --release PORT`). Plan it: pass `"run"` only when
more dispatches to the same local model follow in this session; a one-off stays `"once"`.

## Council routing — pick by role, review across families

Dispatches take `"role"` (operator/reasoner/validator/utility; anything else is refused
loudly) and `"avoid_family"` (a roster family from `bin/free-agent-tool.py --list`; unknown
names are refused loudly). The default lane order is the roster order ∩ role ∩ live
availability, printed before the first attempt (obs 0162): entries whose `roles` omit the
role are excluded, role-less entries stay, an explicit `"lanes"` pin is never role-filtered,
and a role nothing matches falls back with `"role_matched": false`. For an adversarial
review, family diversity beats same-family strength; pass on the `"family_avoided": false`
warning rather than treating the review as cross-family. Gemini 3.8 Flash is dispatch-only as
a headless session (obs 0242) — never pick it for a `-p` session lane.

## Dispatch reviews: ask only what the payload can answer

A stateless dispatch has no tools, no disk, no test runner, no diff — asked a question its inputs
cannot answer, it does not decline: it **confabulates** in the same register as a real finding
(measured 2026-10-29: 25 findings, 2 real). Classify before briefing: answerable from attached
files → safe (require `file:line` + the triggering input per claim, never trim the test file from
the payload); needs execution or a diff → escalate to a free session; needs a design verdict →
don't ask. **Triage every finding against the real code before acting on any.**

## Keep on the PAID model

Architecture/design decisions, tricky debugging, security-sensitive logic, the FINAL
review/verification, and the orchestration & judgment itself. But check the free REMOTE lane
before concluding "this needs the paid model" — "too hard for a local 27B" argues for a 550B
*free* remote, not for spending. Verify free-lane output against ground truth before trusting it
(a smaller model's failure mode is plausible-but-wrong).

---

Long-form material — the remote-vs-local lane axes and size filtering, concrete dated model picks
(rosters and ids rot: verify live with `bin/remote-session.sh --list` and `bin/la-roles.sh`), the
briefing checklist, the mutation-testing rule, the supervised offload loop, streaming dispatch
mechanics, and advanced parallel local sessions — lives in
[`references/offload-in-depth.md`](references/offload-in-depth.md).

## Branding (📡🦾)

When you begin working under this skill, lead your first substantive reply with the session's lane mark + ` free-agents:` — 📡 on a remote free-API session, 🦾 on a local one.
