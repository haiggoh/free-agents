# Takeover lineage: one driver per lineage, premature-wall hold, delta delivery

Date 2026-12-07. Repos: free-agents (main part), cost-tracker (Part F). Status: design, approved
in conversation 2026-12-07 (session bra0002h-73); not yet planned.

## 1. Intent — why

On the JoyIA gateway, when two or more sessions share one key a few dollars below the $40 cap, the
gateway kills ONE of them early. Its refusal reads `Budget has been exceeded! Key=… Current cost:
40.0, Max budget: 40.0` although real spend is lower (e.g. ~$37) — the figure behaves like a
prediction, not a snapshot. The other session keeps working until the REAL wall.

Consequences today:
- **Takeovers double-drive.** The prematurely killed session A gets a free successor S1. A
  background task in A then re-wakes A (a regular culprit), A works a few minutes on the same key,
  walls again, and the capture mints a NEW package and launches S2 — S1 is still running. Code
  path: `bin/budget-wall-capture.py:527` claims per `session_id + wall line`, so every wall of one
  session is a fresh claim; `mark_superseded` (line 575) retires the old PACKAGE but nothing stops
  its live successor.
- **0.74.5 and the planned 0.74.6 contradict.** 0.74.5 (`hooks/superseded-notice.py`) tells a
  revived A it is superseded; the 0.74.6 plan
  (`~/.claude/plans/2026-12-07-fa-0.74.6-takeover-successor-standdown-plan.md`) tells S1 to stand
  down when A recovers. On the same revival both sides would back off. They are in fact for two
  DIFFERENT revival kinds (§4.1).
- **cost-tracker trusts every refusal.** It documents `Current cost` as a LOWER bound
  (`bin/cost-tracker:1827`) and shows the newest refusal per key as "the cap verdict"
  (`refusals_on`, line 382). A premature refusal shows a key as walled while another session still
  spends on it, and skews `calibrate --learn-gap` on a day where it is the only refusal.

User's goal (their words, condensed): never let several free successors each assume they are the
sole successor and drive the same branch uncoordinated; all successors must know about each other;
the most recent one usually holds the most information; don't clutter redundant sessions, but
don't hold back so cautiously that the takeover never happens.

## 2. Goals, non-goals, anti-goals

Goals
1. At most ONE driver per lineage at any time, enforced at the launch choke point.
2. Every session in a lineage can see who spawned whom, who is alive, who drives.
3. A premature wall with clear evidence the key is still serving does not launch a successor that
   will be superseded minutes later.
4. When a live successor already holds context, later work from the source reaches it as a DELTA
   instead of a new session — when it fits and is acknowledged.
5. A takeover can be delayed but never lost: every path ends in a launch, a delivered delta, or a
   confirmed true recovery.
6. cost-tracker distinguishes premature refusals from the real wall.

Non-goals
- Predicting the gateway's kill. We react to it.
- Automatic killing or closing of any session. Notices stay warn-only (user decision 2026-12-06).
- Changing keyswitch's verdict logic (`consult_keyswitch`, swapped/stop/proceed) — it runs first
  and stays as is.

Anti-goals (a "working" result that would still be a failure)
- A hold or gate that can wait forever (the stuck takeover).
- Re-waking or encouraging the source on its OLD key before a reset — that burns the last ~$2
  faster and is never a remedy (user, 2026-12-07).
- Any guarantee that depends on a session voluntarily honoring a lock. Hooks only warn; the
  guarantee lives in the launcher.
- A hard dependency of free-agents on cost-tracker.

## 3. Constraints and verified facts

- Verified: cost-tracker ledger is `~/.claude/cost-ledger/<session-id>`, ONE line per session,
  rewritten on each statusline render: `<utc-date> <cumulative-usd> <baseline> [...] k=<last-4>`
  (writer `cost-tracker/bin/cost-ledger-capture.sh:90-128`). A rising cumulative = paid requests.
- Verified: native cross-session messaging is the `SendMessage` TOOL over `/tmp/cc-socks/<pid>.sock`,
  an undocumented protocol (memory `cross-session-messaging`). A script cannot use it; never write
  the sockets by hand. Absent in LOCAL free sessions.
- Verified: an idle session IS re-invoked when one of its `run_in_background` tasks exits — the
  very route that revives killed sessions today.
- Verified: a session's own key hint is readable in-process from `ANTHROPIC_AUTH_TOKEN` /
  `ANTHROPIC_API_KEY` (cost-tracker `key_identity.probe_claude_cli`, last 4 only — never more).
- Verified: the wall line carries `Key=<label> (sk-...xxxx)`; cost-tracker's regex
  (`bin/cost-tracker:97-101`) parses it.
- Verified: reset is 00:00 UTC with propagation lag; cost-tracker uses a 30-min stale-repeat window
  (`STALE_REPEAT_WINDOW_MIN`).
- Verified: successor liveness = any `~/.claude/sessions/*.json` with matching `sessionId` and a
  live pid > 0 (0.74.5 `_successor_status`).
- Assumed, verify in the plan's Phase 0: statusline renders continue while a session is busy
  mid-turn (if only between turns, the hold releases later — never wrongly).
- Assumed, verify in Phase 0: a `PostToolUse` hook's `additionalContext` reaches a free-lane
  session like it reaches a gateway session.
- Hooks fail open (exit 0, print nothing on error). Every hook output that must be ACTED on uses
  the context channel, never plain displayed stdout (rule `claude-code-hook-output`).

## 4. Design

### 4.0 Terms
- **Lineage**: a root source session and every successor descended from it (a successor of a
  successor stays in the root's lineage). Id = the root session id.
- **Driver**: the one session in the lineage that is expected to do the work right now. Derived
  from the journal (§4.3), never from process timing.
- **Delta**: what the source did since the package its live successor was built from.

### 4.1 Revival classification (in the revived session)
Extends `hooks/superseded-notice.py` (UserPromptSubmit; also fires on notification turns). When the
session has a wall on record and takes a new turn, compare:
- its own key hint now (in-process env, last 4) vs the `Key=` hint of its last wall line;
- the wall's UTC date + propagation window vs now.

| Kind | Rule | Effect |
|---|---|---|
| **short revival** | same key AND no reset since the wall | no successor yet (hold, §4.4): notice "wall imminent — checkpoint/commit now". Successor exists: 0.74.5 "SUPERSEDED" notice (kept), and its post-wall work becomes a delta (§4.5). Driver unchanged. |
| **true recovery** | new key OR a reset (+ lag) has passed | journal `recovered`; this session becomes driver; a held package is CANCELLED; a live successor gets the stand-down notice (§4.6). |

Reset rule: confirmed by the user 2026-12-07 ("true recovery = new key, OR a reset has passed
since the wall"). Unknown key hint (env unreadable) → treat as short revival (the conservative
side: no driver change), log it.

### 4.1a Manual resume (`/resume`, `claude --resume`) — user input 2026-12-07
A manual resume can land on the same or a different key, before or after the reset. §4.1 already
classifies it — the resumed process reads its OWN env key and the clock at its first turn — but
four ramifications need explicit handling:
1. **Identity may change.** A resume that forks (or any route giving the conversation a new session
   id) misses `.launched/<sid>`. Lineage lookup therefore keys on the WALL RECORD (its transcript
   `uuid` + timestamp, recorded in the journal's `wall` event), which a resumed/forked transcript
   carries verbatim — with session id only as the fast path. Phase 0 must verify what id and
   records a `--resume` and a `/resume` produce on CC 2.1.x.
2. **Every resumed session in a lineage checks whether it is the driver**, not only the source:
   a successor S1 that the user closed and later resumes, after S2 took over, gets the superseded
   notice too. One rule: at the first turn after a gap, a lineage member compares itself with the
   journal's driver and is told when it is not.
3. **A deliberate resume outranks the classifier.** A user may resume on the same key before the
   reset on purpose (a raised cap, a key topped up, an apiKeyHelper key the hook cannot read — the
   env probe is blind to apiKeyHelper, cost-tracker `cost_connection.py:263`). So the superseded
   notice names an explicit take-back command (`fa-takeover takeback <sid>`, or the user saying
   so in that session): it appends `recovered (manual)` to the journal, which drives the normal
   stand-down of the successor. Same mechanism, user-triggered — and the only path that changes
   the driver without a new key or a reset.
4. **Unknown key hint** (env unreadable, apiKeyHelper) → conservative: short revival, driver
   unchanged, and the notice says the key could not be read and names the take-back command.
Hold interaction: a resume during a hold follows §4.4 (true recovery cancels; short revival gets
the "wall imminent" notice). The resume-interrupted "take back control" offer (§5.2) simply leads
to one of these resumes.

### 4.2 Launch gate (the guarantee)
Single choke point: `bin/fa-takeover auto` (already "the single launch decision point") plus the
capture's claim. Changes:
- The `.seen` claim keys on wall (unchanged, dedupes one wall) but the LAUNCH decision keys on the
  lineage: refuse a launch while the lineage's current driver is a live successor.
- Driver is a live successor → no launch; deliver the delta (§4.5).
- Driver is the walled session itself (no successor yet, or it took back control after a true
  recovery) → launch, subject to the hold (§4.4).
- Driver is a successor whose process is gone (closed by the user, crashed) → launch.
- Every newly launched successor's handoff names its lineage (§4.3) so it never assumes it is
  the sole successor.

### 4.3 Lineage journal (information, never a lock)
`<takeover root>/lineage/<root-sid>.jsonl`, append-only, one JSON object per line, written with
O_APPEND single writes (< PIPE_BUF). Events: `wall` (sid, key hint, line, ts, refusal figure),
`held`, `released`, `cancelled`, `launch` (tk id, successor sid, route), `recovered` (sid, kind),
`standdown` (sid), `delta` (to sid, path, est tokens), `ack` (sid), `superseded` (sid, by).
- Driver = fold over events (last `launch`/`recovered`/`superseded` wins). One pure function, one
  implementation, unit-tested.
- Every handoff (new package AND delta) gets a **Lineage** section rendered from the journal:
  sessions, parents, alive/ended, current driver, a one-line history.
- Journal corruption (unparseable line) skips that line and logs; never blocks a launch.

### 4.4 Premature-wall hold
At capture, after keyswitch and the claim, before launch:
1. Build the package now (ready to go).
2. Snapshot: every OTHER ledger file with `k=` == the wall's key hint and today's UTC date →
   {sid: cumulative}. None found, or ledger dir absent → no evidence → launch immediately
   (today's behavior; cost-tracker stays optional).
3. Otherwise journal `held`, notice to the user "takeover held — premature wall suspected
   (key still serving another session); launches by HH:MM", and start a detached bounded
   watcher (transient: deadline-bounded, writes only under the takeover root, installs nothing).
4. Watcher polls every 30 s:
   - **release** when no snapshotted cumulative has risen for 2 min (real wall reached everyone),
     OR the hard cap — 10 min from the FIRST wall of this hold — passes. Launch the NEWEST
     package for the lineage.
   - a further wall of the same source during the hold → its package supersedes the held one;
     the cap keeps counting from the first wall (cannot be extended).
   - a true recovery (§4.1) → `cancelled`, no launch.
5. Backstop: if the watcher dies, any later capture run or free-agents SessionStart releases an
   overdue hold (`held` older than the cap with no `released`/`cancelled`).
Defaults 30 s / 2 min / 10 min are the designer's calls (user may tune); expose them as env
overrides that abort loudly when invalid.

### 4.5 Delta delivery to a live successor
When the gate refuses a launch because a live successor S drives:
1. Build the delta: the source's transcript since the package S was built from (reuse
   `fa_capture.build_package` budgeting).
2. **Fit test**: est. delta tokens ≤ S's route window minus S's current context estimate (its
   transcript), with a safety margin. Doesn't fit → launch S2 from a full package, journal
   `superseded` for S (S gets the superseded notice if ever woken). Measured, not preferred.
3. Fits → write `<root>/inbox/<S-sid>.md` + journal `delta`.
4. Wake routes:
   - S busy: a free-agents PostToolUse hook (extend an existing one; do not register a new one
     if any fits) sees the inbox file and injects it as additional context.
   - S idle/parked: before a successor goes idle or parks (stand-down), its instructions require
     arming `watch-until` on its inbox path (run_in_background); the file's appearance exits the
     watcher and the harness re-invokes S.
5. **Ack**: S's hook writes `ack` when it injects/reads the inbox. The capture-side watcher waits
   up to 5 min for `ack`; none → launch S2 + `superseded` for S. Delivery is proven by S's own
   write, never by the file write succeeding.

### 4.6 Stand-down (replaces the 0.74.6 plan's trigger)
Fires ONLY on a true recovery (§4.1). Notice to the successor: stand down, keep state committed,
do not drive the branch, arm the inbox watcher, and WAIT for instructions. If the recovered source
later walls again: gate → driver is the source → hold/launch; the parked successor is offered the
delta first (§4.5, fit + ack), else a fresh successor launches and the parked one is superseded.
This also covers the back-and-forth day (successor works → reset → user tells the source to take
back control → wall again → takeover again).

## 5. Part F — cost-tracker: premature refusals

- A refusal is **premature** when, later the same UTC day, a cumulative on the same key hint rose
  (any session). The last refusal of a day not followed by such spend is the real wall.
- `refusals_on` / the "cap verdict" in report, keys and statusline: a premature refusal is shown
  as such ("early refusal — key still serving"), never as "walled".
- `gateway_totals` / `calibrate --learn-gap`: exclude premature refusals from the per-day reference.
  A day with ONLY premature refusals has no reference (not $40).
- Correct the "LOWER bound" comment (`bin/cost-tracker:1827`): a refusal's `Current cost` can
  OVERSTATE spend under concurrency.
- Shared definition: free-agents §4.4 and cost-tracker both read the ledger format; each repo
  keeps its own small reader (no import across plugins) with a test pinning the line format.

### 5.1 Part F, continued — every cost-tracker consumer of a refusal (audit, 2026-12-07)
- `key_reconstruct.py` rule 1 ("a refusal quoting cost >= its Max budget CLOSES that key for the
  rest of the UTC day") misfires on exactly this case: the premature refusal QUOTES 40.0 >= 40.0,
  so the key is closed while another session is still billing it, and that later spend is
  mis-attributed or flagged as a violation. Rule 2 already knows premature kills exist but assumes
  they quote BELOW the cap. Fix: a refusal closes a key only if no later spend tagged with that
  key appears the same day; otherwise it is premature (anchor only, rule 3).
- `cap --learn` reads `Max budget` — unaffected (the cap figure is correct; only `Current cost`
  is a prediction). Keep, with a test proving a premature refusal still teaches the right cap.
- Statusline / `report` / `keys`: show "early refusal — key still serving <n> session(s)" rather
  than "walled"; the real-wall verdict appears only for a refusal with no later same-key spend.
- New, predictive: when >= 2 live sessions bill the same key and the key's ledger total is within
  the measured premature-kill margin of the cap, the statusline warns "concurrent sessions near
  cap — an early kill is likely; switch one session's key". The margin is MEASURED, not guessed:
  record at each premature refusal (ledger total on that key) vs (cap), and use the observed
  distribution (seed: user reports ~$2-3).
- Same reasoning for the CLAUDE.md "budget/429 misread" rule: a premature kill is not a key-wide
  block — other sessions on the key are still answering. The cost-tracker skill states it.

## 5.2 Part G — resume-interrupted (a third revival route)

`hooks/detect-interrupted.py` classifies a 422/429 budget death as `limit-kill` and the next
session's SessionStart notice says "proactively offer to pick up where it left off". For a session
that already has a takeover successor, that notice invites a NEW session to continue A's work while
S1 drives — the same double-drive, by a third route (after background-task revival and manual
resume). Changes (soft dependency on the lineage journal; absent -> today's behavior):
- A limit-killed session with a lineage entry: notice names the lineage and the driver ("taken
  over by S1 — alive, driving / parked / ended") and does NOT offer to pick up the work while S1
  drives; it offers to check S1 instead.
- Before a reset and on the same key: never suggest resuming the killed session (anti-goal: it
  burns the last dollars). `limit_constraint_stale` already knows the reset boundary.
- After a reset (or with a different default key): offer "take back control from S1" explicitly —
  the back-and-forth day of §4.6. Taking it back appends `recovered` to the journal, which makes
  S1's hook issue the stand-down notice: one mechanism, not a second protocol.
- A takeover SUCCESSOR that dies is a normal interrupted session; its notice names its lineage so
  the resumer does not assume it is the sole successor either.

### 5.3 Resume routes vs cost-tracker key attribution (verified 2026-12-07)
Probed with synthetic history rows through cost-tracker's own `collect("today")` (scratch test
outside the repo; existing suite tests/test_counter_streams.py + test_per_key_render.py +
test_ledger_key_hint.py: 63 passed). All five attribute correctly ($30 stays on the old key, only
new spend on the new key):
`claude --resume <id>` + key switch with the resumed process's first render at $0, at the
restored total, or already above it; a fresh session on a new key that `/resume`s an earlier
session of the other key in-app, restored first or with new spend in its first row.
Plan task: add these five as permanent regression tests (they are not in the suite today).
Assumed, Phase 0: the statusline payload after an in-app `/resume` carries the RESUMED session id.

### 5.4 resume-interrupted: never offer a session that was already picked up
Verified today: a live session is excluded (registry pid + start-time match), EXCEPT when its
transcript ends in a terminal API error — the kill outranks the registry (0.8.4, for budget-killed
pids that linger). The skill continues the work IN the current session; nothing records that.
Gaps and fixes:
1. **Resumed, but not yet replied.** `claude --resume` of a walled session leaves the transcript
   ending in the 422 until its first new reply, so the kill-outranks-registry rule offers a LIVE,
   resumed session. Discriminant: the registry entry's `startedAt` is AFTER the kill timestamp ->
   a resumed process, not a lingering corpse -> not a resume CANDIDATE, but FLAGGED (user,
   2026-12-07): one side-note line after the candidates — "<title> (<sid8>) was resumed at HH:MM
   but has done nothing since. You may want to look at it." Plain wording, phrased as a
   suggestion — never an order, and nothing that reads as permission to ignore it (user,
   2026-12-07). A
   side note, never a candidate, never a picker row, never outranks the actual suggestion; shown
   until the session produces a reply or its process ends.
2. **Resumed under a new id** (fork / in-app `/resume` semantics, Phase 0 verifies): the old
   transcript still ends in the error and its id is not live. Detect continuation by content: a
   newer transcript that carries the old transcript's last record uuid -> "continued in <sid>".
3. **Picked up BY resume-interrupted itself.** When the skill resumes X in session Y it records
   `X -> Y` (state file in resume-interrupted's own state dir). X is then suppressed in the notice
   AND the list, unless Y was itself interrupted — then Y is offered, labelled "continuing X"
   (the newest session carries the most context).
4. **Picked up by a takeover** (§5.2): the lineage journal is one more source of the same fact.
One reader, `picked_up_by(X)`, combines 1-4; every surface (notice, `recommended`, `--list`,
`tail`) asks it. Soft dependency on the journal; absent -> 1-3 still apply.

## 6. Approaches considered

| | Approach | Trade-off | Verdict |
|---|---|---|---|
| A | Classify in the revived session (own key vs wall key) | one choke point, both inputs in-process | **chosen** |
| B | Classify from cost-tracker ledger in both hooks | no new file, but hard cross-plugin dependency, ledger lags | rejected |
| C | Enforced driver lease per lineage | explicit ownership, but advisory under warn-only hooks, stale-lease handling, more states | rejected; its traceability kept as the journal (§4.3) |
| — | Launch-now only | no stall, but premature walls launch successors superseded minutes later | improved by the hold |
| — | Idle-time threshold → S2 | a guess; duplicates next to a driver between turns | rejected |
| — | Headless relay session calling SendMessage | 3rd session to pass one message; tool absent on local lanes | rejected |

User decisions (2026-12-07): hybrid A + gate + journal; never re-wake the source on its old key;
true recovery = new key OR reset; hold a premature-looking wall; prefer delta to a live S1 over S2.

## 7. Left to the builder
- File layout inside the takeover root beyond the paths named here; journal field names.
- Which existing PostToolUse hook to extend (or justify a new registration in the plan).
- Safety margin in the fit test; context estimate method for S.
- Exact notice wording (keep the 0.74.5 style: one notice per event, ASCII JSON, print before mark).
- Test matrix (must include: two concurrent same-key sessions with a premature wall; same-key
  revival then real wall → one successor; new-key recovery → stand-down; post-reset take-back;
  watcher killed → backstop release; ledger absent → launch-now; delta too big → S2; no ack → S2).
- Release sequencing across the two repos (cost-tracker Part F is independent).

## 8. Builder-check resolutions (2026-12-07)

Builder check: free dispatch, answered by Nemotron 3 Ultra 550B (Mistral Large 4 refused 402,
prompt over the provider's free token limit). Seven questions; none needed the user. Each is
marked **answered** (the code or conversation already says it) or **designer's call**.

1. **Lineage root id** — designer's call. A package's root = the root recorded for its source if
   the source is itself a successor in a lineage (it appears as `successor_session_id` in some
   `launch.json`, or matches a journal `launch` event), else the source's own session id. Stored
   in the manifest (`lineage_root`) at capture, so no later step re-derives it. Wall-record uuid
   (§4.1a) is the fallback lookup when ids changed.
2. **Hold watcher implementation** — designer's call. One small Python program
   (`bin/takeover-hold.py`) started as a detached process (`start_new_session=True`, stdio to the
   takeover root's log), deadline-bounded, writing only under the takeover root. Not launchd, not
   `at`: nothing installed. It is NOT the WatchPaths agent (`takeover_watch.py`), whose lifecycle
   stays unchanged. Backstop per §4.4 step 5.
3. **Package records its transcript position** — answered: the manifest already holds
   `source.line_count` (`bin/fa_capture.py:402-408`). Delta = source transcript records after it.
4. **Key hint and reset rule** — designer's call. Hint = last 4 characters of the token string,
   identical to cost-tracker's `hint_of` and to the gateway's `sk-...xxxx` refusal format; free-agents
   keeps its own few-line copy (no cross-plugin import) with a test pinning it against a real
   refusal line. Reset passed = now >= the first 00:00 UTC after the wall + 10 min propagation —
   the same default as resume-interrupted (`RESUME_INTERRUPTED_RESET_PROPAGATION_MIN`), so the two
   plugins agree on one boundary.
5. **Stand-down delivery** — answered, made explicit: a stand-down is delivered exactly like a
   delta — inbox file + the busy (PostToolUse context) / idle (successor's armed inbox watcher)
   routes of §4.5, plus the successor's UserPromptSubmit hook as before. Same ack and fallback.
6. **Ack watcher** — designer's call. The same `takeover-hold.py` in a second mode (`--await-ack
   <delta-id>`), one program for both waits; the backstop treats an overdue `delta` without `ack`
   like an overdue `held`. Multiple concurrent deltas: one watcher per delta id.
7. **Tunable names** — designer's call: `FA_HOLD_POLL_S` (30), `FA_HOLD_QUIET_S` (120),
   `FA_HOLD_CAP_S` (600), `FA_DELTA_ACK_S` (300). Invalid value -> abort loudly naming the variable.
