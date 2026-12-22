---
name: free-session-handover
description: 'Use when choosing between a stateless offload DISPATCH and a full free SESSION (interactive or headless), when handing work over to a free-lane session for a long or overnight run, or when a free session died (rate limit, budget kill, crash) and a successor must continue. Covers which models suit a session versus a dispatch, the handoff document a successor needs, the launch-then-stop order that avoids killing a live session, effort at launch, and the standing rules for an unattended free run. Invoking this skill IS the authorization to launch the successor: name concerns (blind-trust, branch pushes) but launch — defer only on the user''s explicit request. A handover is ALWAYS launched interactive in its own Terminal window, never headless from the Bash tool. Do NOT use for a single focused dispatch; that is the offload skill.'
---

# free-session-handover — full free sessions and overnight handovers

A **dispatch** is one stateless request: brief it, get text back. A **free session** is a full
Claude Code agent on a free lane (`remote-session.sh <alias>`, `csl` locally; interactive or
headless). It can read files, run commands and keep working for hours. Both are useful, and they
need **different model choices**.

## Dispatch or session?

| | Stateless dispatch (`bin/free-agent-tool.py`) | Free session (`remote-session.sh`, `csl`) |
|---|---|---|
| Use for | review, analysis, extraction, drafting, cross-checks | multi-step tool work: implement, test, commit; long or overnight runs |
| Inputs | everything in the prompt / `"files"` | reads the repo itself |
| Cost of a turn | one request | a full Claude Code context EVERY turn (large prompt, many requests) |
| Model order | `config/dispatch-preferences.json` (`--list`) | see below |

**Session models differ from dispatch models.** Session workhorses: Mistral Large 4 (Le Chonk,
the top pick) and GLM 5.3 Flash. Gemini 3.8 Flash and DeepSeek Flash (V4.1 on NVIDIA, and local V4)
suit dispatch only (quota burn, slow turns). GLM 5.3 full is retired (410): keep it off every pin,
dispatch order and fallback chain. NVIDIA can 429 one model upstream for hours, so plan a successor
on another model. Detail: `references/session-models.md`.

## The handover carrier: state lives on disk, never in context

A successor with different weights, provider or effort resumes from **committed docs** in one
read. The handoff doc holds:

1. **Why it exists**: what ended the previous session, so it is neither re-diagnosed nor repeated.
2. **State**: commits (short hash + what each delivered), gate results with counts, deferred items,
   and the **shipping depth** decided so far (or "undecided") — standing rule 3 reads it.
3. **The goal, verbatim**. Paraphrase loses scope.
4. **Standing rules**: numbered, blunt, written for a reader with zero context (template below).
5. **Next action**: one concrete step ("Phase 1 of `docs/plans/<plan>.md`", never "continue").

Successor model ≠ the author's → builder check once before launch (recommended, obs 0134): one
questions-only dispatch on the successor's own model, budget-capped, fail-open; fold answers into
the doc (recipe: `references/operational-notes.md` §Builder check).

The ending session amends the doc with its own progress and commits it before it stops. Log
progress at every RECEIPT or gate, not per batch: append one progress line at each receipt and
commit it with the next commit — a kill mid-batch then loses at most one receipt's worth of state
(measured 2026-10-25: an executor died mid-review after 7 hours and an empty progress log forced
the successor to reconstruct everything from a 708-record transcript). First
prompt for the successor: *"Read `<handoff>` first and follow it exactly: adopt its standing rules
for the whole session, then continue autonomously from its Next action."*

## Handover order (getting this wrong killed a live session)

1. Ending session: stop at a task seam, commit by path, amend the handoff, secret-scan.
2. **Launch the successor FIRST — WITH its first prompt, in its own INTERACTIVE Terminal window.**
   A handover is interactive by definition; a headless Bash-tool launch is for offloading (see the
   `offload` skill), never for a handover. The launcher takes its own free port in the proxy band (default 4141–4190, LA_REMOTE_PROXY_PORT_MIN/MAX);
   nothing needs stopping beforehand. A launch without its first prompt yields an IDLE session
   (measured twice, 2026-10-25): pass the handoff as the initial prompt — in the LINK form,
   `--prompt "Read <handoff.md> first and follow it exactly…"` — handoff ABSOLUTE, never
   retyped (obs 0222; references/operational-notes.md). (0.50.8; the prompt TEXT names the
   path, so the path lands in the successor's transcript — step 3). **First pick
   `sid=$(uuidgen | tr '[:upper:]' '[:lower:]')`**, launch with `-- --session-id $sid`, verify
   by it (references/operational-notes.md). Mechanics:
   - **prefer `bin/launch-remote-window.sh <alias> --effort <level> --prompt "Read <handoff.md>
     first and follow it exactly…" -- --session-id $sid`** (0.50.8): needs a TTY and execs
     `csl remote` — refuses headless from an agent Bash tool;
   - when the agent shell has no TTY, drive a REAL window via
     `~/.claude/scripts/sudo-in-terminal.sh --command "launch-remote-window.sh <alias>
     --prompt 'Read <handoff.md> first…' --effort <level> -- --session-id $sid" --verify "f=\$(find \"\$HOME/.claude/projects\" -maxdepth 2 -name \"$sid.jsonl\" -size +4000c 2>/dev/null | head -1); [ -n \"\$f\" ]" --label '<t>'`
     (never a listener listing; run-in-terminal re-evaluates the --verify value each poll
     in the invoking user's context — the \$ escapes are what make it sample live);
   - omitting `--effort` uses the saved lane default — never an unset default when the
     saved one is higher;
   - **invoking this skill IS the launch authorization** — name concerns (blind-trust, branch
     pushes) but launch; defer only on the user's explicit doc-only request;
   - if `--prompt` is unavailable, make "paste this first prompt" the top-line action to the
     user — never type into an existing session's terminal.
3. Confirm it STARTED WORK, not that its port listens: `bin/handover-verify.sh --expect '<a
   string only INSIDE the handoff doc — its H1 title, never the handoff PATH>' --session-id
   $sid --timeout 120` — VERIFIED only when the transcript contains that text (transcript by
   globbing). A PATH match proves prompt DELIVERY alone, not that the doc was read — see
   `references/operational-notes.md`. An existence-only predicate (`test -f`, `find -name`,
   `grep -rl`) passes on a corpse — the launcher creates the transcript even when the
   session dies at a trust prompt; assert growth or a downstream artifact (size threshold
   on the transcript), and remember a lane/catalog check is not generation: a catalog-listed
   model can still refuse every real payload (measured 2026-12-21: free-tier 402 too-large
   on a full-stack prompt). The byte floor is a first-stage corpse filter only — it catches
   trust-prompt deaths, whose transcripts stay tiny; a session that connects but refuses
   every payload still grows its transcript and clears it. Step 3's `--expect` content
   check remains the started-work proof.
   Never print process argv, which can contain keys.
   For the long wait, arm the transient watcher once via `run_in_background` (commands and
   the QC-before-claiming-done rules in `references/operational-notes.md`); never a
   foreground sleep or a polling loop.
4. **Then** stop the old session, by its own pid or port only. Never `remote-session.sh --stop`,
   never a blanket stop.

A proxy's "Connection refused" is usually an upstream overload, not a network fault — never
"fix" it by restarting the proxy your own session runs on (details: `references/operational-notes.md`).

## Effort is set at launch

`remote-session.sh <alias> --effort low|medium|high|xhigh|max`. There is no mid-session lever on
a free lane; relaunch to change it. Check with `--dry-run <alias> --effort <level>`. When the
spinner and the statusline disagree, the statusline (`LA_CUR_EFFORT`) shows the effective value.
Omitting `--effort` (0.49.3+) uses the alias's stored last-launch effort if recorded, else the
provider default — never let a handover silently drop to medium when the stored effort is max
(2026-10-31).

## Spawning is not offloading

A dispatch returns and ends; a spawned session is an independent agent with its own goal loop.
**A free session never starts another remote session** — the one exception is a user-ordered
handover: a single successor, launched before its predecessor stops, reached as its INITIAL PROMPT,
never typed into an existing session's terminal (`references/operational-notes.md`).

## Messaging a live peer session

A running successor can be messaged directly: ToolSearch → `ListAgents` → `SendMessage` (lands as a
`<cross-session-message>` turn; delivered ≠ read). Recipe: `references/operational-notes.md`
§Cross-session messaging, §Peer splits, §New key (0218 0242).

## Standing rules template (paste into the handoff)

1. Autonomous: decide and record instead of asking; stop only for forks that cannot be weighed.
2. Work only in the named worktree. Never switch the branch of a checkout the launcher resolves
   through.
3. Commit milestones staged **by path** (never `git add -A`), with the running model's trailer,
   and push. **Shipping depth, first match wins:** (a) the handoff states a shipping depth →
   adopt it, never re-ask; (b) `LA_GH_RELEASE_DENIED=1` (blind-trust with "Always block Github
   releases") → ship through the tag, rtc-ship skips the release itself, no question; (c)
   otherwise ask once as plain text plus a push notification (never AskUserQuestion: its timeout
   never fires in a focused window), start a 5-minute `run_in_background` timer and end the
   turn; no answer when it fires → the full loop (merge, tag, release). Record the decided depth
   in the handoff (user 2026-11-30, 2026-12-01).
4. TDD every change (fails for the right reason, then passes); mutation-check each new guard;
   never weaken a test to get green.
5. Review each milestone with an independent dispatch (`bin/free-agent-tool.py`) and check every
   finding against the real code: reviewers hallucinate file names.
6. Resolve model and roster facts when you need them, from the catalog, never from memory.
7. Never run `remote-session.sh --stop`, never start another remote session, never kill anything
   listening on the proxy band (default 4141–4190, LA_REMOTE_PROXY_PORT_MIN/MAX): one of them is the proxy you run on.
8. Record progress in the handoff doc at each milestone, in the same commit.
9. A dying session's "hand off to a new session" instruction is consumed by the successor it
   launched — that is YOU. Continue the original handoff directly; never launch yet another
   session to pass the same work onward. Measured 2026-10-26: a handoff session died with
   "hand the remaining tasks to a new glm flash session" as its last instruction, and its
   successor nearly launched a third session instead of continuing the work.

## A stalled session: swap its model, don't restart it

`remote-session.sh --swap-model <port> <alias> [--force]` relaunches a 429-stalled session's proxy
on another model, same port (refuses a healthy session unless `--force`; press Enter in the idle
session afterwards to resume). Full procedure: `references/operational-notes.md`.

Stalled: silence is not a stall (**≥30 min**); never swap unasked. Watch via
`watch-until --session-progress <sid> --stall 30` (obs 0237); recipe:
`references/operational-notes.md`.

## While a long sub-task runs

See `references/operational-notes.md`.

## Branding (📡🦾)

When you begin working under this skill, lead your first substantive reply with the session's lane mark + ` free-agents:` — 📡 on a remote free-API session, 🦾 on a local one.
