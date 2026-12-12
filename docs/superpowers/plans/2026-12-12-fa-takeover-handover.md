# fa-takeover handover — implementation plan

> **For agentic workers:** REQUIRED SUB-SKILL: use superpowers:executing-plans (native execution by standing user decision 2026-11-05 — this session drives every task, plus one final whole-change review; never offer subagent-driven).

**Status:** in-progress

> **Lasting Plans:** when every task below is done, set the Status line to `completed` by running `lasting-plans complete "<this file>"` as the closing step.

**Goal:** add a user-run `fa-takeover handover <successor-session>` that records the decision to hand the driver role BACK to a successor in the lineage journal — the one channel the `superseded-notice` hook reads — closing waypoint `fa-takeover-handback` (free-agents 0.82.0).

**Architecture:** the lineage journal's fold (`fa_lineage.driver`) already moves the driver on any `launch{successor}` event, so `handover` appends `launch{successor, route:"handover", by:<caller>, tk}` — no fold change. The successor gets an inbox delta (`deliver`, kind `"handover"`, whose no-ack force-launch spawn must be skipped exactly like `"standdown"` because the journal already moved the driver); the stood-down old driver's next hook turn prints a handed-over notice via a `route=="handover"` branch in `journal_standdown`; the true-recovery notice names the new command so the waypoint's scenario (source came back, user wants the successor to keep driving) is one command instead of a hand confirmation.

**Tech Stack:** Python 3 stdlib only, repo conventions: one `os.write` journal append in `fa_lineage.append`, argparse subparsers in `bin/fa-takeover`, hook text in `hooks/superseded-notice.py`, pytest with tmp_path roots (`FA_TAKEOVER_DIR`, `FA_HOLD_SPAWN=0`).

**Spec:** waypoint `fa-takeover-handback` (created 2026-12-09): "no way to hand the driver role BACK to a successor after takeback… Proposed fix: a user-run `fa-takeover handover <successor-session>` that records your decision where the hook reads it." User approval (source session line 172): build it, judgement on design, `/plan-airtight`.

## Global constraints

- TDD every change: test fails for the right reason first, then passes; each new guard mutation-checked RED (handoff standing rule 4).
- Commit milestones staged BY PATH (never `git add -A`), on `main` directly (repo convention), trailer: `Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>` + `Co-Authored-By: Mistral Large 4 "Le Chonk" 1T-A52B <noreply@mistral.ai>` (memory commit-attribution-by-model; this is a free-lane Mistral session).
- Never switch the branch of the launcher-resolved checkout; work on `main` as the handoff names it. Never touch ports 4141–4190/8000–8010, never `remote-session.sh --stop`.
- Every script/CLI change keeps `--help` working and lists the new subcommand (repo rule: verify by RUNNING `--help`).
- Version surfaces that must ALL equal the release: `VERSION`, `.claude-plugin/plugin.json`, `portable/.claude-plugin/plugin.json`, `CHANGELOG.md` top entry, `docs/ROADMAP.md` "Current released version" line.
- Tests never touch the live takeover root: tmp_path + `FA_TAKEOVER_DIR` + `FA_HOLD_SPAWN=0`; no window opens.

## Authority matrix

| Operation | Verdict | Basis |
|---|---|---|
| Edit + local commit on `main` of `~/ClaudeWorkspace/free-agents` | allowed now | handoff standing rules 2–3; repo convention (direct main commits, e.g. 6d2f61b5) |
| Push `main` to origin | allowed now | free-session standing default ships by default (merge/tag/release); handoff rule 3 depth = FULL LOOP (recorded here per rule 3; LA_GH_RELEASE_DENIED=0, no handoff-stated depth) |
| Tag `v0.82.0` + `gh release create` | allowed now | same standing default; tag_gate: tagged commit's version surfaces must equal the tag |
| `claude plugin update` / get-haiggoh refresh of free-agents | allowed now | same |
| Force-push, moving/deleting a published tag, hand-editing plugin cache or installed_plugins.json | PROHIBITED | no-hidden-changes; fix forward |
| Running `handover` against the LIVE takeover root (dogfood) | PROHIBITED | use a temp `FA_TAKEOVER_DIR` with a synthetic journal |
| Killing/restarting proxies or other sessions' state | PROHIBITED | handoff rule 7 |

## Phase 0 — preflight (receipts from THIS session, 2026-12-12)

1. `git -C ~/ClaudeWorkspace/free-agents rev-parse HEAD origin/main` → both `6d2f61b5fc2b…`, `status --porcelain` empty. Verified.
2. Lineage inbox watcher armed on db0ccab8 (background task b1cg89apz); handoff `## Takeover reconciliation` written with nonce 6fb8b13eabfa5113. Verified (edited file).
3. Baseline to run before any edit: `pytest tests/test_lineage_standdown.py tests/test_lineage_inbox.py tests/test_superseded_notice.py tests/test_fa_takeover_cli.py tests/test_fa_lineage.py -q` — receipt: N passed, 0 failed (record N here when run).

## Review focus (inputs no task's happy path covers)

1. Caller is not the current driver → must refuse, not silently re-drive (two drivers). Pinned by task 1 test `test_handover_refuses_when_caller_not_driver`.
2. Successor arg is a prefix matching zero or multiple members → exit 4 naming members; unique prefix resolves. Pinned by `test_handover_refuses_unknown_successor` + prefix use in test 1.
3. `--from` absent and `CLAUDE_CODE_SESSION_ID` unset → exit 2 usage, no journal write. Pinned by `test_handover_needs_from_without_env`.
4. A `handover` delta must NOT spawn the no-ack force-launch watcher (journal already moved the driver — same reason as standdown). Pinned by `test_handover_does_not_spawn_ack_watcher` with a planted positive (kind `"delta"` DOES spawn).
5. Empty/absent journal for `--from` → exit 4, no crash. Pinned by `test_handover_unknown_lineage`.

## Task 1 — failing tests first (TDD red)

**Files:** Create: `tests/test_fa_takeover_handover.py`

Imports mirror `test_lineage_standdown.py`: `from test_superseded_notice import SRC, SUCC, OTHER_TOKEN, _session_file, jlaunch, jwall, notice, run_as` and `from test_lineage_inbox import ft`; `import fa_lineage as fl`. Each test sets `HOME`/`FA_TAKEOVER_DIR` to tmp_path and `FA_HOLD_SPAWN=0` via monkeypatch (pattern of `test_takeback_delivers_inbox_standdown`).

- [ ] Write the nine tests: (1) `test_handover_moves_driver_and_delivers_role_notice` — plant `jwall(root,SRC,SRC,hint="AAAA")`, `jlaunch(root,SRC,"tk-1",SUCC)`, `_session_file(tmp_path, os.getpid())`; `ft.main(["handover", SUCC[:8], "--from", SRC]) == 0`; assert an event `kind=="launch" and route=="handover" and successor==SUCC and by==SRC` exists, `fl.driver(evs)==SUCC`, one inbox file under `inbox/SUCC` whose body contains "driver" and `f"watch {SUCC}"`, and a `delta` event with `what=="handover"`. (2) `test_handover_does_not_spawn_ack_watcher` — delenv `FA_HOLD_SPAWN`, monkeypatch `fl.subprocess.Popen` to record; run handover; assert zero Popen calls; planted positive: `fl.deliver(root, SRC, SUCC, "delta", "x")` with the same monkeypatch records one Popen. (3) `test_handover_refuses_when_caller_not_driver` — driver is SUCC (wall+launch planted); `ft.main(["handover", SUCC[:8], "--from", SRC"]) == 3`; driver still SUCC; event count unchanged. (4) `test_handover_refuses_unknown_successor` — `== 4`, stderr lists SRC/SUCC. (5) `test_handover_needs_from_without_env` — delenv `CLAUDE_CODE_SESSION_ID`, no `--from` → `== 2`, journal unchanged. (6) `test_handover_unknown_lineage` — fresh root, `--from` a sid in no journal → `== 4`. (7) `test_hook_handed_over_text_to_old_driver` — after a successful handover, `notice(run_as(tmp_path, SRC))` contains `"handed"` and `SUCC[:8]`. (8) `test_true_recovery_notice_names_handover` — plant wall+launch, `_session_file`, `notice(run_as(tmp_path, SRC, token=OTHER_TOKEN))` contains `f"fa-takeover handover {SUCC[:8]}"`. (9) `test_parser_has_handover` — `ft.build_parser().parse_args(["handover","x","--from","y"]).command == "handover"`; `--help` exits 0 and stdout contains "handover" (pytest.raises(SystemExit) + capsys).
- [ ] Run: `pytest tests/test_fa_takeover_handover.py -q` → all RED for the right reasons (cmd_handover missing / AttributeError / assertion on missing event). Receipt: exit != 0, list which tests fail how.

## Task 2 — fa_lineage: handover text + deliver() spawn skip

**Files:** Modify: `bin/fa_lineage.py`

- [ ] Add next to `standdown_text` (line ~356): `HANDOVER_BASE` + `def handover_text(by8: str, arm: str) -> str` — body: the user handed the driver role to YOU (run by {by8} via `fa-takeover handover`); you are the driver now; keep the inbox watcher armed (re-arm: {arm}).
- [ ] In `deliver()` (line ~411) extend the no-ack-spawn skip: `if kind not in ("standdown", "handover") and os.environ.get("FA_HOLD_SPAWN") != "0":` — comment already states the reason (journal moved the driver; force-launch would start a second driver).
- [ ] Run `pytest tests/test_fa_takeover_handover.py -q` → tests 1,2,7,8 partially green where possible; receipt: remaining REDs are exactly the cmd_handover/hook ones.

## Task 3 — bin/fa-takeover: cmd_handover + parser + docstring

**Files:** Modify: `bin/fa-takeover`

- [ ] `def cmd_handover(args) -> int` (place after `cmd_takeback`, line ~1058): `root = _root()`; `from_sid = args.from or os.environ.get("CLAUDE_CODE_SESSION_ID") or ""` → if not from_sid: print usage naming `--from`/CLAUDE_CODE_SESSION_ID, return EXIT_USAGE(2). `lineage = fa_lineage.lineage_root_for(root, from_sid)`; `events = fa_lineage.read(root, lineage)`; if not events → stderr "no lineage journal for …", EXIT_NOT_FOUND(4). `drv = fa_lineage.driver(events)`; if `drv != from_sid` → stderr "lineage {lineage[:8]} is driven by {drv[:8] or 'nobody'} — only the driver can hand the role away (take it back first: fa-takeover takeback {from_sid[:8]})", EXIT_REFUSED(3). Resolve successor: unique prefix over `fa_lineage.members(events)` (collect matches; 0 or >1 → EXIT_NOT_FOUND with the member list; match == from_sid → EXIT_USAGE). `fa_lineage.append(root, lineage, {"kind": "launch", "successor": succ, "route": "handover", "by": from_sid, "tk": fa_lineage.newest_tk(events) or ""})`; `fa_lineage.deliver(root, lineage, succ, "handover", fa_lineage.handover_text(from_sid[:8], fa_lineage.arm_command(succ)))`; print `fa-takeover: driver handed over {from_sid[:8]} -> {succ[:8]}; handover notice in its inbox.` return 0.
- [ ] Parser: `h = sub.add_parser("handover", help="hand the driver role to a successor session (records it in the lineage journal; 0.82.0)")`; `h.add_argument("successor", help="successor session id or a unique prefix")`; `h.add_argument("--from", default=None, help="the handing-over session (default: $CLAUDE_CODE_SESSION_ID)")`; `h.set_defaults(func=cmd_handover)`.
- [ ] Module docstring subcommand list (lines 4–7): add `handover SUCCESSOR [--from SID]`.
- [ ] Run new tests → GREEN; run `bin/fa-takeover --help` as a subprocess and assert "handover" appears (receipt in reply, not grep).
- [ ] Commit by path: `git add bin/fa_lineage.py bin/fa-takeover tests/test_fa_takeover_handover.md docs/superpowers/plans/2026-12-12-fa-takeover-handover.md` + commit `feat(handover): fa-takeover handover <successor> hands the driver role back via the journal (0.82.0)` with both trailers.

## Task 4 — hooks/superseded-notice.py: handed-over text + recovery hint

**Files:** Modify: `hooks/superseded-notice.py`

- [ ] In `journal_standdown` launch branch (line ~329): if `ev.get("route") == "handover"`, text = `⚠️ free-agents: the user handed the driver role to {succ8} (fa-takeover handover) — this session ({sid8}) is stood down. Keep your inbox watcher armed: {arm}` (same `_mark` once-per-move semantics).
- [ ] In `classify_turn` true-recovery branch: when `succ` exists, append ` To hand the driver role straight back to {succ[:8]}, run: fa-takeover handover {succ[:8]}` to the notice text.
- [ ] Run `pytest tests/test_fa_takeover_handover.py tests/test_lineage_standdown.py tests/test_superseded_notice.py -q` → GREEN. Commit by path: `feat(handover): hook texts name the handover route and the command`.

## Task 5 — mutation checks + related suites + independent review (milestone M1)

- [ ] Mutations (each must turn the named test RED, then restore): M-a comment out the `append` in cmd_handover → test 1 RED; M-b deliver skip without `"handover"` → test 2 RED (Popen recorded); M-c remove the parser subcommand → test 9 RED; M-d drop the `route=="handover"` branch in the hook → test 7 RED. Receipts: pytest output lines quoted.
- [ ] Related suites: `pytest tests/test_lineage_inbox.py tests/test_fa_lineage.py tests/test_fa_takeover_cli.py tests/test_takeover_gate.py tests/test_lineage_watch.py -q` → all pass.
- [ ] Independent dispatch (standing rule 5 + milestone-QC playbook): `python3 bin/free-agent-tool.py` with task JSON on stdin — `{"prompt": "Adversarially review this diff…", "files": [<changed files>], "role": "validator", "avoid_family": "mistral"}`; check EVERY finding against the real code (reviewers hallucinate file names); fix real ones, record verdicts in the handoff.
- [ ] Full gate (rtc-ship.json test_cmd, verbatim): `~/.local/bin/pytest -q tests -p no:cacheprovider -n 12 -m 'not load_sensitive' --timeout=900 --timeout-method=thread` → receipt: passed/failed counts + EXIT.
- [ ] Commit hook task if not yet committed; record M1 in the handoff doc (same commit or next).

## Task 6 — docs, version 0.82.0, ship loop, dogfood, waypoint (milestone M3)

- [ ] README bullet next to the takeback line (~328): `fa-takeover handover <sid>` hands the driver role to a successor (journal-recorded; the stood-down session is told on its next hook turn).
- [ ] Bump 0.82.0 in ALL surfaces: `VERSION`, `.claude-plugin/plugin.json`, `portable/.claude-plugin/plugin.json`, `CHANGELOG.md` (`## [0.82.0] — 2026-12-12 — fa-takeover handover…` with Added entry), `docs/ROADMAP.md` current-version line. Verify: `grep -rn "0.82.0"` surfaces + `python3 -c json.load` on both plugin.jsons + `git diff --check`.
- [ ] Commit by path: `chore(0.82.0): changelog + version surfaces`. Then `git push origin main`.
- [ ] Tag: `git tag v0.82.0` (tag_gate: tagged commit surfaces == v0.82.0), push tag. Tag-visibility receipt: run get-haiggoh plan OR run-to-completion's `hooks/check-tag-visibility.py <repo-url> 0.82.0` (resolve from the installed rtc plugin cache by newest glob) — must report the new version; re-check once after ~60 s if it reads stale (propagation window).
- [ ] Release: `gh release create v0.82.0 --title "…" --notes <CHANGELOG 0.82.0 section verbatim, no 🤖 trailer>`; assets: rtc-ship normally builds `dist/free-agents-*.tar.gz` via scripts/package-release.sh — run the ship's asset step (or `bash scripts/package-release.sh` if that is the documented path) so the release has the tarball + installer.
- [ ] Plugin refresh: `claude plugin update free-agents` (or get-haiggoh); confirm installed copy is 0.82.0 via newest cache glob.
- [ ] Dogfood the INSTALLED copy (never the live root): `FA_TAKEOVER_DIR=$(mktemp -d)` synthetic journal (wall+launch via fa_lineage), run installed `fa-takeover --help` (shows handover) and installed `fa-takeover handover <succ8> --from <src>` → assert driver moved + inbox file written in the temp root. Receipts quoted.
- [ ] `waypoints.py done fa-takeover-handback --evidence "fa 0.82.0: bin/fa-takeover handover subcommand (commit <sha>), tests tests/test_fa_takeover_handover.py N/N, tag v0.82.0, installed 0.82.0 dogfooded"`.
- [ ] Handoff: append milestone/ship receipts to `## Takeover reconciliation` (nonce 6fb8b13eabfa5113), commit handoff? (handoff lives outside the repo — update it, no commit needed) — record shipping depth = full loop per authority matrix.
- [ ] Closing step: `lasting-plans complete "docs/superpowers/plans/2026-12-12-fa-takeover-handover.md"` and set Status: completed.

## 🚫 Do-not list (inversion pass)

- DON'T hand-edit `~/.claude/plugins/cache/...` or installed_plugins.json → edit the repo, bump, `claude plugin update`. DETECT: installed version == tag after refresh. AT: task 6.
- DON'T run `handover` (or the hook) against the LIVE takeover root in tests/dogfood → tmp `FA_TAKEOVER_DIR` only. DETECT: every test plants tmp roots; dogfood uses mktemp. AT: tasks 1, 6.
- DON'T `git add -A` → stage by path, `git diff --cached --stat` before each commit. DETECT: staged-path list in receipt. AT: tasks 3, 5, 6.
- DON'T force-push or move tag v0.82.0 after it is pushed → fix forward as 0.82.1. DETECT: tag_gate + `git ls-remote --tags` before any tag op. AT: task 6.
- DON'T weaken a test to get green → mutation M-a…M-d must go RED. DETECT: mutation receipts. AT: task 5.
- DON'T skip the full gate before shipping → rtc test_cmd receipt. DETECT: gate log result line quoted. AT: task 5/6.
- DON'T touch ports 4141–4190/8000–8010 or `remote-session.sh --stop`. AT: whole session.
- Plan-level false success: "tests green, feature inert" — ruled out by test 1 asserting `fl.driver(evs)==SUCC` on the real fold plus the temp-root dogfood in task 6.

## Playbooks applied

- `~/.claude/plans/_PLAYBOOKS/Playbook-milestone-qc-offload-test-proof.md` (mandatory): out-of-family validator dispatch at M1/M2 (task 5), every proposed mutation RED (task 5), delivery-shaped receipts (tasks 1–6).
- Skipped: launchd/automation playbooks — no new durable automation is added (the existing lineage hook only gains a text branch); the armed inbox watcher is a transient run_in_background watcher, exempt per the measure-twice rule.
