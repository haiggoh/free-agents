# free-agents 0.68.0 — headless free sessions (remote AND local) — Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:executing-plans to implement
> this plan task-by-task (NATIVE execution — standing user decision 2026-11-05; never offer
> the subagent-driven alternative). Steps use checkbox (`- [ ]`) syntax for tracking.

**Status:** in-progress

> **Lasting Plans:** when every task below is done, set the Status line to `completed` by
> running `lasting-plans complete "docs/superpowers/plans/2026-11-29-free-agents-0.68.0-headless-sessions.md"`
> as the closing step (then commit + push the resulting edit on this branch; the
> docs-branch end-of-life flow is the orchestrator's, never the executor's).

**Goal:** One advertised shim `fa-headless` runs a free Claude Code session as a full
background worker on BOTH lanes (remote free API and local MLX), with a run dir for result
hand-back, quiet-by-default persistence, and opt-in resumability.

**Architecture:** The launchers own headless behaviour keyed on an internal env contract
(`LA_HEADLESS_RUNDIR`); `--background` on a launcher detaches a re-exec of itself that runs
the existing foreground choreography (proxy + EXIT-trap teardown unchanged). `bin/fa-headless`
is a thin dispatcher over the two launchers — no second implementation of launching.

**Tech Stack:** bash 3.2-compatible shell (macOS /bin/bash; no `declare -A`), python3 for
detach (fork+setsid+execv — macOS has no `setsid` binary) and JSON parsing, pytest gate via
`tests/test_shell_suites.py` (auto-collects `tests/test_*.sh`).

**Spec:** `~/.claude/plans/2026-11-29-free-agents-0.68.0-headless-sessions-design.md`
(approved by the user 2026-11-29 — do not change any decision in it; this plan argues from it).

**Offload distribution (plan-level):** every task below is `free:session` — the executor IS a
free headless session and each task is multi-step tool work in this repo. No step qualifies for
`free:dispatch` (all need disk + multi-step tools), and none needs cloud (no architecture is
left open; this plan is the spec). Zero cloud steps by construction.

## Global Constraints

- Worktree `~/ClaudeWorkspace/.wt/fa-068-headless`, branch `feat/0.68.0-headless` ONLY.
  Never commit in or switch the branch of `~/ClaudeWorkspace/free-agents` (canonical checkout;
  launchers resolve through it).
- Stage BY PATH, never `git add -A`/`git add .`; confirm with `git diff --cached --stat`
  before every commit. Push after every finished task: `git push -u origin feat/0.68.0-headless`.
- **Commit trailer — paste BOTH lines, verbatim, at the end of EVERY commit message**
  (the second line's model name must be YOUR running model's row from
  `~/.claude/projects/-Users-bra0002h/memory/commit-attribution-by-model.md` — read that file
  before your first commit; never invent a trailer):
  ```
  Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>
  Co-Authored-By: <your running model's verbatim trailer from the table>
  ```
- NEVER: merge into main, tag, release, force-push, rebase a pushed branch, bump any version
  (`.claude-plugin/plugin.json` stays 0.67.0), edit CHANGELOG.md, run rtc-ship. The
  orchestrator ships.
- Shared runtime: never kill/restart/reconfigure anything on ports 4141–4210 and 8000–8010.
  No `pkill`/`killall`, no `remote-session.sh --stop`, no `la-evict.sh`.
- Tests needing a port: bind port 0 or use the fixture band `LA_REMOTE_PROXY_PORT_MIN=4180
  LA_REMOTE_PROXY_PORT_MAX=4189` under a `TMPDIR` sandbox (C0 precedent,
  `tests/test_c0_prompt_launch.sh:104-110`). NEVER the live band, NEVER a fixed wide range.
- Every test runs the launchers with PATH-stubbed `claude` (and stubbed `litellm` /
  `local-llm-hotswap.sh` / `curl` as needed). A real launch from a test would spawn live
  proxies and consume provider quota — treat an unstubbbed invocation as the bug it is.
- Every NEW script (`bin/fa-headless`) and every changed launcher must keep `--help` working
  (prints before any side effect) and exit non-zero naming an unknown flag/lane (exit 2).
- Shipped shell stays macOS bash 3.2 compatible: no `declare -A`, no `${var,,}`, no
  `readarray`. zsh is the login shell — suites run under `bash`.
- `portable/` is generated: never hand-edit it; regenerate with
  `python3 scripts/build-portable.py` and commit that regen SEPARATELY (COMMON.md route).
- Plans/design decisions are fixed: the design's Decisions 1–5 and builder's calls are not
  re-litigated by the executor. Where this plan pins a name, signature or value, use it exactly.

## Verified ground truth (read live 2026-11-29 in this worktree @ 0141230 = v0.67.0)

Anchors the tasks edit against. Re-verify each in Phase 0 (lines may have shifted after a
v0.67.1 merge; the ANCHOR TEXT is what matters, not the line number).

Remote lane — `bin/remote-session.sh` (3026 lines):
- `:1959` `--prompt-file` parse; `:1962` `--prompt`; `:1963` `--` → `PASSTHRU+=("$@"); break`.
- `:1978-2000` C0 validation (mutual exclusion, missing/empty/whitespace file, non-launch
  mode, alias required) — all exit 2 before any catalog/proxy work.
- `:1923` `--effort` flag (low|medium|high|xhigh|max).
- `:2400` no-TTY path: `if [[ $DRY_RUN -eq 1 || ! -t 0 ]]` refuses an interactive model pick.
- `:2571` `PORT="$(start_proxy ...)"` — the ONE spawn path; `:799` `free_port()` (0.67.0
  queue + `WAITING_FOR_PORT` records); `:85` `LA_LAUNCH_PARENT_REC` parent pid+start.
- `:2645` `LA_SESSION_ID="${_ts}-${_pid}-${_alias_hash}"`.
- `:2829-2842` `_teardown()`; `:2843` `trap _teardown EXIT INT TERM HUP` — stops only the
  proxy THIS run owns (`stop_one_proxy` `:928`), honours `LA_REMOTE_KEEP_PROXY=1`.
- `:2856-2876` `claude_cmd` built (`--model "$SPOOF_PRIMARY"`, `--strict-mcp-config`,
  `--append-system-prompt`); `:2872-2875` `claude --help` probe for `--trust-workspace`.
- `:2950-2956` `--effort` / `--autocompact` appended; `:2960-2967` PROMPT_FILE content then
  PASSTHRU appended to `claude_cmd`.
- `:3017-3026` final launch: a SUBSHELL child (never `exec`, comment at `:2824-2828`),
  telemetry-wrapped for free_api; the script's exit rc flows through `_teardown`.
- `:100` `RUNDIR="${LA_REMOTE_RUNDIR:-${TMPDIR:-/tmp}/local-agents-remote}"` (one definition;
  default also at `config/remote-agents.sh:173`).

Local lane — `bin/launch-claude-agent.sh` (1024 lines):
- `:18` arg handling is a SINGLE `case "${1:-}"` — NOT a loop; flags only work before
  positionals; `:102-106` `-?*)` unknown option → exit 2.
- `:135-136` `MODEL_ALIAS="${1:-}"; EFFORT_OVERRIDE="${2:-}"` — effort is POSITIONAL.
- `:0` occurrences of `--prompt-file`, `--prompt`, `--` passthrough, `--background` (grep
  verified; the design's "0 occurrences" confirmed).
- `:508` `LA_SKIP_RAM_PREFLIGHT=1` override; `:557` `local-llm-hotswap.sh` call — output
  contract `SUCCESS_PORT=<n>` + `DISPATCH_MODEL=<id>` (`:559-566`).
- `:581-584` `LA_CUR_SERVE=rapid|omlx` + `DISPATCH_MODEL` ⇒ spoof id resolved with NO
  `/v1/models` curl (the test path: set `LA_CUR_SERVE=rapid`).
- `:1024` final launch: `la_memguard_claude "$BACKEND" "$VLLM_PORT" "$MODEL_ALIAS" -- ...`.
- `bin/la-memguard-run.sh:42-50` `la_memguard_claude()`: `LA_MEMGUARD=0` ⇒ plain
  `claude "$@"` child (no tmux, no registry) — the test bypass.

Variants (builder's call #1 — ANSWERED):
- `bin/launch-claude-agent-omlx.sh` and `bin/launch-claude-agent-rapid-auto.sh` do NOT exec
  through `launch-claude-agent.sh` (0 references each; the rapid-auto variant execs `env …`
  itself at `:601`). The dependency runs the OTHER way: `launch-claude-agent.sh:191` execs
  the omlx variant under `LA_AUTO_MODE_RUNTIME=omlx` + auto mode.
- ⇒ Consequence (per design builder's call #1): local parity is implemented ONCE in
  `launch-claude-agent.sh`; the variants are OUT OF SCOPE for 0.68.0 (they do not route
  through it, so they would each need a second implementation — exactly what the design
  forbids). `fa-headless local` targets `launch-claude-agent.sh` only. Record this in the
  receipt.

Other verified facts:
- `bin/launch-remote-window.sh:66-69` hard-requires a TTY (handovers stay interactive;
  unchanged). It already passes everything after `--` through.
- `bin/watch-until:447` `--file-regex PATH REGEX` exists (design's suggested parent wait).
- `claude --help` (live, 2026-11-29): `--no-session-persistence` exists ("only works with
  --print"), `--output-format` ("only works with --print"), `-p/--print`, `--resume <id>`.
- Routing block: `skills/offload/SKILL.md:39-63` between `<!-- fa:routing:begin -->` and
  `<!-- fa:routing:end -->` (must stay < 1,500 bytes; hooks read it via `bin/offload_routing.py`;
  pinned-phrase tests: `tests/test_offload_nudge_single_source_0540.py`,
  `tests/test_cloud_agent_intercept.py:239`). The raw `-- -p --output-format json` form is
  named at `skills/offload/SKILL.md:51` ONLY (no other shipped doc names it).
- `portable/skills/offload/SKILL.md` carries a copy of the block ⇒ a block edit requires a
  `build-portable.py` regen.
- `bin/fa-headless` does not exist. `README.md` has 0 "headless" mentions.
- New `tests/test_*.sh` suites are auto-collected by `tests/test_shell_suites.py:24` — no
  gate wiring needed; keep them fast (< 60 s) so they never need the `load_sensitive` mark.

## Phase 0 — forced preflight (read-only; before ANY mutation)

Write, in your working notes, exactly three sentences connecting this phase to the final
outcome: what you will build, in which checkout, ending in what delivered state. Then:

1. **Checkout identity.** `git rev-parse --show-toplevel && git branch --show-current &&
   git rev-parse HEAD` — must be the worktree above, branch `feat/0.68.0-headless`. If not:
   STOP, BLOCKED receipt, nothing else.
2. **Conflict merge gate (design requirement).** `git fetch origin` then
   `git ls-remote --tags origin 'v0.67.1'`. If a v0.67.1 tag EXISTS on origin: `git merge
   origin/main` (a pushed branch is merged, NEVER rebased; conflict markers are resolved by
   hand, never by taking one side wholesale), then re-run
   `pytest -n 4 -q tests/test_port_queue_wait.py` and `bin/watch-until --self-test` — the
   parallel branch `fix/0.67.1-patch` touches exactly `bin/remote-session.sh` `free_port()`
   (t=0 status line) and `bin/watch-until` (MULTILINE), so those two suites are the merge
   hazard. Record the merge sha in the receipt. If no tag: proceed on 0141230.
3. **Anchor re-verification.** For each "Verified ground truth" anchor above: `grep -n
   '<anchor text>' bin/<file>` and confirm it still matches (line numbers may have moved in
   step 2). Any anchor that no longer matches ⇒ re-derive the line number from the anchor,
   note the new one in the receipt, and if the CONSTRUCT itself changed (not just moved)
   treat that task as BLOCKED.
4. **Baseline green.** Run, the gate's way (SIGINT ignored in the parent, output to a file):
   `python3 -c "import signal,subprocess,sys; signal.signal(signal.SIGINT, signal.SIG_IGN); sys.exit(subprocess.call(['bash','tests/test_c0_prompt_launch.sh']))" > /tmp/p0-c0.log 2>&1; echo "EXIT:$?" >> /tmp/p0-c0.log`
   — read `EXIT:0`. Then `pytest -n 4 -q tests/test_port_queue_wait.py tests/test_shell_suites.py -k 'c0_prompt' > /tmp/p0-gate.log 2>&1; echo "EXIT:$?" >> /tmp/p0-gate.log`
   — the c0 suite must pass under the gate runner too. A red baseline is diagnosed before
   anything is written (clean detached checkout of origin/main proves pre-existing vs new).
5. **Tool facts.** `claude --help | grep -c -- --no-session-persistence` → ≥ 1;
   `bin/watch-until --help` exits 0; `test ! -e bin/fa-headless`; `git status --porcelain`
   empty (else: back up or commit stranger work FIRST — never build on unexplained dirt).
6. Any unverifiable prerequisite ⇒ pause THAT dependent item with `BLOCKED: <item> — <reason>`
   and continue with the next (COMMON.md rule).

## Authority matrix

| Operation | Status |
|---|---|
| Edit `bin/`, `skills/`, `README.md`, new `tests/` on `feat/0.68.0-headless` | **Allowed** |
| Commit (stage by path) + push this branch, per task | **Allowed** |
| `git merge origin/main` in Phase 0 IF v0.67.1 tag exists | **Allowed** (merge only) |
| `python3 scripts/build-portable.py` + `--check`, own commit | **Allowed** (Task 6) |
| Merge to main / tag / release / version bump / CHANGELOG.md / rtc-ship | **Prohibited** |
| Force-push, rebase the pushed branch, rewrite published history | **Prohibited** |
| Kill/restart/reconfigure processes on ports 4141–4210 / 8000–8010; `pkill`; `remote-session.sh --stop`; `la-evict.sh` | **Prohibited** |
| A REAL (unstubbed) launch of `remote-session.sh` / `launch-claude-agent.sh` / `fa-headless` — spawns a live proxy, consumes provider quota | **Prohibited** in this work (tests stub; no dogfooding launch is authorised here) |
| Edit waypoints / memory / CLAUDE.md / `~/.claude/plans/` (except the named receipt file) | **Prohibited** |
| Hand-edit `portable/` | **Prohibited** (generated; regen via the script) |
| Clearing the executor's own `lasting-plans complete` status edit + push | **Allowed** (closing step) |

Silence in this table is not permission. Clearance for one boundary never implies the next.

## Side-effect classification (every step that could reach outside the repo)

- **Spends / network:** any test invoking a launcher with a real `claude` or real `litellm`
  on PATH. Mitigation in EVERY new suite: PATH-stub dir first, `LA_API_KEYS_DIR` sandbox,
  `TMPDIR` sandbox, fixture port band 4180–4189, stub `litellm`/hotswap. Detector: every
  suite asserts the stub argv log is non-empty — a real `claude` writes no argv log, so the
  suite fails instead of silently spending.
- **Kills processes:** `pgrep`-and-kill cleanup of the suite's OWN stubs only (C0's
  `_c0_cleanup` pattern, `tests/test_c0_prompt_launch.sh:57-63`) — patterns anchored to the
  suite's `$T` temp dir, never a bare process name.
- **Writes outside the repo:** none, once `TMPDIR`/`LA_API_KEYS_DIR`/`FA_QUOTA_LEDGER_DIR`
  sandboxes are set (conftest.py scrubs `LA_*` for pytest; shell suites set their own).
- **Detached processes (the feature itself):** the `--background` tests create real detached
  children — each suite's EXIT trap waits for or kills its own detached child by recorded PID.
- **Terminal state:** none (no TTY in the harness; headless is the tested mode).

## Review Focus (spec-implied inputs no task's happy path covers; each pinned to its task)

1. **Two runs in the same second** (`headless/<YYYYmmdd-HHMMSS>-<rand>`): the `<rand>` suffix
   must make collisions impossible — Task 1 asserts two rapid creates give two distinct dirs.
2. **claude prints no JSON / dies before stdout** (result.json empty or absent): the
   `session_id` extraction must fail open (no file, no crash) — Task 2.
3. **Interrupted foreground run** (SIGINT/SIGTERM to the launcher mid-claude): status must
   land on `failed`, proxy torn down — Task 1's trap extension, tested with `timeout`.
4. **`fa-headless local` for an alias whose model needs an interactive catalog pick** (no
   TTY): remote-session.sh `:2400` refusal must surface as status=`failed` + the message in
   `log`, never a hang — Task 5.
5. **`--background` child outliving its parent** is the feature, but a child that outlives
   the TEST harness hangs the gate: every background test bounds its wait (`watch-until
   --deadline` or a `timeout`) and cleans up — Task 3.

---

### Task 1: remote lane — headless foreground run-dir protocol

**free:session**

**Files:**
- Modify: `bin/remote-session.sh` (env branch after the C0 validation block ~`:2000`; the
  final launch expression `:3017-3026`; `_teardown` `:2829-2842`; usage `:211-230`)
- Create: `tests/test_headless_remote.sh` (C0-style suite; auto-collected by the gate)

**Interfaces (the ONE env contract — every later task consumes exactly this):**
- `LA_HEADLESS_RUNDIR=<abs dir>` set ⇒ the launcher runs HEADLESS: it appends
  `-p --output-format json` to `claude_cmd` itself, plus `--no-session-persistence` unless
  `LA_HEADLESS_RESUMABLE=1`; runs claude with stdin `< /dev/null`, stdout `>
  "$RUNDIR/result.json"`, stderr `>> "$RUNDIR/log"`; writes the files below; prints
  `run: <dir>` as the FIRST stdout line (unless `LA_HEADLESS_CHILD=1`, set by Task 3's
  detached child — the parent already printed it).
- `LA_HEADLESS_RESUMABLE=1` ⇒ persistence opt-in (Task 2's behaviour keys on it).
- Run dir contents (all written atomically tmp+`mv` within the dir): `status` — exactly
  `running`, then `done` | `failed` + newline; `result.json` — claude stdout verbatim;
  `meta.json` — flat JSON object, written by the launcher after the port is known with keys
  `lane` (`remote`), `alias`, `port`, `launcher_pid`, `launcher_start`, `started` (ISO-8601
  UTC), `prompt_source` (`<file path>` or `inline`), and `exit_code` merged on completion;
  `log` — the run's stderr. `session_id` is Task 2's.
- Run dir path: `$LA_REMOTE_RUNDIR/headless/<YYYYmmdd-HHMMSS>-<rand>/` where
  `LA_REMOTE_RUNDIR` resolves exactly as `remote-session.sh:100` does (the creator of the
  dir uses `mktemp -d "$RUNDIR/headless/<ts>-XXXXXXXX"` — uniqueness by construction,
  Review Focus 1). The creator writes initial `status` = `running`.
- Exit propagation: the headless foreground run's command exit code == claude's exit code
  (the existing `_teardown` rc path, unchanged).

- [ ] **Step 1: Write the failing suite skeleton with the done/failed cases**

Create `tests/test_headless_remote.sh` following `tests/test_c0_prompt_launch.sh`
conventions exactly: `set -u`; `check` helper with pass/fail counters; `T="$(mktemp -d …)"`
sandbox; EXIT trap `rm -rf "$T"` plus pgrep-kill of `$T`-anchored stubs; stub `claude` on
PATH (records `"$*"` to `$HD_ARGV_LOG`, answers `--version` with `2.1.304 (Claude Code)`,
prints the JSON result below, exits `${HD_STUB_EXIT:-0}`, sleeps `${HD_STUB_SLEEP:-0}`s);
stub `litellm` (the C0 http.server stub, named `litellm` so `_is_our_proxy` teardown
identifies it); `LA_API_KEYS_DIR="$T/keys"` with a fixture `nvidia` key;
`TMPDIR="$T"`; `LA_REMOTE_PROXY_PORT_MIN=4180 LA_REMOTE_PROXY_PORT_MAX=4189`;
`ALIAS="nvidia-glm53"`; suite timeout wrapper `timeout 120` per launch. Stub JSON stdout:
`{"type":"result","subtype":"success","session_id":"hd-stub-1234","result":"HEADLESS-OK"}`.

Cases (each is one `check` group, in this order):
```bash
# (a) foreground done — driven through the env contract directly:
export LA_HEADLESS_RUNDIR="$T/hd-done"   # pre-create with mkdir -p; status file NOT pre-written
out="$(PATH="$T/stubs:$PATH" LA_LITELLM_CMD="$T/stubs/litellm" LA_API_KEYS_DIR="$T/keys" \
    TMPDIR="$T" LA_REMOTE_PROXY_PORT_MIN=4180 LA_REMOTE_PROXY_PORT_MAX=4189 \
    HD_ARGV_LOG="$T/argv.log" timeout 120 bash "$RS" "$ALIAS" --prompt-file "$T/p.md" 2>"$T/stderr.log")"; rc=$?
```
assert (in `check` form): `rc -eq 0`; the FIRST line of `$out` is exactly
`run: $T/hd-done`; `$(cat "$LA_HEADLESS_RUNDIR/status")` = `done`; `result.json` byte-equals
the stub's JSON; `meta.json` parses with python3 and carries `lane=remote`, `alias`,
a numeric `port` in 4180–4189, `exit_code=0`, non-empty `launcher_pid`; the argv log contains
`--output-format`, `json`, `-p`, and `--no-session-persistence`, and does NOT contain
`--prompt-file`; the prompt CONTENT marker reaches argv (C0 pattern); the stub litellm is
gone after the run (teardown asserted, C0 pattern).

# (b) foreground failed — `HD_STUB_EXIT=3`
same invocation; assert `rc -eq 3`; `status` = `failed`; `meta.json` `exit_code=3`.

# (c) distinct dirs in the same second (Review Focus 1)
create two run dirs via `mktemp -d "$RUNDIR/headless/<ts>-XXXXXXXX"` twice back-to-back and
assert they differ (pins the uniqueness mechanism the launcher relies on).

# (h) launcher dies BEFORE claude starts (Review Focus 4's mechanism): LA_API_KEYS_DIR
# points at an EMPTY keys dir — the launcher refuses at the missing-key check.
# Assert: rc non-zero; `status` = `failed` (NOT stuck at `running` — this is the
# early-trap case); the refusal message is in `log`.

- [ ] **Step 2: Run the suite, capture the red line**

Run: `bash tests/test_headless_remote.sh` — Expected: FAIL on the first `run: ` first-line
check (today the launcher ignores `LA_HEADLESS_RUNDIR`, launches interactively against the
stub, and prints no run dir). Copy the failing `FAIL:` line into the receipt.

- [ ] **Step 3: Implement the headless branch in `bin/remote-session.sh`**

After the C0 validation block (~`:2000`, before the MODE dispatch), add the env branch:
`LA_HEADLESS_RUNDIR` set ⇒ require the dir to exist (missing ⇒ `exit 2` naming it — explicit
overrides fail loudly), print `run: <dir>` as the first stdout line unless
`LA_HEADLESS_CHILD=1`, and set `HD_ACTIVE=1`. At the final launch (`:3017-3026`), when
`HD_ACTIVE=1`: append `-p --output-format json` (then `--no-session-persistence` unless
`LA_HEADLESS_RESUMABLE=1`) to `claude_cmd` BEFORE the prompt/PASSTHRU append
(`:2960-2967` order preserved: flags, prompt content, passthrough), redirect the existing
launch subshell `>"$RUN/result.json" 2>>"$RUN/log" < /dev/null`, capture its rc, merge
`exit_code` into `meta.json`, write `status` = `done` (rc 0) or `failed`, then fall through
to exit (the `_teardown` rc path already propagates it). Write `meta.json` after
`PORT="$(start_proxy …)"` (`:2571`) when `HD_ACTIVE=1`. **Early-exit coverage:** the main
`trap _teardown …` is only set at `:2843`, AFTER validation (`:2390` unknown alias, `:2482`
missing key) — so at the env branch itself (`HD_ACTIVE=1`) install a preliminary
`trap` (shared helper `_hd_mark_failed`: writes `failed` iff `status` still reads
`running`; INT/TERM/HUP included). The later `trap _teardown EXIT INT TERM HUP` supersedes
it, and `_teardown` calls the same helper for the post-proxy window (Review Focus 3 —
covers a launcher killed before claude finishes, and one BEFORE it starts). Add `--help`
lines for the two env vars (internal contract, one line each).

- [ ] **Step 4: Run the suite green + the C0 regression**

Run: `bash tests/test_headless_remote.sh` — Expected: PASS, all checks.
Run: `bash tests/test_c0_prompt_launch.sh` — Expected: PASS (the non-headless path is
untouched: no env var set ⇒ no behaviour change). Both outputs go in the receipt.

- [ ] **Step 5: Mutation check (known-bad discriminant)**

Temporarily delete the `--no-session-persistence` append (sed the one line out). Re-run the
suite: the done-case argv assertion MUST go RED (this is the design's named mutation).
Restore, re-run green. Then a second mutation: make `_teardown` skip the failed-write
(`HD_ACTIVE` branch commented) — the interrupt case below goes RED.

- [ ] **Step 6: Interrupt case (Review Focus 3)**

Add to the suite: launch foreground headless with `HD_STUB_SLEEP=30` under `timeout 5` —
assert `status` = `failed` afterwards and no stub litellm survives. Run green (this is the
test the trap mutation above must turn red).

- [ ] **Step 7: Receipt + commit**

Receipt records: red line from Step 2, green counts, both mutation reds, C0 green.
Commit (stage by path):
```bash
git add bin/remote-session.sh tests/test_headless_remote.sh
git commit -m "feat(0.68.0): headless run-dir protocol on the remote lane (LA_HEADLESS_RUNDIR env contract)" 
git push -u origin feat/0.68.0-headless
```
(append the two-line trailer block from Global Constraints to the message).

**Receipt (executor):** commands from Steps 2/4/5/6 with their actual outputs; the merge
sha from Phase 0 if a merge happened; state invariant: `git status --porcelain` empty, C0
suite still green.

### Task 2: persistence — `--resumable` opt-in, quiet by default

**free:session**

**Files:**
- Modify: `bin/remote-session.sh` (the headless branch from Task 1)
- Modify: `tests/test_headless_remote.sh` (new case group)

**Interfaces:**
- Consumes: Task 1's env contract. Adds: `LA_HEADLESS_RESUMABLE=1` behaviour — the launcher
  OMITS `--no-session-persistence` from `claude_cmd`; after claude exits 0, extracts
  `session_id` from `result.json` (python3 `json.load(...).get("session_id","")`) and writes
  it (atomic tmp+mv, newline-terminated) to `$RUNDIR/session_id` — a missing/unparseable/
  session_id-less result.json writes NO session_id file and never crashes (Review Focus 2,
  fail-open); as the LAST stdout line prints the exact reopen command:
  `launch-remote-window.sh <alias> -- --resume <session_id>`.
- Produces: the `session_id` file + resume-line contract consumed by Task 5 (the shim's
  `--resumable` passes `LA_HEADLESS_RESUMABLE=1` through).

- [ ] **Step 1: Write the failing cases** (append to `tests/test_headless_remote.sh`)

```bash
# (d) default is QUIET: no resume line, flag present (already asserted in Task 1 (a));
#     here assert the ABSENCE of the session_id file on the default path:
[ ! -e "$LA_HEADLESS_RUNDIR/session_id" ]   # check 0/1
# (e) resumable run: LA_HEADLESS_RESUMABLE=1 exported on the same invocation
```
Assert: argv does NOT contain `--no-session-persistence`; `session_id` file exists and
contains `hd-stub-1234`; the LAST line of `$out` is exactly
`launch-remote-window.sh $ALIAS -- --resume hd-stub-1234`; `status` = `done`.

- [ ] **Step 2: Run red** — `bash tests/test_headless_remote.sh` — Expected: FAIL on the
  (e) group (the launcher does not yet read `LA_HEADLESS_RESUMABLE`). Capture the FAIL line.

- [ ] **Step 3: Implement** in the Task-1 branch: honour `LA_HEADLESS_RESUMABLE=1` (skip the
  default flag), extract + write `session_id` (python3, fail-open), print the resume line
  as the last stdout line. Nothing else changes.

- [ ] **Step 4: Run green** — full suite + C0 regression, both PASS.

- [ ] **Step 5: Mutation check** — the design's named mutation: delete the
  `--no-session-persistence` default append again and confirm the TASK 1 (a) assertion (argv
  contains the flag on the default path) goes RED; restore. Second mutation: make the
  resume line print on the DEFAULT (non-resumable) path too — the (d) no-resume-line check
  must go RED; restore. (A flag that flips the wrong side is the failure this guards.)

- [ ] **Step 6: No-JSON fail-open case (Review Focus 2)** — add a case with
  `HD_STUB_EXIT=0` but stub stdout `not json at all`: assert `status`=`done`, NO
  `session_id` file, suite still green (no python traceback on the launcher's stderr).

- [ ] **Step 7: Receipt + commit** (stage by path: `bin/remote-session.sh`
  `tests/test_headless_remote.sh`; message `feat(0.68.0): --resumable opt-in — session_id
  hand-back + reopen line`; two-line trailer; push).

### Task 3: `--background` on `remote-session.sh` — headless + detached

**free:session**

**Files:**
- Modify: `bin/remote-session.sh` (arg parse ~`:1923-1971`; a new `_headless_detach`
  helper near `_teardown`; usage)
- Modify: `tests/test_headless_remote.sh` (background case group)

**Interfaces:**
- Consumes: Task 1 env contract. Adds the user flag `--background` on the launcher:
  1. Creates the run dir itself (`mktemp -d` under the resolved RUNDIR, same shape as Task 1)
     and writes initial `status`=`running`.
  2. Exports `LA_HEADLESS_RUNDIR=<dir>` and `LA_HEADLESS_CHILD=1` (the child must not
     re-print `run:` nor re-create the dir), re-execs a detached copy of ITSELF with the
     SAME arguments minus `--background`, via python3 fork+setsid+execv (macOS has no
     `setsid` binary; `nohup … &` alone dies with a killed process group — the design's
     parent-independence requirement). The python parent exits at once WITHOUT waiting (the
     forked child orphans to init); the child's stdin is `/dev/null`.
  3. Prints `run: <dir>` as its first stdout line and exits 0.
- The detached child runs the Task-1 foreground choreography unchanged — it owns the proxy
  and its teardown via the existing `trap _teardown EXIT INT TERM HUP` (`:2843`).

- [ ] **Step 1: Write the failing cases** (append to `tests/test_headless_remote.sh`)

```bash
# (f) background returns fast: HD_STUB_SLEEP=30
start=$(date +%s)
out="$(PATH=… stubs … timeout 20 bash "$RS" "$ALIAS" --prompt-file "$T/p.md" --background)"
elapsed=$(( $(date +%s) - start ))
```
Assert: `elapsed -lt 5`; first line `run: <dir>`; `status` file exists and reads `running`
immediately after; then wait for completion bounded (`for i in $(seq 1 60); do grep -qE
'^(done|failed)$' "$dir/status" && break; sleep 1; done` — bounded, never infinite) and
assert `done`; `result.json` == stub JSON; `meta.json` `exit_code=0`.

# (g) parent-independence: same launch, then `kill -9` the launcher's shell IMMEDIATELY
# after it returns (record its pid from `$$` echoed via a wrapper) — the run must still
# reach `done` within the bounded wait above. The suite records the child's pid
# (`pgrep -f "$T"` scoped) and kills IT in the EXIT trap after asserting.

- [ ] **Step 2: Run red** — Expected: FAIL on `elapsed -lt 5` (today `--background` is an
  unknown option → exit 2, no run dir at all). Capture the FAIL line.

- [ ] **Step 3: Implement** `--background` in the arg case (`--background) BACKGROUND=1;
  shift ;;`), then after the C0 validation block: when `BACKGROUND=1` and
  `LA_HEADLESS_RUNDIR` is NOT already set (never re-detach a child), create the dir + initial
  status, export the env, build `_child_args` (all `$@` minus `--background`), run the
  python3 fork+setsid+execv detach on `"$0"` + `_child_args`, print `run: <dir>`, `exit 0`.
  Guard: the child inherits `LA_HEADLESS_CHILD=1` so Task 1's branch stays silent.

- [ ] **Step 4: Run green** — full suite + C0. The (f)/(g) groups PASS; the bounded waits
  keep the suite < 60 s.

- [ ] **Step 5: Mutation check** — replace the python3 fork+setsid detach with a plain
  `bash "$0" … &` (the tempting shortcut): the (g) parent-kill case MUST go RED (the child
  dies with the group). Restore, green. This mutation is the discriminant that the detach
  mechanism — not just the flag — exists.

- [ ] **Step 6: Receipt + commit** (stage by path; message
  `feat(0.68.0): --background on remote-session.sh — detached headless run, parent-independent`;
  trailer; push).

**Receipt (executor, Tasks 2–3):** red lines, green counts, mutation reds, the elapsed
seconds observed in (f), and confirmation the suite left no stray stubs
(`pgrep -f "$T/stubs"` empty at suite exit).

### Task 4: local launcher parity — `launch-claude-agent.sh`

**free:session**

**Files:**
- Modify: `bin/launch-claude-agent.sh` (arg parse `:18-107` — the single `case` becomes a
  `while [ $# -gt 0 ]` loop that keeps every existing flag's behaviour and exit codes;
  headless branch around the final launch `:1024`; usage `:20-62`)
- Create: `tests/test_headless_local.sh`

**Interfaces:**
- Consumes: Task 1's env contract verbatim (`LA_HEADLESS_RUNDIR`, `LA_HEADLESS_RESUMABLE`,
  `LA_HEADLESS_CHILD`), plus the same `--background` flag semantics as Task 3 (same detach
  helper shape; the local child also owns no proxy — hotswap servers are shared and REUSED,
  so the local headless path adds NO server teardown; that is existing local behaviour).
- New local flags: `--prompt-file PATH`, `--prompt TEXT`, `--background`, `--` (everything
  after passes to claude). C0 validation mirrored exactly (missing/empty/whitespace file,
  mutual exclusion, empty `--prompt` → exit 2 naming the reason, BEFORE the hotswap call).
- `--effort` stays POSITIONAL (`<alias> [effort-override]`, `:135-136`) — the shim maps its
  `--effort E` to the positional; the launcher gains no `--effort` flag.
- Headless launch: append to `CLAUDE_EXTRA_ARGS` before `:1024`: `-p --output-format json`
  then `--no-session-persistence` unless `LA_HEADLESS_RESUMABLE=1`, then the prompt content
  (file CONTENT, never the path — C0 rule), then passthrough args. The final
  `la_memguard_claude …` call runs with stdout `> "$RUNDIR/result.json"`, stderr
  `>> "$RUNDIR/log"`, stdin `< /dev/null` when `HD_ACTIVE`. (`LA_MEMGUARD=0` keeps it a
  plain child; a no-TTY run already forces `mode=direct` at `la-memguard-run.sh:57-60`.)
- meta.json: `lane=local`, `alias`, `port=$VLLM_PORT` (the hotswap port), same remaining
  keys as Task 1. `status`/`log`/`session_id`/resume-line contract identical; the LOCAL
  resume line is `new-local-window.sh <alias> -- --resume <session_id>` (the `--` support
  added here is what makes that command reach claude).
- A headless-only `trap` (set ONLY when `HD_ACTIVE=1`) writes `failed` if status still
  reads `running` when the launcher dies (local has no EXIT trap today; add exactly one,
  headless-scoped).

- [ ] **Step 1: Write the failing suite** — `tests/test_headless_local.sh`, sandbox per
  `tests/test_launcher_smoke.py`'s fixture copy (it already dry-runs this launcher green —
  reuse its file list and stub patterns) plus: stub `local-llm-hotswap.sh` printing
  `SUCCESS_PORT=45999` and `DISPATCH_MODEL=claude-opus-5` (so `:581` resolves the spoof
  with NO server and NO curl — set `LA_CUR_SERVE=rapid`), `LA_SKIP_RAM_PREFLIGHT=1`,
  `LA_MEMGUARD=0`, stub `claude` (same contract as Task 1's). Cases:
  (a) `--prompt-file` content reaches claude argv (marker in `$HD_ARGV_LOG`; the PATH does
  not); (b) `-- …` passthrough args reach argv verbatim; (c) the whole suite runs with
  stdin `< /dev/null` and no TTY — nothing may block or refuse for TTY reasons;
  (d) foreground headless via `LA_HEADLESS_RUNDIR`: first line `run: <dir>`, `status=done`,
  `result.json` == stub JSON, `meta.json` `lane=local` + `port=45999`; `HD_STUB_EXIT=3` ⇒
  `status=failed`, `exit_code=3`; (e) `--background` with `HD_STUB_SLEEP=30`: returns < 5 s,
  `status=running` immediately, `done` within a bounded wait; (f) resumable: argv lacks the
  default flag, `session_id` file written, last line is the `new-local-window.sh` reopen
  command; (g) C0 refusals mirrored: empty/missing prompt file → exit 2 before any hotswap
  call (assert the hotswap stub never ran).

- [ ] **Step 2: Run red** — `bash tests/test_headless_local.sh` — Expected: FAIL at (a)
  (unknown-option exit 2 today). Capture the FAIL line.

- [ ] **Step 3: Implement** — the arg loop (behaviour-preserving: same flags, same exit 2
  on unknowns, same `--help`), the C0 validation mirror, the headless branch (env contract),
  the redirect on the final launch, the headless-scoped trap, `--background` with the same
  python3 detach, `--help` updated for all new flags.

- [ ] **Step 4: Run green** — the new suite, PLUS the existing local-launcher suites:
  `bash tests/test_temperature_validation.sh`, `bash tests/test_free_session_subagents.sh`,
  `bash tests/test_hotswap_ram_preflight.sh`, and
  `pytest -n 4 -q tests/test_launcher_smoke.py tests/test_launch_local_auto_mode_cli.py`.
  All PASS (the arg-parse restructure must not change any existing behaviour).

- [ ] **Step 5: Mutation check** — delete the prompt-content append from the local headless
  branch: (a) goes RED. Delete `--no-session-persistence`: (d)'s argv assertion goes RED.
  Restore both, green.

- [ ] **Step 6: Receipt + commit** (stage by path: `bin/launch-claude-agent.sh`
  `tests/test_headless_local.sh`; message `feat(0.68.0): headless + prompt/passthrough
  parity on the local launcher`; trailer; push).

### Task 5: `bin/fa-headless` — the one advertised shim

**free:session**

**Files:**
- Create: `bin/fa-headless` (bash, 3.2-compatible, symlink-resolving header like
  `launch-claude-agent.sh:109-112`)
- Create: `tests/test_fa_headless.sh`

**Interfaces (CLI — the design's decision 1, verbatim):**
```
fa-headless [--help] [--list] <remote|local> <alias> (--prompt-file F | --prompt T)
            [--effort low|medium|high|xhigh|max] [--background] [--resumable]
            [-- <extra claude args>]
```
- `--help` exits 0, prints usage AND the sentence `Offload only — never for handovers`
  (handovers stay interactive: `launch-remote-window.sh` / `new-local-window.sh`).
- `--list` exits 0: one line per run dir under
  `${LA_REMOTE_RUNDIR:-${TMPDIR:-/tmp}/local-agents-remote}/headless/`, name-sorted (=
  time-sorted), format `<dir> <status> <lane>/<alias>` (missing/corrupt status or meta ⇒
  `-` placeholders, never an error); zero run dirs ⇒ prints nothing, exit 0.
- Dispatch: `remote` → exec `bin/remote-session.sh <alias> --effort <E>?
  (--prompt-file F | --prompt T) [--background]? [-- <extra>]` with `LA_HEADLESS_RUNDIR`
  (shim-created, per Task 1's path shape) + `LA_HEADLESS_RESUMABLE?` exported.
  `local` → exec `bin/launch-claude-agent.sh <alias> <E-as-positional>?
  (--prompt-file F | --prompt T) [--background]? [-- <extra>]` with the same env.
- The shim creates the run dir + initial `status`=`running`; the launcher (env set, no
  `LA_HEADLESS_CHILD`) prints `run: <dir>` as the first line — ONE printer per path.
- Validation BEFORE any exec: unknown lane → `exit 2` naming it; unknown flag → `exit 2`
  naming it; neither `--prompt-file` nor `--prompt` → `exit 2`; missing alias → `exit 2`;
  `--prompt-file` + `--prompt` together → `exit 2` (mirror of the launchers' C0 rules).
- Foreground (no `--background`): the shim stays in the foreground until the session ends;
  its exit code is the launcher's (= claude's).

- [ ] **Step 1: Write the failing suite** — `tests/test_fa_headless.sh`: PATH-stubbed
  `claude` + `litellm` + hotswap (copy the Task-1/Task-4 fixture patterns; the shim is
  invoked as `bash bin/fa-headless` with the REAL sibling launchers reached through the
  suite's sandbox PATH stubs for claude/litellm/hotswap only). Cases:
  (a) `--help` exits 0 and contains `never for handovers`; (b) unknown lane `fa-headless
  cloud x --prompt hi` → exit 2, names `cloud`; (c) unknown flag `--frobnicate` → exit 2,
  names it; (d) missing prompt option → exit 2; (e) remote foreground done through the SHIM:
  first line `run: <dir>`, `status=done`, `meta.json` `lane=remote` (full delivery path);
  (f) local foreground done through the SHIM (`meta.json` `lane=local`); (g) `--background`
  through the shim returns < 5 s and later `done`; (h) `--resumable` through the shim ⇒
  `session_id` file + reopen last line; (i) `--list` prints the run dirs from (e)/(f) with
  their statuses, newest last; (j) remote shim launch with an EMPTY `LA_API_KEYS_DIR`:
  exit non-zero, `status`=`failed`, refusal message in `log` (the Review Focus 4
  early-failure path, exercised through the full shim surface).

- [ ] **Step 2: Run red** — Expected: FAIL at (a) (`bin/fa-headless` does not exist).
  Capture the FAIL line.

- [ ] **Step 3: Implement** `bin/fa-headless` per the interface block. RUNDIR resolution
  duplicates ONE expression — comment it as derived from `config/remote-agents.sh:173` and
  `remote-session.sh:100` (the accepted two-line duplication; the launchers remain the
  authority on the default).

- [ ] **Step 4: Run green** — the new suite + Tasks 1–4's suites (the env contract must not
  have drifted).

- [ ] **Step 5: Mutation check** — make the unknown-lane branch `exit 0`: (b) goes RED.
  Make the shim skip `LA_HEADLESS_RUNDIR` export: (e) goes RED (no run dir printed).
  Restore, green.

- [ ] **Step 6: Receipt + commit** (stage by path: `bin/fa-headless`
  `tests/test_fa_headless.sh`; message `feat(0.68.0): fa-headless — the one advertised
  headless entry point for both lanes`; trailer; push).

### Task 6: documentation — skills, routing block, README, and the scan test

**free:session**

**Files:**
- Modify: `skills/offload/SKILL.md` (the routing block `:39-63` ONLY — keep < 1,500 bytes;
  BEFORE editing run `grep -rn assertIn tests/ | grep -i -e routing -e nudge` for the full
  pinned-phrase list per the block's own instruction)
- Modify: `skills/free-session-handover/SKILL.md` (one added line: fa-headless is offload
  only, never for handovers — the skill's description already says handovers are never
  headless; the body states it for the shim)
- Modify: `README.md` (a short "Headless free sessions" subsection: `fa-headless`, both
  lanes, run dir + `status`/`result.json`, `--resumable`, `--list`, never-for-handovers,
  and the parent-wait recipe from the design: `bin/watch-until --file-regex <rundir>/status
  '(?m)^(done|failed)$' --deadline …` with `run_in_background`)
- Create: `tests/test_headless_docs_scan.sh`
- Regenerate (script, not hand-edit): `portable/`

**Interfaces:**
- The routing block's `free:session` bullet names `fa-headless` as THE headless entry point
  (both lanes) while KEEPING the raw low-level form
  `remote-session.sh <alias> --prompt-file <brief.md> -- -p --output-format json < /dev/null`
  documented as the escape hatch (design: the raw form stays the low-level route).
- Historical incident records are NOT rewritten: `skills/free-session-handover/references/*.md`
  stay untouched (dated records).

- [ ] **Step 1: Write the failing scan suite** — `tests/test_headless_docs_scan.sh` asserts,
  by grepping the SHIPPED files: (1) between the `fa:routing:begin`/`fa:routing:end` markers
  in `skills/offload/SKILL.md`, the substring `fa-headless` appears; (2) the same file still
  contains `-- -p --output-format json` (raw form kept); (3) the routing block is ≤ 1,500
  bytes (extract between markers, `wc -c`); (4) `skills/free-session-handover/SKILL.md`
  contains `never for handovers`; (5) `bash bin/fa-headless --help` contains
  `never for handovers`; (6) `README.md` contains `fa-headless`.

- [ ] **Step 2: Run red** — Expected: FAIL on (1), (4), (6) (text not yet written).

- [ ] **Step 3: Write the text.** Routing block: rewrite the `free:session` bullet to lead
  with `fa-headless <remote|local> <alias> --prompt-file <brief.md> [--background]` and keep
  the raw form as an indented "low-level route (no run dir, no status)" line. Byte-check:
  `sed -n '/fa:routing:begin/,/fa:routing:end/p' skills/offload/SKILL.md | wc -c` ≤ 1500.
  Update the handover skill + README per Interfaces. Run the pinned-phrase tests:
  `pytest -q tests/test_offload_nudge_single_source_0540.py tests/test_cloud_agent_intercept.py`
  — PASS (a wrapped pinned phrase is the recorded failure mode, 2026-11-27).

- [ ] **Step 4: Run green** — the scan suite PASS; pinned-phrase tests PASS.

- [ ] **Step 5: Mutation check** — remove `fa-headless` from the routing block: (1) goes
  RED. Shrink-test mutation: insert 1,600 bytes of comment inside the markers: (3) goes RED.
  Restore both, green.

- [ ] **Step 6: Regenerate portable + commit** — `python3 scripts/build-portable.py` then
  `python3 scripts/build-portable.py --check` (exit 0). Commit SEPARATELY: first the
  host-side text + scan test (`git add skills/offload/SKILL.md
  skills/free-session-handover/SKILL.md README.md tests/test_headless_docs_scan.sh`, message
  `docs(0.68.0): advertise fa-headless — skills, routing block, README + scan test`), then
  the regen (`git add portable/`, message `build: regen portable/ for the fa-headless docs
  change`). Trailer + push on both.

### Task 7: final gate, full-suite proof, closing

**free:session**

- [ ] **Step 1: All new suites the gate's way** (SIGINT ignored in the parent, output to a
  file, read the `EXIT:` line):
  ```bash
  python3 -c "import signal,subprocess,sys; signal.signal(signal.SIGINT, signal.SIG_IGN); sys.exit(subprocess.call(['pytest','-n','4','-q','tests/test_shell_suites.py','-k','headless or fa_headless or c0_prompt']))" > /tmp/fa068-new.log 2>&1; echo "EXIT:$?" >> /tmp/fa068-new.log
  ```
  Expected `EXIT:0`. (The new suites ride `test_shell_suites.py`'s auto-collection; `-k`
  picks the new ones + the C0 regression.)

- [ ] **Step 2: Full suite** — `pytest -n auto -q > /tmp/fa068-full.log 2>&1; echo
  "EXIT:$?" >> /tmp/fa068-full.log` (auto includes every shell suite). Report pass/fail/skip
  counts from the log tail. Any failure: prove pre-existing vs new via a clean detached
  checkout (`git worktree add --detach /tmp/fa068-ref origin/main`, run that test there,
  `git worktree remove /tmp/fa068-ref`), and fix forward if it is NEW.

- [ ] **Step 3: Self-review against the design** — walk the design's "Tests the builder must
  leave" list item by item; each must name a passing check in a shipped suite. Walk
  Decisions 1–5; each must name the task that implemented it. Any gap ⇒ add the missing test
  NOW, not a note.

- [ ] **Step 4: Closing steps** — `lasting-plans complete
  "docs/superpowers/plans/2026-11-29-free-agents-0.68.0-headless-sessions.md"`; commit the
  Status flip (stage by path, trailer, push). Then the wrap-up receipt per the brief:
  branch, `git rev-parse HEAD`, `git ls-remote origin feat/0.68.0-headless` (must match),
  per-task DONE/BLOCKED, red/green/mutation evidence, full-suite counts, decisions made,
  `noticed, not touched:` items, final line `READY: feat/0.68.0-headless <sha>`.

## Adversarial review (tempting shortcut → plausible false success → concrete harm → preventive rule → detector)

1. Working in the canonical checkout (it looks identical) → launcher edits land on the
   branch the user's tooling resolves through → silent behaviour change for every user
   session. Rule: Phase 0 step 1 asserts the worktree path; never `cd` out. Detector: the
   receipt prints `git rev-parse --show-toplevel`.
2. A new suite forgets the PATH stub → a real `claude` launch → provider spend + writes to
   the user's real RUNDIR. Rule: stubs + sandboxes are part of every suite skeleton (Task 1
   Step 1); the argv-log assertion makes the unstubbbed case RED, not silent. Detector:
   argv log non-empty in every launch case.
3. `--background` test leaks a sleeping stub or detached child → port-band exhaustion (the
   2026-10-27 incident: eight leaked stubs filled 4141–4151). Rule: every suite's EXIT trap
   kills its own `$T`-anchored stubs and waits for its detached child. Detector:
   `pgrep -f "$T/stubs"` empty asserted at suite exit.
4. Scan test greps a file the executor also edits (green-but-inert: it tests its own
   fixture) → docs rot while the gate stays green. Rule: the scan suite greps the SHIPPED
   repo files by repo-relative path from the suite's own location, never copies. Detector:
   Task 6 Step 5 mutation (remove the mention → RED).
5. Merge from Phase 0 left conflict markers in `remote-session.sh` → a manifest-class broken
   release (the tagged-commit incident class). Rule: after any merge,
   `git diff --check && ! grep -rn '<<<<<<<' bin/ tests/` before the next commit. Detector:
   the full-suite run in Task 7 (a conflict-markered script fails every suite that sources it).
6. The re-exec child re-detaches recursively (forgets to consume `--background`) → fork
   bomb under the gate. Rule: `LA_HEADLESS_CHILD=1` guard checked before the detach branch;
   the child's args drop `--background`. Detector: Task 3 (f) bounds its wait; a runaway
   child fails the bounded-wait check and the suite's pgrep count.
7. A lower permission read as a higher one: "may push the branch" read as "may merge/tag".
   Rule: the authority matrix names the highest granted boundary in the opening constraints
   AND here; anything not listed is prohibited. Detector: the closing receipt states the
   run stopped at push, and `git tag --list` is untouched.

## Final delivery questions (answered in the closing receipt)

- What is implemented vs only planned? (Every task above ships code + tests; nothing is
  left "documented only".)
- Which receipts actually ran — quote the `EXIT:`/count lines.
- Is user work preserved? (Phase 0 step 5 proved a clean tree; the executor never touches
  uncommitted stranger work.)
- Did the run stop at its authority boundary? (Push only; no merge/tag/release/version/CHANGELOG.)
- Blockers stated plainly: any `BLOCKED:` item names its reason and the phase it stopped.

