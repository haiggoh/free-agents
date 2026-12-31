# Dispatch guards implementation plan

> **For agentic workers:** REQUIRED SUB-SKILL: use superpowers:executing-plans (native execution, standing user decision 2026-11-05 — never subagent-driven) to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax.

**Status:** in-progress

> Adopted and self-reviewed by driver session 378bd315 (re-appointed by the user 2026-12-08 17:37 CET) against the spec and the live worktree: every referenced file verified present; line refs spot-checked (`candidates()` :675, `run()` :1110 with call sites :1149/:1216/:1439, `_local_chat` :418, tier resolution :952-958); the ship command corrected from `bin/rtc-ship.sh` to the `rtc-ship.sh` CLI on PATH (run-to-completion plugin). The original draft by session a6881f20 is backed up outside the repo before this edit.

> **Lasting Plans:** when every task below is done, set the Status line to `completed` by running `lasting-plans complete "docs/superpowers/plans/2026-12-08-dispatch-guards.md"` as the closing step.

**Goal:** ship the six approved dispatch guards (fail-fast status lines, loud caps, liveness-is-not-capability records, no silent substitution, locals load before judged, ladder hygiene) inside free-agents itself, as one minor release shipped from a worktree onto `main`.

**Architecture:** runtime guards live in `bin/free-agent-tool.py` + `config/dispatch-preferences.json` + `bin/local-llm-hotswap.sh`; verification records live in machine-local state under `$LA_USER_STATE_DIR`, never in the repo; skills and the SessionStart primer carry the copy-pastable recipes; the ship loop is the `rtc-ship.sh` CLI on PATH (run-to-completion plugin) driven from this worktree.

**Tech Stack:** Python 3 (`bin/free-agent-tool.py`, 1529 lines), bash (`bin/local-llm-hotswap.sh`, `bin/watch-until`), pytest suite in `tests/` (parallel per rtc-ship.json test_cmd), JSON config.

**Spec:** `docs/superpowers/specs/2026-12-08-dispatch-guards-design.md` (user-approved 2026-12-08, commit 7c4ed292 on branch `design/dispatch-guards`). The plan argues from the spec; the executor reads both.

## Authority matrix

| Operation | Verdict |
|---|---|
| Edit + commit in this worktree (`.wt/fa-dispatch-guards`, branch `design/dispatch-guards`) | allowed now |
| Push `design/dispatch-guards` to origin | allowed (user okayed 2026-12-08) |
| Merge to `main`, tag `v*`, GitHub release, `claude plugin update` refresh | NEEDS separate user permission — gate at Task 8. Ask ONCE per standing rule 3(c): plain text + push notification + 5-min `run_in_background` timer; no answer when it fires → full loop (merge, tag, release). `LA_GH_RELEASE_DENIED=0` and the takeover handoff states no depth, so nothing is pre-decided |
| Kill/restart anything on ports 4141–4190 or 8000–8010 (incl. this session's own proxy) | PROHIBITED |
| Switch the canonical checkout's branch (it stays on `main`; resolve it via `bin/free-agents-resolve.sh`) | PROHIBITED — worktree only |
| Hand-edit the installed plugin cache or `installed_plugins.json` | PROHIBITED — source repo + version bump + `claude plugin update` |

Task-8 gate question, verbatim: "Ship free-agents <version> dispatch guards? Options: full loop (merge + tag + release + refresh + dogfood) / branch backup only / hold."

## Phase 0 — forced preflight (before any mutation)

The executor first writes exactly three sentences connecting this phase to the final outcome, then runs read-only discovery:

1. From the worktree: `git status --porcelain --branch` → clean, on `design/dispatch-guards`; `git ls-remote origin design/dispatch-guards` → matches HEAD.
2. Canonical checkout untouched: resolve it with `bin/free-agents-resolve.sh`, then `git -C <canonical> branch --show-current` → `main` and `git -C <canonical> status --porcelain` → empty.
3. Baseline suite (serial, once): `pytest tests/test_dispatch_order.py tests/test_dispatch_fallback.py tests/test_local_dispatch_fallback.py tests/test_free_agent_tool_preferences.py tests/test_watch_until.py tests/test_hotswap_wait_ready.sh -q` — record the pass count as the baseline.
4. Caller grep (builder-check answer 5): every caller of `bin/free-agent-tool.py` outside tests — record who relies on silent local fallback; default is hard cutover with `FA_DISPATCH_ALLOW_UNVETTED=1` opt-in, CHANGELOG migration note in Task 8.
5. Hotswap repro (builder-check answer 8): reproduce exit-1-after-`SUCCESS_PORT` on demand, 3 tries, fixture model dir in a temp dir. If it does not reproduce, that fix splits into its own release.
6. Tool availability: `bin/free-agent-tool.py --help` exits 0; `command -v pytest`.

An unverifiable prerequisite pauses the dependent task; say which.

## Global constraints

- Work ONLY in the worktree. Stage by path, never `git add -A`.
- Every commit carries BOTH trailers, harness line first, then the running model's line from memory `commit-attribution-by-model` (re-resolve from the proxy yaml at commit time; this lineage runs `mistral-large-4-1t-a52b` → `Co-Authored-By: Mistral Large 4 "Le Chonk" 1T-A52B <noreply@mistral.ai>`).
- TDD: each guard's test is written and seen RED first; each new guard gets a mutation check (plant the bad variant → red → restore → green). Never weaken a test for green.
- Tests never read real machine state: conftest fences `LA_USER_STATE_DIR` to a temp dir (tests/conftest.py:107-221).
- Envelope backward compat: ADD fields only; never rename/remove `content`, `model_used`, `route`, `attempts`, `display`, `family`, `role` (bin/free-agent-tool.py:13-20, 51-52).
- No machine-specific paths in shipped code/config (Playbook-portable-repos); per-machine entries stay in `config.local.sh`/overlays. New state goes under `$LA_USER_STATE_DIR`, never into the repo.
- Status lines go to stderr; stdout stays envelope-only (builder-check answer 6).
- Full-suite runs parallel via the `test_cmd` in `rtc-ship.json` (authoritative — currently `pytest -q tests -p no:cacheprovider -n 12 -m 'not load_sensitive' --timeout=900 --timeout-method=thread`); targeted reruns serial.
- Every script keeps `--help` as a first-argument exit-0 behavior.
- Ports 4141–4190 and 8000–8010 are never touched; local verification generations use one-shot holders and `bin/la-evict.sh --tier 0` afterwards.
- The 2026-11-18 "caller override is authoritative" decision is revised, not deleted: overrides stay honoured, but are announced and named in the verdict.

## Review focus

1. A pinned dispatch silently crossing into unvetted locals → Task 3 test pins the pool boundary and envelope `substituted`.
2. Envelope consumers breaking on changed fields → Task 3 test pins the old field names still present.
3. A watcher that cannot tell FAILED from DONE → Task 1 test pins distinct markers on both paths.
4. Cap flag missing when no override is set / false flag on the default tier → Task 2 tests both directions.
5. Verification records leaking into the repo → Task 4 test asserts no repo file changes and state lands under the fenced `LA_USER_STATE_DIR`.

## Tasks

### Task 1: F — fail-fast status lines + shipped watcher recipe (top priority, user: "very important")

**Files:**
- Modify: `bin/free-agent-tool.py` — emit fixed status lines on stderr at every event: `FA_STATUS: LANE_FAILED <id> <error-class>` per failed attempt, final `FA_STATUS: DONE <served-id> <pool>` or `FA_STATUS: FAILED <reason>`; grammar documented in `--help`.
- Modify: `bin/watch-until` — verdict line distinguishes the match class: `DETECTED-FAILED: <line>` vs `DETECTED-DONE: <line>` when the pattern keys on FA_STATUS; default behavior unchanged otherwise.
- Create: `tests/test_dispatch_status_lines.py`
- Modify: `skills/offload/SKILL.md` — add the copy-pastable one-command recipe built on the above.

**Interfaces:** produces the `FA_STATUS:` grammar that Tasks 3 and 6 watchers key on; envelope unchanged.

- [ ] Step 1: write `tests/test_dispatch_status_lines.py` pinning: a fixture run with one failing fake lane then a succeeding one prints `LANE_FAILED` then `DONE <id> curated`; an all-fail run prints final `FAILED`; stdout carries only the envelope.
- [ ] Step 2: run it, see RED (no FA_STATUS lines exist).
- [ ] Step 3: implement the stderr emission + watch-until verdict split.
- [ ] Step 4: run, see GREEN; mutation: delete the `DONE` emission → RED → restore → GREEN.
- [ ] Step 5: `git add tests/test_dispatch_status_lines.py bin/free-agent-tool.py bin/watch-until skills/offload/SKILL.md && git commit` (both trailers).

### Task 2: A — caps flagged loudly, never silently written off

**Files:**
- Modify: `bin/free-agent-tool.py` (~L1030–1057, the "honoured as requested" override path): when a caller cap is below the machine tier value, print a stderr flag at start (`free-agents: caller cap <N>s is tighter than tier <T> (<M>s) — a timeout here means the cap cut it, not the lane`) and add envelope field `cap_note`; timeout verdict text names the cap: `cut at caller cap 420 s; tier patient allows 1800 s`.
- Create: `tests/test_dispatch_cap_flag.py`; update `tests/test_dispatch_none_timeout_0562.py` if it pins the old verdict text.

**Interfaces:** consumes the tier resolution at ~L952–973; produces `cap_note` read by verify-delegated-work (Task 7).

- [ ] Step 1: RED test: fixture tier `patient` (1800 s) + caller cap 420 s → assert stderr flag and verdict naming both numbers; assert NO flag when no override is set.
- [ ] Step 2: run, see RED.
- [ ] Step 3: implement.
- [ ] Step 4: GREEN; mutation: drop the flag → RED → restore.
- [ ] Step 5: commit by path.

### Task 3: C — no silent substitution

**Files:**
- Modify: `bin/free-agent-tool.py`
  - `candidates()` (~L675): remove the role-based matching/rest reorder; the request's `role` stays an input (task exceptions + thinking defaults, ~L660–672 unchanged) but no longer reorders.
  - Tag each entry with `pool`: `curated` (from `config/dispatch-preferences.json` order) vs `unvetted` (from `local_fallback_entries()` ~L621).
  - `run()` (~L1110, call sites :1149, :1216, :1439): when the input names lanes, stop at the pool boundary — end with `FA_STATUS: FAILED pool-boundary` and do NOT append unvetted locals unless `FA_DISPATCH_ALLOW_UNVETTED=1`; ordinary dispatches keep local fallback as last resort.
  - Envelope gains (additive only): `requested`, `served_by`, `pool`, `substituted`.
- Modify: `config/dispatch-preferences.json` — add `"task_exceptions": {"validator": {"order": ["<glm id>", "<mistral id>"], "evidence": "ri-picked-up-92; GLM runs full tool sessions"}}` and a per-entry `"capabilities": {"tool_sessions": true}` field; update the `description` text (roles no longer reorder).
- Modify: `tests/test_dispatch_order.py` (role-no-longer-reorders — RED first), create `tests/test_dispatch_pools.py`.

**Interfaces:** consumes Task 1's FA_STATUS lines for the boundary verdict; produces envelope fields checked by Task 7 skills.

- [ ] Step 1: RED tests: role=`validator` does not reorder a fixture ladder; pinned lanes never cross into unvetted pool and envelope says `substituted: false, pool: curated, served_by: <id>`; with `FA_DISPATCH_ALLOW_UNVETTED=1` the fallback happens and envelope says `substituted: true, pool: unvetted`; old envelope fields (`content`, `model_used`, `route`, `attempts`) still present.
- [ ] Step 2: run, see RED. Step 3: implement. Step 4: GREEN; mutation: restore role reorder → RED → restore.
- [ ] Step 5: commit by path.

### Task 4: B — last-verified records + `--list` column

**Files:**
- Modify: `bin/free-agent-tool.py` — on every successful real dispatch, update `$LA_USER_STATE_DIR/dispatch-verification.json` (`{id: {last_ok: <date>, last_payload_bytes: <n>, last_fail: <date|null>}}`); `--list` shows `verified <date> ≤ <payload>` or `unverified since <date>` / `failed since <date>`; staleness threshold N=7 days, documented in `--help` and pinned by test.
- Create: `tests/test_dispatch_verification.py` (uses the conftest `LA_USER_STATE_DIR` fence; asserts no repo file changes).

**Interfaces:** consumes nothing new; feeds Task 6's Phase 0 verification pass.

- [ ] Step 1: RED test: fixture dispatch success writes the record under the fenced state dir; `--list` renders `unverified since` for an entry with no record; repo tree unchanged (`git status --porcelain` empty after test).
- [ ] Step 2: run, see RED. Step 3: implement. Step 4: GREEN; mutation: write the record into the repo → the git-status assertion goes RED → restore.
- [ ] Step 5: commit by path.

### Task 5: D/E — locals load before they are judged; hotswap exit bug

**Files:**
- Modify: `bin/free-agent-tool.py` `_local_chat` (~L418): on a `{"detail": "model loading"}` reply, poll bounded (max 600 s, 5 s interval, documented in `--help`) instead of raising; only then fail with a clear error.
- Modify: `bin/local-llm-hotswap.sh` readiness (~L214 success path): readiness = one minimal real generation, not `/v1/models` answering 200; fix exit-1-after-`SUCCESS_PORT` only if Phase 0 reproduced it (else split into its own release).
- Create: `tests/test_local_chat_loading_wait.py` (fake server fixture returning `model loading` twice then `choices`); update `tests/test_hotswap_wait_ready.sh`.

- [ ] Step 1: RED test: fake local server answers `model loading` twice then a real answer → tool waits and succeeds; assert it does NOT raise on the first `model loading`.
- [ ] Step 2: run, see RED. Step 3: implement. Step 4: GREEN; mutation: treat `model loading` as failure again → RED → restore.
- [ ] Step 5: commit by path.

### Task 6: ladder hygiene — Nemotron exclusion + verification pass

**Files:**
- Modify: `config/dispatch-preferences.json` — move the Nemotron 3 Ultra entry out of `order` into `"exclusions": [{"id": "...", "reason": "ri-picked-up-92 QC incident; user decision 2026-12-07"}]`.
- Modify: `bin/free-agent-tool.py` `candidates()`/`--list`: skip excluded ids everywhere.
- Create: `tests/test_dispatch_exclusions.py`.

- [ ] Step 1: RED test: excluded id never appears in `candidates()` or `--list` output, with the reason visible in `--list -v`.
- [ ] Step 2: run, see RED. Step 3: implement. Step 4: GREEN; mutation: exclusion not applied → RED → restore.
- [ ] Step 5: verification pass — one real generation per curated ladder entry via `bin/free-agent-tool.py`, machine patient tier, Task-1 watcher armed, one-shot holders, `bin/la-evict.sh --tier 0` after; results land in the Task-4 records (this settles local DeepSeek). Record the pass as a receipt.
- [ ] Step 6: commit by path.

### Task 7: skills + SessionStart primer

**Files:**
- Modify: `skills/offload/SKILL.md`, `skills/verify-delegated-work/SKILL.md`, `skills/brief-the-delegate/SKILL.md`, `skills/continue-on-fallback/SKILL.md` — check envelope `served_by`/`pool`/`substituted` and refuse a silent swap; never pick a lane by ping latency; no caps tighter than the machine tier for durable work; include the Task-1 watch recipe.
- Modify: `hooks/knowledge-primer.py` — one terse line per failure shape A–F.
- Create: `tests/test_dispatch_primer_lines.py` (pin the new primer lines; RED first).

- [ ] Step 1: RED primer test. Step 2: implement. Step 3: GREEN; mutation: drop one primer line → RED → restore. Step 4: commit by path.

### Task 8: CHANGELOG, version bump, ship (GATED)

**Files:** `CHANGELOG.md` (migration note: silent local fallback removed for lane-pinned dispatches — opt in with `FA_DISPATCH_ALLOW_UNVETTED=1`; role tags no longer reorder; new envelope fields `requested`/`served_by`/`pool`/`substituted`/`cap_note`; `FA_STATUS:` stderr grammar; verification column in `--list`), `VERSION` + `.claude-plugin/plugin.json` via `rtc-ship.sh --bump-versions` (never sed).

- [ ] Step 1: full suite green via the `test_cmd` in `rtc-ship.json` (redirect output to a file and read `EXIT:$?`, never pipe to tail).
- [ ] Step 2: bump versions, commit by path.
- [ ] Step 3: run `rtc-ship.sh <worktree> <version> "<title>"`; at the release boundary ask the Task-8 gate question ONCE (authority matrix) and ship per the answer.
- [ ] Step 4: after tag — verify visibility (`get-haiggoh plan` or `hooks/check-tag-visibility.py`), refresh installed plugin, dogfood the INSTALLED copy (`--list` column, exclusions, FA_STATUS on a real dispatch).
- [ ] Step 5: commit receipts.

## Receipts (every phase ends with: command run, expected observation, exit status)

Each task's commit message names the test file, the RED run, the GREEN run, and the mutation run. "Not tested" is written as such, never as passed. On unexpected failure: stop that task, diagnose, fix, rerun, show both runs.

## Known-bad discriminants (one per guard — must go RED before GREEN counts)

- Task 1: delete the `DONE` marker → status test RED. Task 2: drop the cap flag → RED.
- Task 3: restore role reorder or let pinned cross the pool → RED. Task 4: write records into repo → git-status assertion RED.
- Task 5: treat `model loading` as failure → RED. Task 6: exclusion not applied → RED. Task 7: drop a primer line → RED.

## Side-effect classification

- Local verification generations (Task 6): touch local servers → one-shot holders, temp dirs, `la-evict.sh --tier 0` after; never ports 4141–4190 / 8000–8010.
- Dispatches for milestone QC: stateless, machine patient tier, Task-1 watcher armed, no caller caps tighter than the tier.
- Ship (Task 8): merge/tag/release/refresh are the authority-matrix gate; nothing there runs before the answer.

## Adversarial review

- Wrong checkout: executor edits canonical `free-agents` instead of the worktree → DETECT: Phase-0 step 2 branch check + `git -C` in every command.
- Green-but-inert test: assertion on emitted string only → DETECT: milestone-QC offload asks "delivery-shaped receipt?" at each task boundary.
- Pipeline hiding a non-zero exit: `pytest … | tail` → DETECT: redirect to a file, read `EXIT:$?`.
- One entry point updated while others not: three `local_fallback=True` call sites (:1149, :1216, :1439) → DETECT: grep count pinned in Task 3 test.
- Secrets in receipts: no keys/session ids in committed receipts → DETECT: `redact-secret.py --scan-only` on touched files before commit.

## Playbooks applied

- `_PLAYBOOKS/Playbook-milestone-qc-offload-test-proof.md` in the plans directory (mandatory): at each task boundary run an out-of-family dispatch (`bin/free-agent-tool.py`, `avoid_family` set, role `validator`, GLM 5.3 Flash via the Task-3 task exception for tool-using QC) whose only question is "does this test prove the requirement?"; every proposed mutation shown RED; receipts delivery-shaped.
- `_PLAYBOOKS/Playbook-portable-repos.md` in the plans directory: no machine-specific paths in shipped code; guard test against owner-specific strings; use the existing self-discovery helper pattern (`bin/free-agents-resolve.sh`).

## 🚫 Do-not list

- DON'T edit the installed plugin cache or registries → INSTEAD edit this worktree, bump via `rtc-ship.sh --bump-versions`, `claude plugin update` → DETECT: canonical-checkout status clean (via `bin/free-agents-resolve.sh`), `get-haiggoh plan` shows the new version → AT Task 8.
- DON'T switch the canonical checkout's branch → INSTEAD work in `.wt/fa-dispatch-guards` → DETECT: Phase-0 step 2 prints `main` → AT Phase 0 + Task 8.
- DON'T kill/restart anything on ports 4141–4190 or 8000–8010 → INSTEAD one-shot holders + `la-evict.sh --tier 0` → DETECT: `hooks/guard-own-endpoint.py` + Phase-0 port check → AT Tasks 5–6.
- DON'T rename/remove envelope fields → INSTEAD add `requested`/`served_by`/`pool`/`substituted`/`cap_note` only → DETECT: Task-3 test pins old field names → AT Task 3.
- DON'T write verification records into the repo → INSTEAD `$LA_USER_STATE_DIR/dispatch-verification.json` → DETECT: Task-4 git-status assertion → AT Task 4.
- DON'T `git add -A` → INSTEAD stage by path, confirm with `git diff --cached --stat` → DETECT: pre-commit status read → AT every task.

## Delegation rules for QC dispatches

Stateless dispatches via `bin/free-agent-tool.py` on the machine patient tier with the Task-1 fail-fast watcher armed; tool-using QC sessions prefer GLM 5.3 Flash (curated task exception, Task 3); adversarial cross-checks set `avoid_family`. A delegate's "done" is a claim — check the envelope's `served_by`/`pool`/`substituted` before trusting it.

## Final delivery questions (executor answers at close)

What is implemented vs only planned? Which receipts ran? Is user work preserved? Did the run stop at its authority boundary? Did every DETECT above fire-check run? Which model served each QC dispatch? Blockers stated plainly.

Closing step: `lasting-plans complete "docs/superpowers/plans/2026-12-08-dispatch-guards.md"` and set `**Status:** completed`.



