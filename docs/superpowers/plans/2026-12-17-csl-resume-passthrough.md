# csl resume + claude flag passthrough Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Launch a free session that continues an existing conversation (`--resume` / `--continue` / `--fork-session` and a few more claude flags), directly or through the csl menu, which offers to relaunch on the model the session last ran on.

**Architecture:** One sourced flag gate (`bin/fa-claude-flags.sh`) refuses launcher-owned flags at both launchers. The local launcher gains the trailing-args passthrough the remote launcher already has. A pure-Python resolver (`bin/fa_resume.py`) turns a session id into {transcript, title, last model, lane, launchable?}; csl hands the flags to the picker in one env var; the picker opens a `ConfirmPanel` first and appends the flags in `command_for()` exactly once.

**Tech Stack:** bash (shipped scripts stay bash-3.2-compatible where they already are), Python 3 stdlib, Textual (picker venv), pytest.

**Spec:** `docs/superpowers/specs/2026-12-17-csl-resume-passthrough-design.md`

**Playbooks:** `Playbook-milestone-qc-offload-test-proof.md` (QC milestones below) and `Workflow — Feature Branches, Git Checkpoints, and Safe Work Preservation.md` (worktree). Found with `ls ~/.claude/plans/_PLAYBOOKS/` + `grep -liE 'csl|launcher|passthrough|resume|picker|milestone'`.

**Routing (Credit Efficient Mode):** every task is tagged. Plan-level note: Tasks 1–3 and 5 are `free:session`-shaped (mechanical, checkable against tests); Task 0 is one message the user sends in their own terminal; Task 4 stays on cloud for its stated reason.

## Global Constraints

- Work in a worktree: `git -C ~/ClaudeWorkspace/free-agents worktree add ~/ClaudeWorkspace/la-csl-resume -b feat/csl-resume-passthrough`. The canonical checkout stays on `main`. Stage by path only.
- Refused (launcher-owned) flags, both `--flag value` and `--flag=value` forms: `--model`, `--settings`, `--permission-mode`, `--tools`, `--system-prompt`, `--system-prompt-file`, `--append-system-prompt`, `--append-system-prompt-file`, `--strict-mcp-config`, `--mcp-config`, `--plugin-dir`, `--dangerously-skip-permissions`. Refusal = exit 2, message names the flag. Everything else passes through unchanged.
- Documented forwarded set: `-r/--resume [id]`, `-c/--continue`, `--fork-session`, `--session-id <uuid>`, `-n/--name <name>`, `--add-dir <dirs…>`, `-w/--worktree [name]`, `--from-pr [value]`, `--agent <agent>`, `-d/--debug [filter]`, `--verbose`.
- Effort words (positional after the alias): exactly `low|medium|high|xhigh|max`.
- Not forwarded on purpose (documented, not filtered): `--bg`, `--remote-control`, `--teleport`.
- The last model is a hint, never a requirement: no resume path may exit non-zero because the last model is unavailable.
- Paid vs free is decided by the presence of a `FREE_AGENTS_SESSION_IDENTITY_V*` system marker, never by `message.model` (free sessions write a `claude-*` spoof id there).
- Every new script answers `--help` and exits 2 on an unknown flag; a sourced file guards its CLI behind a "run directly" check.

## Review Focus

1. **Ids and names with spaces / `=` forms** — `--name "my restart"`, `--resume=<id>`, `--model=x`: must survive csl → picker → launcher intact, and `=`-forms of refused flags must still be refused. Pinned in Task 1 and Task 4.
2. **csl run from the wrong folder** — `csl --resume <id>` where the id lives under another project: exit 2 before any UI, message names the folder to run from. Pinned in Task 3 and Task 4.
3. **A session resumed several times on different models** — the LAST marker decides, not the first (`fa_transcript.identity_marker` returns the first). Pinned in Task 3.
4. **Second launch from the same picker** — after the resumed session exits and the picker returns, picking a model must start a NEW session (no flags). Pinned in Task 4.
5. **Effort-vs-flag ambiguity** — `csl op --resume x`, `csl op high --resume x`, `csl op -- --verbose`: effort parsed only when it is an effort word. Pinned in Task 2.

---

### Task 0: Manual probe — paid session resumed on a free model `cloud: a human must send one message in their own terminal; not delegable to any model`

Decides whether the secondary use works as-is. Not a blocker for Tasks 1–5 (free → free restart is unaffected).

- [ ] **Step 1:** Ask the user to run, from the folder of a short paid session: `csl remote nvidia-mistral-large4 --resume <paid-session-id>` (remote already forwards), send one message, and report whether the reply arrives or the proxy log `$TMPDIR/local-agents-remote/proxy-<port>.log` shows a 400 on thinking/signature blocks.
- [ ] **Step 2:** Record the result in the spec's "Open risk" section. If it fails: add a waypoint `csl-resume-paid-thinking-blocks` (proxy-side stripping), do NOT widen this plan.

### Task 1: Flag gate `free:session`

**Files:**
- Create: `bin/fa-claude-flags.sh`
- Modify: `bin/remote-session.sh` (call the gate on `PASSTHRU` right after the arg loop ends, ~line 2109, before any catalog/proxy work)
- Test: `tests/test_claude_flag_gate.py`

**Interfaces:**
- Produces: `fa_claude_flags_check <caller-name> [args…]` → return 0, or print `<caller-name>: <flag> is set by the free launcher and can't be passed through` to stderr and return 2. `fa_claude_flags_resume_intent [args…]` → prints `resume`, `continue`, `from-pr` or nothing. Running the file directly: `--help` prints both sets; `--check <args…>` runs the check (for tests).

- [ ] **Step 1: Write the failing tests** — `test_refuses_each_owned_flag` (parametrised over every refused flag, both `--x v` and `--x=v`: rc 2, flag name in stderr); `test_passes_unknown_flag` (`--brand-new-flag 1` → rc 0); `test_resume_intent` (`-r id`→`resume`, `--resume=id`→`resume`, `-c`→`continue`, `--from-pr 12`→`from-pr`, `--verbose`→empty); `test_value_that_looks_like_flag_name` (`--name --model` → rc 0, a value is not a flag); `test_remote_session_refuses_before_work` (`remote-session.sh nvidia-glm53 --dry-run --model x` → rc 2, and no proxy started: no new `proxy-*.log`); `test_help` (`--help` rc 0 lists `--fork-session` and `--model`).
- [ ] **Step 2:** `~/.local/pipx/venvs/pytest/bin/pytest tests/test_claude_flag_gate.py -v` → FAIL (file missing).
- [ ] **Step 3: Implement** — value-taking forwarded flags (`--resume --session-id --name --add-dir --worktree --from-pr --agent --debug`) consume their next arg when it doesn't start with `-`, except `--name`, whose next arg is always its value; a value is never mistaken for a flag. Wire into `remote-session.sh`.
- [ ] **Step 4:** Run → PASS. Also `bash -n` and `shellcheck` on both files.
- [ ] **Step 5: Commit** `feat(flags): one gate for launcher-owned claude flags`.

### Task 2: Local launcher passthrough `free:session`

**Files:**
- Modify: `bin/launch-claude-agent.sh:136-137` (positional parse), `:519` (dry-run block), `:1050` (append), help text `:19-45`
- Modify: `bin/local-session.sh` (forward trailing args after the alias to the launcher at `:278`)
- Test: `tests/test_local_launcher_passthrough.py`

**Interfaces:**
- Consumes: `fa_claude_flags_check` (Task 1).
- Produces: `launch-claude-agent.sh <alias> [effort] [claude-flags…|-- claude-flags…]`; `CLAUDE_PASSTHRU` array appended after `CLAUDE_EXTRA_ARGS`; dry-run prints one line `claude flags : <args, each printf %q-quoted>` (or `claude flags : (none)`).

- [ ] **Step 1: Write the failing tests** (all via `--dry-run-skip-preflight`, no backend needed): `test_effort_then_flags` (`op high --resume abc` → flags line `--resume abc`, effort high); `test_flag_right_after_alias` (`op --resume abc` → effort = alias default, flags `--resume abc`); `test_double_dash` (`op -- --verbose`); `test_name_with_space` (`op --name 'my restart'` → `--name my\ restart`); `test_refused_flag` (`op --permission-mode plan` → rc 2); `test_local_session_forwards` (`local-session.sh --dry-run-skip-preflight op --resume abc` shows the same flags line); `test_csl_alias_forwards` (`CSL_LAUNCHER=<stub that prints "$@">` and `csl op --resume abc` → stub sees `op --resume abc`).
- [ ] **Step 2:** Run → FAIL.
- [ ] **Step 3: Implement** — after `MODEL_ALIAS="${1:-}"`: shift; take `$1` as effort only if it is an effort word; drop a leading `--`; the rest is `CLAUDE_PASSTHRU`; run the gate. Help text lists the forwarded and refused sets.
- [ ] **Step 4:** Run → PASS; `tests/test_launcher_smoke.py` and `tests/test_launcher_profiles.sh` still green.
- [ ] **Step 5: Commit** `feat(local): forward claude flags after alias/effort`.

**QC milestone M1 (after Task 2):** requirements = Global Constraints refused/forwarded sets + Review Focus 1 and 5. Files: `bin/fa-claude-flags.sh`, both test files, the diff of both launchers.

### Task 3: Resume resolver + marker alias `free:session`

**Files:**
- Modify: `bin/la-session-identity.sh` (capture `model_alias="${MODEL_ALIAS:-}"` after role resolution, before `:252`; add `"model_alias":"%s"` to the printf at `:422`; document in the header field list)
- Create: `bin/fa_resume.py`
- Test: `tests/test_fa_resume.py` with fixtures under `tests/fixtures/resume/`

**Interfaces:**
- Consumes: `fa_transcript.load_records(path)[0]`, `fa_transcript.MARKER_RE`, `fa_capture.session_title(records, session_id)`.
- Produces:
  - `@dataclass ResumeInfo: session_id: str; path: Path | None; title: str; kind: str  # "local"|"free_api"|"paid"|"unknown"; model_alias: str | None; display: str; effort: str | None; lane: str | None  # "local"|"remote"|None; other_cwd: str | None`
  - `resolve(session_id: str | None, cwd: str, *, continue_: bool = False, projects_root: Path = ~/.claude/projects) -> ResumeInfo` — id given: find `*/<id>.jsonl`, accept only if a record's `cwd` == `cwd`, else `path=None, other_cwd=<its cwd>`; `continue_`: newest transcript whose `cwd` == `cwd`; neither: everything None.
  - `last_marker(records) -> dict | None` — the LAST system-record marker.
  - `alias_for(info: ResumeInfo, remote_rows: list[tuple[str, str, str]]) -> str | None` — `(alias, provider, model_id)` rows; marker `model_alias` wins; else exactly one row matching provider+`actual_model_id`; else None.
  - CLI: `fa_resume.py --json <id> | --continue --json` prints `ResumeInfo` as JSON; rc 0 when found, 2 when `other_cwd` is set (message: `session <id8> belongs to <other_cwd> — run csl from there`), 2 when not found anywhere.

- [ ] **Step 1: Write the failing tests** — fixtures: `local.jsonl` (one local marker), `remote_new.jsonl` (marker with `model_alias`), `remote_old.jsonl` (no `model_alias`), `two_markers.jsonl` (local then remote), `paid.jsonl` (no marker, `message.model: claude-opus-5-5`), `free_spoof.jsonl` (marker + `message.model: claude-opus-5`). Tests: `test_last_marker_wins` (two_markers → remote); `test_paid_named_from_message_model` (kind `paid`, display contains `claude-opus-5-5`, lane `remote`); `test_spoof_is_not_paid` (free_spoof → kind `free_api`); `test_alias_new_marker`; `test_alias_old_marker_unique` / `_ambiguous` (two rows same provider+id → None); `test_wrong_cwd` (rc 2, stderr names the other folder); `test_continue_picks_newest_in_cwd` (ignores a newer one in another cwd); `test_identity_emits_model_alias` (run `la-session-identity.sh` with `MODEL_ALIAS=nvidia-glm53` and a remote `ANTHROPIC_BASE_URL` → JSON has `model_alias == "nvidia-glm53"` while `actual_model_id` is the provider id).
- [ ] **Step 2:** Run → FAIL.
- [ ] **Step 3: Implement.** `lane`: `local`→`local`, `free_api`→`remote`, `paid`→`remote`, else None.
- [ ] **Step 4:** Run → PASS; `tests/test_la_session_identity.sh` still passes.
- [ ] **Step 5: Commit** `feat(resume): resolver + model_alias in the identity marker`.

### Task 4: csl menu resume flow `cloud: Textual modal + nav wiring needs live-picker screenshots against the spec (Playbook rule 5); expires when the ResumeOffer model tests exist and a free session can render screenshots`

**Files:**
- Modify: `bin/csl:79-168` (leading-flag loop accepts the forwarded set when no alias/subcommand follows; collects them; runs `fa_resume.py --json` when resume intent is present; exits 2 on its rc 2; exports `CSL_CLAUDE_ARGS` (JSON array) and `CSL_RESUME_INFO` (the JSON) before `exec session-picker home`)
- Modify: `bin/session_picker_model.py` (new `resume_offer(info: dict, launchable: Callable[[str, str], bool]) -> ResumeOffer`)
- Modify: `bin/session_picker.py` (`command_for` `:572` appends `CSL_CLAUDE_ARGS` once, then pops it from `os.environ`; on start with `CSL_RESUME_INFO`, push `ConfirmPanel` `:698`; banner line on the lane list / Home)
- Modify: `.rtc/pre-flight.sh:79` (add the new Textual test file to `PICKER_TESTS`)
- Test: `tests/test_resume_offer_model.py` (no Textual), `tests/test_resume_picker_0870.py` (Textual pilot)

**Interfaces:**
- Consumes: `ResumeInfo` JSON + `alias_for` (Task 3); launch argv shapes of Task 1/2.
- Produces: `@dataclass ResumeOffer: question: str; detail: str; choices: list[tuple[str, str]]  # ids "relaunch"|"pick"|"cancel"; lane: str | None; alias: str | None; effort: str | None`. Copy (exact): question `↻ Resume "<title>"`; detail `last ran on <display> @ <effort>` or `last ran on <display> — not available in csl` (paid: `last ran on <model> (paid) — not available in csl`); choices launchable → `[("relaunch", "Relaunch on <display> @ <effort>"), ("pick", "Pick another model…"), ("cancel", "Cancel")]`, else `[("pick", "Pick a model…"), ("cancel", "Cancel")]`. No info / no id → no panel, Home with banner `↻ Resuming — pick a model (claude will list the sessions)`.
- `launchable(lane, alias)` uses the picker's loaded rows (local: on disk and not missing; remote: key ✓, not excluded) — same data the lists render.

- [ ] **Step 1: Write the failing model tests** — `test_offer_launchable` (exact copy and three choices); `test_offer_paid` (two choices, lane `remote`, detail has `(paid)`); `test_offer_retired_alias` / `_not_on_disk` / `_keyless` (two choices, never raises); `test_command_for_appends_once` (first local and remote `command_for` contain the args after alias/effort; second call doesn't); `test_args_with_space_roundtrip` (`["--name","my restart"]` survives JSON env → argv); `test_csl_wrong_folder` (`csl --resume <id-from-other-cwd>` → rc 2 before any picker start; a stub `session-picker` on the path fails the test if run).
- [ ] **Step 2: Write the failing pilot tests** — `test_panel_first_screen` (with `CSL_RESUME_INFO` set the first screen is the ConfirmPanel showing the question text — assert RENDERED text, see memory textual-optionlist-highlight-reset); `test_relaunch_launches` (Enter → recorded argv via `tests/picker_harness.py` includes `--resume <id>`); `test_pick_preselects` (pick → lane list, highlighted row = alias); `test_escape_cancels` (nothing launched, rc 0); `test_second_launch_is_plain` (after one launch, a second pick has no `--resume`).
- [ ] **Step 3:** Run both → FAIL.
- [ ] **Step 4: Implement** csl, model, picker wiring.
- [ ] **Step 5:** Run → PASS; full picker gate via `.rtc/pre-flight.sh`'s picker venv command. Render screenshots of the panel (both variants) and the preselected list (Textual `save_screenshot` → `rsvg-convert`), inspect, attach to the milestone receipt.
- [ ] **Step 6: Commit** `feat(csl): resume flow — confirm first, last model as a hint`.

**QC milestone M2 (after Task 4):** requirements = spec §3 Menu launch (all bullets) + Review Focus 2, 3, 4 + "never fails on an unavailable model". Files: Task 3/4 tests, fixtures, `fa_resume.py`, the picker diff, screenshots.

### Task 5: Help, README, CHANGELOG `free:session`

**Files:** `bin/csl` help (`:81-125`), `bin/remote-session.sh` usage, `bin/local-session.sh` usage, `README.md` (csl section), `CHANGELOG.md`.

- [ ] **Step 1:** Add a "Resume / claude flags" block to each help: forwarded set, refused set, `csl --resume <id>` / `csl <alias> [effort] --resume <id>` examples, the run-from-the-session's-folder note.
- [ ] **Step 2:** Run each `--help` (rc 0, block present) and the readme-drift test (`~/.local/pipx/venvs/pytest/bin/pytest -k readme_drift`) → PASS.
- [ ] **Step 3: Commit** `docs(csl): resume + claude flag passthrough`.

**QC milestone M3 (before ship):** one real dogfood, receipt quoted: restart a live free session with `csl --resume <id>` from its folder → panel shows the right model → Relaunch → the conversation continues (the reply references earlier context). Plus the full suite: `~/.local/pipx/venvs/pytest/bin/pytest -n auto -rfEs`, 0 unexpected skips.

## Quality-control milestones (standing rule, verbatim)

*"At each milestone, run /offload (free-agents:offload) — a stateless dispatch to an out-of-family reviewer — with the brief below. Treat its findings as hypotheses: run every proposed mutation; fix or rebut each finding with evidence. Do not start the next task with an open finding."* Brief: the dispatch brief in `Playbook-milestone-qc-offload-test-proof.md`, with that milestone's requirements and files attached via `"files"`. Out-of-family = not the executor's model family (record `model_used`/`family` from the envelope).

Ship: version bump and release follow the repo's `rtc-ship.json` / `/ship`, only on the user's go-ahead.
