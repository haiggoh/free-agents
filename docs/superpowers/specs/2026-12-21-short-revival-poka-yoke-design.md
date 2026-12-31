# Short design: poka-yoke for the short-revival stand-down blind spot

Date: 2026-12-21 · Repo: free-agents · Branch: feat/short-revival-poka-yoke · Size: small change
Status: approach B+A picked in conversation; doc pending approval

## Intent and why

The short-revival branch of `hooks/superseded-notice.py` (`classify_turn`) mitigates the
"two drivers" hazard with a prose prohibition: "Do NOT tell the successor to stand down by
message — the lineage journal cannot see that." The user's standing design bar is poka-yoke:
software arranged so wrong actions are impossible or self-correcting, never dependent on the
reader remembering a limitation. The repo already has the mechanism for the sibling case
(full recovery: journal event + inbox delivery, `superseded-notice.py:344-354`); this change
reuses it for short revival and closes the messaging blind spot.

## Goals

- A stand-down asked by chat message can no longer silently take the successor off the
  driver role: the successor is armed (B) and the attempt is journaled (A).
- The short-revival prose shrinks to a status line plus the legal verb.
- The contradictory advice between the legacy path (line 117: "coordinate with it
  (SendMessage if it is alive)") and the journal path is unified.

## Non-goals

- No PreToolUse hard guard (option C) — deferred: content heuristics are leaky, and
  arming + journaling already close the harm.
- No change to the recovered branch or the wall handler's semantics: the `messaged` event
  is recorded for future use, not acted on yet.
- No csl switch: both mechanisms are additive notices/logging, not barriers (house rule:
  barriers ship with a csl-native switch — these are not barriers). Fail-open everywhere.

## Approaches considered

- **B: arm the recipient (PICKED)** — on short_revival, deliver an inbox note to the live
  driver through `fa_lineage.deliver`: source briefly revived, will wall again, keep
  driving; a stand-down is valid only via the lineage; a chat-message order is not a
  handover. Reuses the recovered branch's delivery machinery verbatim; rides the existing
  once-per-wall `.revival-classified` gate; fail-open like line 348.
- **A: journal the message (PICKED)** — new PostToolUse hook (matcher `SendMessage`)
  appending `{"kind": "messaged", "from", "to", "excerpt"}` when a lineage member messages
  another member. Makes "the journal cannot see that" false; later work (wall handler) can
  treat it as handover-intent.
- **C: PreToolUse guard** (deferred) — refuse driver-order-shaped SendMessages from a
  non-driver member. Strongest, leaky heuristics, most code.
- **Prose-only unification** (rejected as insufficient alone) — still relies on memory.

## Design

B — `hooks/superseded-notice.py` + `bin/fa_lineage.py`:
- `fa_lineage` gains a text helper, e.g. `source_revived_text(src8, why)`, in the style of
  `standdown_text` (line 356).
- In `classify_turn`'s short_revival branch, where the driver differs from this session and
  is alive: deliver the arming note to the driver (try/except fail-open), then print the
  shrunk status line: "successor <drv8> is driving; it has been armed against off-journal
  stand-down orders. To take the work back: fa-takeover takeback <sid8>."

A — new `hooks/lineage-message-log.py` + `hooks/hooks.json`:
- PostToolUse, matcher `SendMessage`. Reads `session_id`; resolves the takeover root via
  `fa_capture.default_root()`; `lineage_root_for` + `members`; if the sender is a member
  and the recipient resolves to a member (8-hex prefix match on the SendMessage `to`),
  append `{"kind": "messaged", "from": sid, "to": resolved, "excerpt": ≤80 chars}`.
- Fail-open: every error exits 0 silently (house pattern).
- Registered in `hooks.json` PostToolUse with the fa-door pattern; hooks.json validated as
  JSON after edit (json-no-comments rule).

Prose unification — `superseded-notice.py` legacy path (~line 117): "coordinate with it by
any channel; the driver role changes only through the journal (fa-takeover takeback /
handover) — a stand-down asked by chat message is not a handover."

## Left to the builder (plan)

- Tests: extend `tests/test_superseded_notice.py` (short_revival delivers the arming note;
  the prose no longer contains "Do NOT"); new `tests/test_lineage_message_log.py` — each
  new test seen RED before its fix (mutation-check); full suite parallel (`pytest -n auto`).
- Worktree bootstrap (venv) before the first test run; targeted reruns stay serial.
- Version bump everywhere it is stated + CHANGELOG entry; ship via the repo's rtc-ship
  loop; plan-airtight layer applies at ship time (hooks.json is live config for every
  session using the plugin).
- Do not touch the untracked `df84a1a4-…/` dir in the canonical checkout (stays behind,
  deliberately).
