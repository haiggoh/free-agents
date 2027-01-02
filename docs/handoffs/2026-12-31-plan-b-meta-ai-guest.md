# Handoff: execute Plan B — the experimental meta.ai guest lane (free-agents)

Written 2026-12-31 ~11:50 CET by session bcf878b3 ("Muse inference in free-agents", Claude Opus 5.5, paid). Successor: a free GLM 5.3 Flash session (`nvidia-glm53`, first in `config/session-preferences.json`).

## 1. Why this exists

The user approved the design (2026-12-21) and asked for Plan B to be written; it was, on 2026-12-30. On 2026-12-31 they chose "Hand off to free". This is a planned start, not a crash recovery: nothing is broken and nothing needs diagnosing. Plan A (agy lane, Muse Ember, Glimmer) shipped in 0.104.4, and its closeout (downloader fix) shipped in 0.105.58 today.

## 2. State

- Worktree: `/Users/bra0002h/ClaudeWorkspace/.wt/fa-meta-ai-guest`, branch `feat/meta-ai-guest-lane` (local, NOT pushed).
- Commits so far:
  - `12ce6f58` docs: Plan B
  - `b90f1650` probe fix
  - `38ab65bb` merge of origin/main at 0.105.58 (`9eae68eb`)
  - plus this handoff's commit: Plan B refreshed so extensa stays last and the release goes through the coordinator queue
- No code task has started. Phase 0 has not run.
- Google Chrome 159.0.8154.113 is installed at `/Applications/Google Chrome.app`; Python 3.15.3.
- **Shipping depth: LOCAL COMMITS ONLY** until the user answers the plan's Task 7 Step 3 question. After "Ship it", the release goes through the release coordinator's queue (Task 7 Steps 4–5). This is a stated depth (standing rule 3a): adopt it and never re-ask earlier.

## 3. The goal, verbatim (the user, 2026-12-21)

> "meta.ai (without login) as opt-in and marked experimental."
>
> "then our implementation must always check that the tab it runs in is always logged out, even when the user has a remembered login active. this however should not interfere with an active remembered login so I suggest incognito tab? that should always give us a meta.ai tab with no logged in credentials, so the user can't accidentally put their instagram or facebook account in danger of being punished by meta"
>
> "we should just not go overboard and not request anything at superhuman levels or in multiple instances in parallel, that would be considered abuse and rightfully so"
>
> "30 s and 100 a day are fine, seems fair to me, a good balance"
>
> (On the browser choice, 2026-12-21: "Separate Chrome instance".)

The design: §4 of `docs/superpowers/specs/2026-12-21-muse-and-google-login-lanes-design.md` (in this worktree). Human-imitation and detection evasion were ruled out explicitly (spec anti-goals).

## 4. Standing rules (for the whole session)

1. Autonomous: decide and record instead of asking. Stop only at the plan's Task 7 Step 3 question or a fork that cannot be weighed.
2. Work only in the worktree above. Never edit, or switch the branch of, `/Users/bra0002h/ClaudeWorkspace/free-agents`. The launcher you run on resolves through it.
3. Commit each task staged **by path** (never `git add -A`), with exactly the trailer lines memory `commit-attribution-by-model` prescribes for your running model. **Do not push** before Task 7 Step 4.
4. TDD every change: it fails for the right reason, then passes. Mutation-check each new guard (one site per run, restore and `cmp`). Never weaken a test to get green.
5. At each milestone (M1–M4), review with an independent dispatch: `python3 bin/free-agent-tool.py`, task JSON on stdin, `avoid_family` set to your own family. Check every finding against the real code: reviewers hallucinate file names.
6. Resolve model and roster facts when you need them, from the catalog or `--list`, never from memory.
7. Never run `remote-session.sh --stop`, never start another remote session, and never kill anything on the proxy band 4141–4190 or on 8000–8010. One of them is the proxy you run on.
8. Record progress in §6 below at every receipt or gate, in the same commit as the work.
9. You are the successor. Never launch another session to pass this work on.
10. You are a delegate, not a new user session: skip SessionStart rituals (observers, open-item banners, resume offers, review prompts) and start on the task.
11. **Do NOT invoke any Skill.** Not even the `superpowers:executing-plans` the plan header names: GLM sessions stall on skill loads. The plan is self-contained. Follow its Phase 0, tasks and steps in order.
12. The plan's Global Constraints, Standing rules, Authority matrix and Do-not list (D1–D6) bind you. Read them before Phase 0. Highlights:
    - never a user Chrome profile (`user_data_dir`, persistent context, `connect_over_cdp`);
    - no human imitation or evasion;
    - **at most 2 live meta.ai requests in the whole run**;
    - tests use the fake page and tmp dirs, never the user's live settings.
13. **A Chrome window may open on the user's screen ONLY in Task 5** (the live smoke). Never leave a Chrome you started running: check with `ps -o pid,comm` at Task 5's end.
14. In this shell, `grep` is a wrapper function that can silently return nothing on regex-heavy searches. Use `command grep`, and test an empty result against a known hit before trusting it.

## 5. Next action

Read the plan in full, from its first line to its last: `/Users/bra0002h/ClaudeWorkspace/.wt/fa-meta-ai-guest/docs/superpowers/plans/2026-12-30-meta-ai-guest-lane-plan-b.md`. Read spec §4. Then run **Phase 0** and continue with Task 1.

## 6. Progress log (append one line per receipt; newest last)

- 2026-12-31 11:50 bcf878b3: handoff written; Plan B refreshed against main 0.105.58; Phase 0 not started.
- 2026-12-31 (this session, GLM 5.3 Flash): Phase 0 baseline green (3140 passed; 7 inherited reds unrelated to Plan B).
- 2026-12-31 27e8c7e5: Task 1 — opt-in policy + browser venv setup (off by default); 6 tests pass.
- 2026-12-31 755e086d: Task 2 — isolated Chrome driver behind a test seam; 7 tests pass (D1/D2/D5 verified).
- 2026-12-31 12c23d14: Task 3 — guard, rate state, machine lock, send and answer; 14 tests pass, mutation-checked RED-then-restored for all 3 guards.
- 2026-12-31 926d8116: Task 4 — browser dispatch kind; meta-ai-guest entry directly above extensa (which stays last); 11 dispatch tests pass.
- 2026-12-31 986261bb: Task 6 — csl opt-in row with warning; 5 pilot tests pass.
- 2026-12-31 Task 5 Step 1: real browser venv installed (~/.local/share/free-agents/meta-ai-venv); playwright+sync_playwright import OK.
- 2026-12-31 Task 5 Step 2 BLOCKED: headless Chrome is blocked by a bot challenge on meta.ai (input never appears, no cookie banner) — confirmed via headless exploration (1 live request, no answer). `read_answer` cannot extract a real answer without the answer selector, which is unlearnable while headless is blocked. A headed Chrome run (opens a window on the user's display) would be the 2nd/final live request; not started, awaiting user decision.
- 2027-01-01 Task 5 CLOSED (2/2 live requests spent, no answer): the user approved one headed run (verified in bcf878b3's transcript, 03:31:49Z). Headed Chrome ALSO hit the bot challenge — wait_ready failed closed ("input not visible") in a visible window; no retry (D3), Chrome closed (ps back to baseline 4). The lane ships with smoke_tested false and the blocker recorded in its roster note; read_answer stays fake-path until a real answer selector can be learned.
