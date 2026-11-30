# free-agents 0.68.0 — headless free sessions (remote AND local) — Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: superpowers:executing-plans (NATIVE execution — standing user decision 2026-11-05; never offer the subagent-driven alternative). Steps use checkbox syntax.

**Status:** completed (2026-11-30 — implemented on `feat/0.68.0-headless` through Task 7: full suite 2464 passed / 3 failed, of which 2 fail identically on clean origin/main and 1 passes serially; `lasting-plans complete` had no match for the repo path, so the flip was committed directly — the docs-branch end-of-life flow stays the orchestrator's).

**Goal:** one advertised shim `fa-headless` runs a free Claude Code session as a full background worker on BOTH lanes — run dir for result hand-back, quiet-by-default persistence, opt-in resumability.

**Architecture:** launchers own headless behaviour behind one env contract (`LA_HEADLESS_RUNDIR`); `--background` detaches a re-exec of the launcher itself running the unchanged foreground choreography (proxy + EXIT-trap teardown); `bin/fa-headless` is a thin dispatcher over the two launchers. **Stack:** bash 3.2, python3 for fork+setsid detach (macOS has no `setsid` binary) and JSON; `tests/test_shell_suites.py` auto-collects new `tests/test_*.sh`.

**Spec (approved; do not re-litigate):** `~/.claude/plans/2026-11-29-free-agents-0.68.0-headless-sessions-design.md` — read it and `~/.claude/plans/train2-briefs/COMMON.md` FIRST (git/TDD/receipt/shared-runtime rules apply); the design's "Tests the builder must leave" list is the delivery floor and Task 7 walks it.

**Route tags:** every task is `free:session` — the executor IS a free headless session doing multi-step tool work in this repo. Nothing qualifies for `free:dispatch` (all need disk + tools); none needs cloud.

## Design → task map

| Design item | Task |
|---|---|
| D1 one shim `fa-headless <remote\|local> <alias> (--prompt-file F\|--prompt T) [--effort E] [--background] [-- …]` | 5 |
| D2 `--background` on the launchers and the shim = headless + detached | 3, 4, 5 |
| D3 run dir `$LA_REMOTE_RUNDIR/headless/<YYYYmmdd-HHMMSS>-<rand>/` (`status`, `result.json`, `session_id`, `meta.json`, `log`); `run: <dir>` first stdout line; foreground attached, parent waits on `status` | 1 (+5, 6) |
| D4 quiet by default; `--resumable` opts one run in + reopen line | 2 |
| D5 handovers interactive-only (`fa-headless --help` and the handover skill say so) | 5, 6 |
| BC1 local parity ONCE in `launch-claude-agent.sh` | 4 (variants checked: they do NOT route through it) |
| BC2 the shim is a thin dispatcher, no second launch implementation | 5 |
| BC3 a headless session takes a band port like any other (0.67.0 queue) | none — unchanged; Task 1 asserts the port band |
| BC4 `status` atomic; `failed` on claude non-zero or launcher death before claude starts | 1 |
| BC5 no auto-delete of run dirs; `fa-headless --list` | 5 |
| T1 both lanes stubbed: foreground → `run:` + `status=done` + `result.json`; exit 3 → `failed` + exit code | 1, 4 |
| T2 persistence default/`--resumable` + drop-the-flag mutation | 2 |
| T3 `--background` < 5 s, `running` → `done`, parent-independent | 3 |
| T4 local: prompt CONTENT + `--` passthrough + no TTY | 4 |
| T5 `--help` documents "never for handovers"; unknown lane/flag → exit 2 | 5 |
| T6 scan test names `fa-headless`; raw `-- -p --output-format json` form stays documented | 6 |

**Beyond the design (kept, reason named):** the README subsection (design names skills + routing block; README is the user-facing discovery surface Task 6's scan asserts); Task 4's mirrored C0-refusal case (BC1 parity); Task 7's gate + self-review (process, not feature).

## Global constraints

- Worktree `~/ClaudeWorkspace/.wt/fa-068-headless`, branch `feat/0.68.0-headless` ONLY; never commit in or switch the branch of `~/ClaudeWorkspace/free-agents` (canonical checkout; launchers resolve through it); never `cd` out. Repo-specific prohibitions (COMMON.md's git list applies too): any version bump (`.claude-plugin/plugin.json` stays 0.67.0), CHANGELOG.md, rtc-ship, hand-editing `portable/`, a REAL (unstubbed) launch of any launcher or `fa-headless` (spawns a live proxy, spends quota), and touching waypoints / memory / CLAUDE.md / `~/.claude/plans/` except the receipt the brief names. Silence about an action is not permission.
- **Suite conventions** (every new or changed suite; follow `tests/test_c0_prompt_launch.sh`): `set -u`; `check` counters; `T="$(mktemp -d …)"` sandbox; EXIT trap `rm -rf "$T"` + pgrep-kill of `$T`-anchored stubs; stub `claude` on PATH recording `"$*"` to `$HD_ARGV_LOG`, answering `--version`, printing a result JSON with `session_id` `hd-stub-1234`, exiting `${HD_STUB_EXIT:-0}`, sleeping `${HD_STUB_SLEEP:-0}`; stub `litellm` (named so `_is_our_proxy` teardown finds it) and stub `local-llm-hotswap.sh` printing `SUCCESS_PORT=45999` + `DISPATCH_MODEL=claude-opus-5`; `LA_API_KEYS_DIR="$T/keys"`, `TMPDIR="$T"`, fixture band `LA_REMOTE_PROXY_PORT_MIN=4180` / `MAX=4189` (precedent: `tests/test_c0_prompt_launch.sh:119`; tolerated INSIDE the live band only because `free_port` skips occupied ports and teardown kills `$T`-anchored pids only — never kill or probe by port number), per launch `timeout 120`. Every launch case asserts `$HD_ARGV_LOG` non-empty (an unstubbed `claude` writes no log ⇒ RED, not silent spend). Suites < 60 s.
- Shipped shell is macOS bash 3.2: no `declare -A`, `${var,,}`, `readarray`; suites run under `bash`. Every new script and changed launcher keeps `--help` printing BEFORE any side effect and exits 2 naming an unknown flag/lane. `portable/` is generated — regen via `python3 scripts/build-portable.py`, its own commit (Task 6).

## Phase 0 — forced preflight (read-only; before ANY mutation) — **free:session**

Write three sentences in your working notes connecting this phase to the outcome: what you build, in which checkout, ending in what delivered state. Then:

1. **Checkout identity.** `git rev-parse --show-toplevel && git branch --show-current && git rev-parse HEAD` — must be the worktree above on `feat/0.68.0-headless`. Else STOP: BLOCKED.
2. **Conflict-merge gate (MANDATORY — orchestrator review 2026-11-29).** `git fetch origin --tags`, then `git ls-remote --tags origin 'v0.67.1'`. NO tag ⇒ `BLOCKED: v0.67.1 not shipped yet` — do not start Task 1 (Task 4 restructures `launch-claude-agent.sh`'s argument parser, which 0.67.1's F3 also edits; building first and merging later is the expensive order). Tag EXISTS ⇒ `git merge origin/main` (a pushed branch is MERGED, never rebased; resolve conflicts by hand, never take one side wholesale), then re-run `pytest -n 4 -q tests/test_port_queue_wait.py tests/test_lane_approval.py tests/test_lane_wiring.py` and `bin/watch-until --self-test`, plus `git diff --check` and the `<<<<<<<` grep. 0.67.1's hazard files: `bin/remote-session.sh` (`free_port()` t=0 line, `_port_wait_record_write` JSON, the `--priority` owners-entry write), `bin/launch-claude-agent.sh` (`--priority` owners-entry write after `LA_SESSION_ID` is final), `bin/rate_limiter.py`, `bin/watch-until` (MULTILINE). Record the merge sha. Re-grep every edit-site anchor AFTER the merge (step 3).
3. **Anchor re-verification.** Each task's edit-site line numbers were grepped live in this worktree @ `53ff2f0`; re-grep the anchor text, record any new line number in the receipt, and treat a changed CONSTRUCT (not just a moved line) as BLOCKED for that task.
4. **Baseline green** (COMMON.md gate-style, read the `EXIT:` line): `tests/test_c0_prompt_launch.sh` ⇒ `EXIT:0`, then `pytest -n 4 -q tests/test_port_queue_wait.py tests/test_shell_suites.py -k c0_prompt` ⇒ `EXIT:0`. A red baseline is diagnosed FIRST (clean detached checkout of `origin/main` proves pre-existing vs new).
5. **Tool facts.** `claude --help | grep -c -- --no-session-persistence` ≥ 1 (verified live); `bin/watch-until --help` exits 0; `test ! -e bin/fa-headless`; `git status --porcelain` empty (else back up or commit stranger work FIRST — never build on unexplained dirt).
6. Any unverifiable prerequisite ⇒ `BLOCKED: <item> — <reason>`, continue with the next task; blockers stated plainly in the closing receipt.

## Authority matrix

| Operation | Status |
|---|---|
| Edit `bin/`, `skills/`, `README.md`, new `tests/` on this branch | **Allowed** |
| Commit (stage by path) + push this branch, per task | **Allowed** |
| `git merge origin/main` in Phase 0 IF the v0.67.1 tag exists | **Allowed** (merge only) |
| `python3 scripts/build-portable.py` + `--check`, its own commit | **Allowed** (Task 6) |
| `lasting-plans complete` status flip + push | **Allowed** (closing step) |
| Merge to main / tag / release / version bump / CHANGELOG.md / rtc-ship | **Prohibited** |
| Force-push, rebase the pushed branch, rewrite published history | **Prohibited** |
| Kill/restart/reconfigure ports 4141–4210 / 8000–8010; `pkill`; `remote-session.sh --stop`; `la-evict.sh` | **Prohibited** |
| A REAL (unstubbed) launch of any launcher or `fa-headless` | **Prohibited** here (tests stub) |
| Hand-edit `portable/`; edit waypoints / memory / CLAUDE.md / `~/.claude/plans/` | **Prohibited** |

---

### Task 1: remote lane — headless run-dir protocol — **free:session**

**Goal:** `remote-session.sh` runs headless under one env contract: run dir + `run: <dir>` first line + claude `-p --output-format json` + `status`/`result.json`/`meta.json`/`log`, rc propagated. **Edit sites:** `bin/remote-session.sh:main` (env branch after the C0 validation block ~`:2000`), `claude_cmd` build (`:2861-2877`), final launch (`:3017-3026`), `_teardown()` (`:2829`) + new `_hd_mark_failed()`, `--help` (`:211-230`); create `tests/test_headless_remote.sh`.

**Env contract (Tasks 2–5 consume verbatim):** `LA_HEADLESS_RUNDIR=<abs dir>` set ⇒ append `-p --output-format json` then `--no-session-persistence` (unless `LA_HEADLESS_RESUMABLE=1`) to `claude_cmd`; claude stdin `< /dev/null`, stdout `> "$RUN/result.json"`, stderr `>> "$RUN/log"`; `run: <dir>` FIRST unless `LA_HEADLESS_CHILD=1`; exit rc == claude's. Dir `$LA_REMOTE_RUNDIR/headless/<YYYYmmdd-HHMMSS>-<rand>/` (resolve `LA_REMOTE_RUNDIR` as at `:100`; `mktemp -d "$RUNDIR/headless/<ts>-XXXXXXXX"`; initial `status`=`running`; atomic tmp+mv); `meta.json` keys `lane=remote`, `alias`, `port` (after `PORT="$(start_proxy …)"` `:2571`), `launcher_pid`, `launcher_start`, `started` (ISO-8601 UTC), `prompt_source` (`<path>`|`inline`), `exit_code` on completion; `session_id` is Task 2's.

**Failing test:** `tests/test_headless_remote.sh` `headless_foreground_done` — pre-create `LA_HEADLESS_RUNDIR="$T/hd-done"`, run `timeout 120 bash bin/remote-session.sh "$ALIAS" --prompt-file "$T/p.md"`; assert `rc -eq 0`, `[ "$(head -1 "$out")" = "run: $T/hd-done" ]`, `[ "$(cat "$dir/status")" = done ]`, `result.json` byte-equals the stub JSON, `meta.json` `lane=remote` + numeric `port` in the 4180–4189 band + `exit_code=0` + `launcher_pid`, argv has `--output-format json`/`-p`/`--no-session-persistence` and the prompt CONTENT marker (not `--prompt-file`), and the stub litellm is gone. **Red:** the launcher ignores `LA_HEADLESS_RUNDIR` ⇒ the `run: ` first-line check FAILs. Per the design's test list also add `…_failed` (`HD_STUB_EXIT=3` ⇒ `rc -eq 3`, `failed`, `exit_code=3`), `…_dirs_distinct`, `…_dies_before_claude` (empty `LA_API_KEYS_DIR` ⇒ `failed`, refusal in `log`), `…_interrupted` (`HD_STUB_SLEEP=30` + `timeout 5`).

**Implement:** the env branch requires the dir (missing ⇒ `exit 2` naming it — explicit overrides fail loudly), prints `run: <dir>` unless `LA_HEADLESS_CHILD=1`, sets `HD_ACTIVE=1`; at the final launch it appends the headless flags BEFORE the prompt/PASSTHRU append (`:2960-2967` order preserved), redirects the subshell `>"$RUN/result.json" 2>>"$RUN/log" < /dev/null`, merges `exit_code` into `meta.json`, writes `status`=`done`/`failed` from rc. `_hd_mark_failed()` (writes `failed` iff `status` still reads `running`) runs from a preliminary trap at the env branch — the main `trap _teardown …` only fires from `:2843`, AFTER validation (`:2390`, `:2482`) — and from `_teardown()` for the post-proxy window; INT/TERM/HUP included.

**Mutation:** delete the `--no-session-persistence` append ⇒ argv RED; comment out `_teardown`'s failed-write ⇒ `…_interrupted` RED. Green also re-runs `bash tests/test_c0_prompt_launch.sh` (no env var ⇒ no behaviour change). **Commit:** `git add bin/remote-session.sh tests/test_headless_remote.sh` — `feat(0.68.0): headless run-dir protocol on the remote lane (LA_HEADLESS_RUNDIR env contract)` + trailer + push.

---

### Task 2: persistence — `--resumable` opt-in, quiet by default — **free:session**

**Goal:** default headless runs keep no transcript; one run opts in and hands back its session id. **Edit sites:** `bin/remote-session.sh:main` (the Task-1 headless branch); `tests/test_headless_remote.sh` (new case group).

**Implement:** honour `LA_HEADLESS_RESUMABLE=1` — OMIT `--no-session-persistence`; after claude exits 0, write the id from `result.json` (python3 `json.load(...).get("session_id","")`, atomic tmp+mv) to `$RUNDIR/session_id`, fail-open (missing/unparseable/id-less JSON writes NO file, never crashes); print `launch-remote-window.sh <alias> -- --resume <session_id>` as the LAST stdout line.

**Failing test:** `quiet_by_default` (`[ ! -e "$dir/session_id" ]`, no resume line) and `resumable_opt_in` (argv lacks the default flag, `[ "$(cat "$dir/session_id")" = "hd-stub-1234" ]`, last line is the reopen command, `status=done`), plus `resumable_no_json` (exit 0 but stdout is not JSON ⇒ `status=done`, NO `session_id`, no traceback). **Red:** FAIL on `resumable_opt_in`.

**Mutation:** delete the default flag append ⇒ Task 1's argv assertion RED; print the resume line on the DEFAULT path too ⇒ `quiet_by_default` RED (a flag that flips the wrong side is the failure this guards). **Commit:** `git add bin/remote-session.sh tests/test_headless_remote.sh` — `feat(0.68.0): --resumable opt-in — session_id hand-back + reopen line` + trailer + push.

---

### Task 3: `--background` on `remote-session.sh` — headless + detached — **free:session**

**Goal:** `--background` returns at once printing the run dir while a detached child runs the session, owning its proxy and teardown, independent of the caller's lifetime. **Edit sites:** `bin/remote-session.sh:main` arg case (`:1923-1971`, add `--background)`), new `_headless_detach()` near `_teardown()` (`:2829`), `--help` (`:211-230`); `tests/test_headless_remote.sh` (background case group).

**Implement:** `--background) BACKGROUND=1; shift ;;`. After the C0 validation block, when `BACKGROUND=1` and `LA_HEADLESS_CHILD` is NOT set (the ONLY re-detach guard — orchestrator review: keying it on `LA_HEADLESS_RUNDIR` would make `fa-headless --background` run in the FOREGROUND, because the shim always exports that var): if `LA_HEADLESS_RUNDIR` is set, REUSE that dir (the shim made it), else create the run dir + initial `status`=`running`; export `LA_HEADLESS_RUNDIR` + `LA_HEADLESS_CHILD=1`, build `_child_args` (all `"$@"` minus `--background`), fork+setsid+execv a detached copy of `"$0"` via python3 (`nohup … &` alone dies with a killed process group), child stdin `/dev/null`, parent exits at once WITHOUT waiting, print `run: <dir>`, `exit 0`. The child inherits `LA_HEADLESS_CHILD=1`, so Task 1's branch stays silent and runs the foreground choreography unchanged (`trap _teardown EXIT INT TERM HUP` `:2843`); the detach branch is guarded on that env var (no fork bomb).

**Failing test:** `background_returns_fast` (`HD_STUB_SLEEP=30`) asserts `elapsed=$(( $(date +%s) - start ))` **`-lt 5`**, first line `run: <dir>`, `status` reads `running` immediately after, then a BOUNDED wait (`for i in $(seq 1 60); do grep -qE '^(done|failed)$' "$dir/status" && break; sleep 1; done` — never infinite) reaches `done`; `background_survives_parent_kill` — launch the caller in its OWN process group (`python3 -c 'import os,sys; os.setpgrp(); os.execvp(sys.argv[1], sys.argv[1:])' bash bin/remote-session.sh …`), then `kill -9 -- -<that pgid>` immediately after it returns — killing the whole PROCESS GROUP is what a dying Bash-tool job does, and a plain `kill -9 <pid>` would NOT kill a plain `&` child (it is just reparented), so the mutation below would stay green (orchestrator review); the run must still reach `done` inside the bounded wait, and the suite records the child pid (pgrep scoped to `$T`) and kills it in its EXIT trap. **Red:** FAIL on `elapsed -lt 5` (today `--background` is an unknown option ⇒ exit 2, no run dir).

**Mutation:** replace the python3 fork+setsid detach with a plain `bash "$0" … &` (the tempting shortcut) ⇒ `background_survives_parent_kill` RED — the discriminant that the detach MECHANISM, not just the flag, exists. Green also: suite < 60 s, `pgrep -f "$T/stubs"` empty at exit (leaked stubs filled 4141–4151 on 2026-10-27), C0 suite PASS. **Commit:** `git add bin/remote-session.sh tests/test_headless_remote.sh` — `feat(0.68.0): --background on remote-session.sh — detached headless run, parent-independent` + trailer + push.

---

### Task 4: local launcher parity — `launch-claude-agent.sh` — **free:session**

**Goal:** the local lane gains `--prompt-file` / `--prompt` / `--` passthrough / `--background` and the same headless env contract — ONCE here (BC1; the omlx / rapid-auto variants do NOT exec through this script, so they are out of scope, not a second implementation). **Edit sites:** `bin/launch-claude-agent.sh:main` arg case (`:18` — the single `case` becomes a `while [ $# -gt 0 ]` loop preserving every existing flag's behaviour and exit code, `-?*)` → exit 2), `--help` (`:20-62`), the headless branch around the final launch (`la_memguard_claude …` `:1024`), a headless-scoped `trap` (local has NO EXIT trap today — add exactly one, set only when `HD_ACTIVE=1`); create `tests/test_headless_local.sh` on `tests/test_launcher_smoke.py`'s fixture copy (it already dry-runs this launcher green), with `LA_CUR_SERVE=rapid` (`:433,488`) so the spoof id resolves with NO server and NO curl.

**Implement:** new flags `--prompt-file PATH`, `--prompt TEXT`, `--background`, `--` (everything after passes to claude); `--effort` stays POSITIONAL (`MODEL_ALIAS` `:135` / `EFFORT_OVERRIDE` `:136` — the shim maps its `--effort E` onto the positional; the launcher gains no `--effort` flag); C0 validation mirrored (missing/empty/whitespace file, mutual exclusion, empty `--prompt` → exit 2 naming the reason) BEFORE the hotswap call (`:557`). Headless launch: append to `CLAUDE_EXTRA_ARGS` before `:1024` — `-p --output-format json`, `--no-session-persistence` unless `LA_HEADLESS_RESUMABLE=1`, the prompt CONTENT (never the path — C0 rule), then passthrough; run the final `la_memguard_claude …` with stdout `> "$RUNDIR/result.json"`, stderr `>> "$RUNDIR/log"`, stdin `< /dev/null` when `HD_ACTIVE` (`LA_MEMGUARD=0` ⇒ plain child at `la-memguard-run.sh:47`; no-TTY already forces `mode=direct` at `:54-56`). `--background` reuses Task 3's detach shape; the local child owns no proxy (hotswap servers are shared and REUSED — no server teardown is added). `meta.json`: `lane=local`, `alias`, `port=$VLLM_PORT`, same other keys; the LOCAL resume line is `new-local-window.sh <alias> -- --resume <session_id>`.

**Failing test:** `tests/test_headless_local.sh` `prompt_file_content_reaches_argv` asserts **`grep -q "PROMPT_MARKER" "$HD_ARGV_LOG" && ! grep -q "$F" "$HD_ARGV_LOG"`** (the CONTENT reaches claude, the path does not); plus `passthrough_reaches_argv`, `no_tty_required` (whole suite runs with stdin `< /dev/null`), `headless_foreground_run` (first line `run: <dir>`, `status=done`, `result.json` == stub JSON, `meta.json lane=local` + `port=45999`; `HD_STUB_EXIT=3` ⇒ `status=failed`, `exit_code=3`), `background_detached` (< 5 s, `running` then `done`), `resumable_local` (argv lacks the default flag, `session_id` written, last line is the `new-local-window.sh` reopen command), `c0_refusal_before_hotswap` (exit 2 and the hotswap stub NEVER ran). **Red:** FAIL at `prompt_file_content_reaches_argv` (unknown-option exit 2 today).

**Mutation:** delete the prompt-content append from the local headless branch ⇒ the FIRST case RED; delete `--no-session-persistence` ⇒ `headless_foreground_run`'s argv assertion RED. Green also: `bash tests/test_temperature_validation.sh tests/test_free_session_subagents.sh tests/test_hotswap_ram_preflight.sh` and `pytest -n 4 -q tests/test_launcher_smoke.py tests/test_launch_local_auto_mode_cli.py` (the arg-parse restructure must not change existing behaviour). **Commit:** `git add bin/launch-claude-agent.sh tests/test_headless_local.sh` — `feat(0.68.0): local launcher parity — --prompt-file/--prompt/--/--background + the headless env contract` + trailer + push.

---

### Task 5: `bin/fa-headless` — the one advertised shim — **free:session**

**Goal:** a thin dispatcher over the two launchers that validates the CLI, creates the run dir and hands the session off — no second launch implementation (BC2). **Edit sites:** create `bin/fa-headless` (bash 3.2, symlink-resolving header like `bin/launch-claude-agent.sh:111`, `--help` before any side effect) and `tests/test_fa_headless.sh`.

**CLI (design decision 1, verbatim):** `fa-headless [--help] [--list] <remote|local> <alias> (--prompt-file F | --prompt T) [--effort low|medium|high|xhigh|max] [--background] [--resumable] [-- <extra claude args>]`

**Implement:** `_resolve_rundir()` duplicates ONE expression — comment it as derived from `config/remote-agents.sh:173` / `remote-session.sh:100` (the accepted two-line duplication; the launchers stay the authority on the default). The shim creates the run dir (Task 1's shape) + initial `status`=`running`, exports `LA_HEADLESS_RUNDIR` (+ `LA_HEADLESS_RESUMABLE=1` for `--resumable`) and execs the launcher: `remote` → `bin/remote-session.sh <alias> --effort <E>? (--prompt-file F | --prompt T) [--background]? [-- …]`; `local` → `bin/launch-claude-agent.sh <alias> <E-as-positional>? (--prompt-file F | --prompt T) [--background]? [-- …]`. ONE printer per path — the launcher prints `run: <dir>` (the shim sets no `LA_HEADLESS_CHILD`). Validation BEFORE any exec, each exit 2 naming the offender: unknown lane, unknown flag, neither prompt option, missing alias, both prompt options (mirror of the launchers' C0 rules). `--help` exits 0 and prints `Offload only — never for handovers`. `--list` exits 0: one line per run dir under `${LA_REMOTE_RUNDIR:-…}/headless/`, name-sorted (= time-sorted), format `<dir> <status> <lane>/<alias>` (missing/corrupt status or meta ⇒ `-` placeholders, never an error; zero dirs ⇒ prints nothing, exit 0). Foreground (no `--background`) stays attached until the session ends; its exit code is the launcher's (= claude's).

**Failing test:** `tests/test_fa_headless.sh` — PATH-stubbed `claude`/`litellm`/hotswap, invoked as `bash bin/fa-headless` with the REAL sibling launchers. `help_documents_no_handovers` (exit 0 + contains `never for handovers`), `unknown_lane_exits_2` (names the lane), `unknown_flag_exits_2` (names the flag), `missing_prompt_option_exits_2`, `remote_done_through_shim` (first line `run: <dir>`, `status=done`, `meta.json lane=remote`), `local_done_through_shim` (`lane=local`), `background_through_shim` (< 5 s then `done`), `resumable_through_shim` (`session_id` + reopen last line), `list_prints_runs` (the runs from the two done cases, newest last), `shim_early_failure` (EMPTY `LA_API_KEYS_DIR` ⇒ exit non-zero, `status=failed`, refusal in `log`). **Red:** FAIL at `help_documents_no_handovers` — `bin/fa-headless` does not exist.

**Mutation:** make the unknown-lane branch `exit 0` ⇒ `unknown_lane_exits_2` RED. Make the shim skip the `LA_HEADLESS_RUNDIR` export ⇒ `remote_done_through_shim` RED (no run dir printed). Green also re-runs Tasks 1–4's suites (the env contract must not have drifted). **Commit:** `git add bin/fa-headless tests/test_fa_headless.sh` — `feat(0.68.0): fa-headless — the one advertised headless entry point for both lanes` + trailer + push.

---

### Task 6: documentation — skills, routing block, README, scan test — **free:session**

**Goal:** the shim is discoverable where the routing block, the handover skill and the README speak, and a scan test keeps it that way. **Edit sites:** `skills/offload/SKILL.md` routing block ONLY (`:39-63` between `<!-- fa:routing:begin -->` / `<!-- fa:routing:end -->`; keep < 1,500 bytes; FIRST run `grep -rn assertIn tests/ | grep -i -e routing -e nudge` for the pinned-phrase list per the block's own instruction); `skills/free-session-handover/SKILL.md` (one added line: fa-headless is offload only, never for handovers); `README.md` (short "Headless free sessions" subsection: `fa-headless`, both lanes, run dir + `status`/`result.json`, `--resumable`, `--list`, never-for-handovers, and the parent-wait recipe `bin/watch-until --file-regex <rundir>/status '(?m)^(done|failed)$' --deadline …` run via `run_in_background`); create `tests/test_headless_docs_scan.sh`. Historical records are NOT rewritten: `skills/free-session-handover/references/*.md` stay untouched.

**Implement:** rewrite the routing block's `free:session` bullet to lead with `fa-headless <remote|local> <alias> --prompt-file <brief.md> [--background]` and keep the raw form `remote-session.sh <alias> --prompt-file <brief.md> -- -p --output-format json < /dev/null` documented as the low-level route (design: the raw form stays). Byte check `sed -n '/fa:routing:begin/,/fa:routing:end/p' skills/offload/SKILL.md | wc -c` ≤ 1500.

**Failing test:** `tests/test_headless_docs_scan.sh` greps the SHIPPED files by repo-relative path (never a copy — it must not test its own fixture): (1) `fa-headless` appears between the routing markers; (2) the file still contains `-- -p --output-format json`; (3) the block is ≤ 1,500 bytes; (4) `skills/free-session-handover/SKILL.md` contains `never for handovers`; (5) `bash bin/fa-headless --help` contains it; (6) `README.md` contains `fa-headless`. **Red:** FAIL on (1), (4), (6).

**Mutation:** remove `fa-headless` from the routing block ⇒ (1) RED. Insert 1,600 bytes of comment inside the markers ⇒ (3) RED. Green also: the pinned-phrase suites `tests/test_offload_nudge_single_source_0540.py` + `tests/test_cloud_agent_intercept.py` PASS (a WRAPPED pinned phrase is the recorded failure mode, 2026-11-27 — so re-wrap nothing). **Commits (two, staged by path):** first `git add skills/offload/SKILL.md skills/free-session-handover/SKILL.md README.md tests/test_headless_docs_scan.sh` — `docs(0.68.0): advertise fa-headless — skills, routing block, README + scan test`; then `python3 scripts/build-portable.py` + `--check` (exit 0) and `git add portable/` — `build: regen portable/ for the fa-headless docs change`. Trailer + push on both.

---

### Task 7: final gate, full-suite proof, closing — **free:session**

1. **New suites, gate-style** (read the `EXIT:` line): `… subprocess.call(['pytest','-n','4','-q','tests/test_shell_suites.py','-k','headless or fa_headless or c0_prompt'])` ⇒ `EXIT:0`.
2. **Full suite:** `pytest -n auto -q > /tmp/fa068-full.log 2>&1; echo "EXIT:$?" >> …` (auto includes every shell suite); report pass/fail/skip from the log tail. Any failure: prove pre-existing vs new in a clean detached checkout (`git worktree add --detach /tmp/fa068-ref origin/main`, run it there, `git worktree remove /tmp/fa068-ref`) and fix forward if NEW.
3. **Self-review against the design:** walk the map above and the design's own "Tests the builder must leave" list — each line must name a passing check in a shipped suite; any gap ⇒ add the missing test NOW, not a note.
4. **Closing:** `lasting-plans complete "docs/superpowers/plans/2026-11-29-free-agents-0.68.0-headless-sessions.md"`; commit the Status flip (stage by path, trailer, push). Then the receipt per the brief.

## Receipt (every task, per COMMON.md)

Branch; `git rev-parse HEAD`; `git ls-remote origin feat/0.68.0-headless` (must match); per task DONE/BLOCKED/SKIPPED + files changed; red evidence (command + the failing assertion line); green evidence; both mutation reds; the Phase 0 merge sha if a merge happened; the anchor re-derivations; decisions made and why; `noticed, not touched:` items; full-suite counts. LAST line exactly `READY: feat/0.68.0-headless <full sha>`. Never fabricate a sha, a count or a test name — copy them from command output.