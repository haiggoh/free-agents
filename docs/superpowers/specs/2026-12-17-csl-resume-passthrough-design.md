# csl: resume an existing session on a free model (and other claude flags)

Status: draft for approval · 2026-12-17 · brainstorm source: `~/.claude/plans/csl-pass-resume-and-more-args.md`

## Intent

Let `csl` (and its PATH links `free-agent` / `free-agents`, plus `remote-session.sh` and
`local-session.sh`) launch a free session that **continues an existing conversation**, using
claude's own `--resume` / `--continue` / `--fork-session`. Main use: a free session has to be
restarted to pick up a change (a new plugin version, config, hook) and should come back as the
same conversation, on the same model, without retyping the context. Secondary use: resuming a
paid session onto a free model by hand.

Alongside, forward a short set of other claude flags that make sense when launching a free
session.

## Goals

1. **Direct launch** takes claude flags: `csl <alias> [effort] --resume <id>`,
   `csl remote <alias> --resume <id>`, and the same on `remote-session.sh` / `local-session.sh` /
   `launch-claude-agent.sh`.
2. **Menu launch** takes them too: `csl --resume <id>` (or `--continue`, either with
   `--fork-session`) first asks "Relaunch on <model> @ <effort>?" for the model and effort the
   session **last ran on**; the user can accept, pick another model (list preselected), or cancel.
   The flags apply to exactly the one launch; after that session exits the picker is back to normal.
3. Forwarded flags (the set): `-r/--resume [id]`, `-c/--continue`, `--fork-session`,
   `--session-id <uuid>`, `-n/--name <name>`, `--add-dir <dirs…>`, `-w/--worktree [name]`,
   `--from-pr [value]`, `--agent <agent>`, `-d/--debug [filter]`, `--verbose`.

## Non-goals

- No session list of our own: `--resume` with no id hands over to claude's built-in picker after
  the model is chosen (no preselection possible in that case — nothing is known yet).
- No `--bg`, `--remote-control`, `--teleport`: they route through Anthropic's cloud, which a free
  session is not.
- No automatic "restart me" command from inside a running session (could come later; out of scope).

## Anti-goals (would be a failure even if it "works")

- A forwarded flag **silently overriding what the launcher sets** — `--model` (the spoof name the
  free lane depends on), `--settings`, `--permission-mode`, `--tools`, `--system-prompt`,
  `--strict-mcp-config`, `--mcp-config`, `--plugin-dir`. These are refused with a message, never
  passed and never dropped silently.
- A preselection that **guesses wrong silently**. If the model can't be determined unambiguously,
  say so in the banner and preselect nothing.
- `csl --resume` launching straight into a session without showing which model it will use.

## Constraints (from the code, 2026-12-17)

- **Remote already forwards**: `bin/remote-session.sh:2101–2107` collects everything after the
  alias (or after `--`) into `PASSTHRU`, appended to `claude_cmd` at :3154. Read, not yet tested.
- **Local drops them**: `bin/launch-claude-agent.sh:136–137` reads only `$1` alias / `$2` effort;
  later args are ignored with no error. `bin/local-session.sh:278` forwards only alias + effort.
  The final call is `la_memguard_claude … "${CLAUDE_EXTRA_ARGS[@]}"` at :1050.
- **csl rejects unknown flags** before routing (`bin/csl:158`, "unrecognised option").
- **The picker's single launch seam** is `command_for(req)` in `bin/session_picker.py:572`
  (local → `csl --picker-launch <alias> <effort>`; remote → `remote-session.sh [--csl-owner …] <alias> …`).
- **Resume is folder-scoped**: claude finds a session id only under the current folder's project
  dir (`~/.claude/projects/<cwd-slug>/<id>.jsonl`). A miss gives "No conversation found".
- **Identity marker**: free sessions write `FREE_AGENTS_SESSION_IDENTITY_V1|{json}` in a system
  record (hooks/transcript-identity.py; parser `fa_transcript.identity_marker`). Fields include
  `session_kind` (local|free_api|cloud), `actual_model_id`, `effort`, `provider_display`.
  - local: `actual_model_id` **is** the launcher alias.
  - remote: `actual_model_id` is the provider model id (`mistral-large-4-1t-a52b`), **not** the
    alias (`nvidia-mistral-large4`) — overwritten at `bin/la-session-identity.sh:261`.
  - a session resumed on another model gets a later transition marker, so "last model" = the
    **last** marker, while `identity_marker()` returns the first.
- Paid sessions have no marker (they never ran through a free launcher).

## Approaches considered

- **A. Flags in both modes + resume-aware Home picker** — *chosen.* Smallest change covering
  both asks; reuses claude's own resume list.
- B. A separate `csl resume` command with our own session list — duplicates claude's picker.
- C. Direct launch only; bare `csl --resume` errors with "needs an alias" — drops the menu case
  the user asked for.

## Design

### 1. One flag gate, shared by every route

A small helper (shell, sourced — e.g. `bin/fa-claude-flags.sh`) that every entry point calls on
its trailing args:
- **refuses** the launcher-owned flags listed under Anti-goals (exit 2, names the flag and why);
- passes **everything else** through unchanged (denylist, not allowlist, so new claude flags work
  without a release — the Goals list is what we document and test, not a filter);
- detects resume intent (`-r/--resume`, `-c/--continue`, `--from-pr`) for the checks below.

It lives at the choke point: `launch-claude-agent.sh` and `remote-session.sh` both run it, so
direct calls to them are covered, not just csl.

### 2. Direct launch

- `launch-claude-agent.sh <alias> [effort] [claude flags…]` and `… -- [claude flags…]`: args
  after the alias (and the optional effort) are claude flags, appended to `CLAUDE_EXTRA_ARGS`.
  The effort positional is recognised only when it is exactly one of `low|medium|high|xhigh|max`
  (the launcher's documented set); anything else, including any `-`-prefixed word, starts the
  claude flags. So `csl op --resume x` works.
- `local-session.sh` forwards its trailing args to the launcher.
- `csl <alias> …` already execs the launcher with `"$@"` — works once the launcher accepts them.
- `remote-session.sh`: keep the existing passthrough; add the flag gate.

### 3. Menu launch (`csl` with flags and no alias)

- csl's leading-flag loop accepts the forwarded set (instead of "unrecognised option") when no
  alias/subcommand follows, collects them, and hands them to the picker via one env var
  (`CSL_CLAUDE_ARGS`, NUL- or JSON-encoded so ids/names with spaces survive).
- **Pre-check before the picker opens** (when an id is given): the transcript must exist under
  the current folder's project dir; if not, say so and exit 2 without opening the menu (the
  common slip is running csl from the wrong folder — name the folder that was searched).
  `--continue`: resolve the newest transcript in the current folder the same way, for the banner
  and preselection.
- **Preselection** from the session's **last** identity marker:
  - add a `model_alias` field to the marker (`la-session-identity.sh`, additive, schema stays V1)
    — from now on the alias is recorded directly for both lanes;
  - older remote markers: look up (`provider`, `actual_model_id`) in the remote catalog; exactly
    one match → preselect it, otherwise none;
  - no marker (a paid session, or never-free) → no preselection, banner says "was a paid session".
  - lane: `session_kind` picks the Local or Remote screen; effort: the marker's `effort`.
- **Locating the transcript** (designer's call): don't re-derive claude's folder slug — it is
  `$PWD` with every non-alphanumeric character replaced by `-` (observed:
  `~/.claude/projects/-Users-<user>-ClaudeWorkspace-free-agents/`), but rather than depend on that,
  look for `~/.claude/projects/*/<id>.jsonl` and accept it only if its records' `cwd` equals
  `$PWD`; a hit under another folder produces the "run csl from <that folder>" message.
- **First screen = a confirm question** (user's choice, 2026-12-17), in the house confirm idiom
  (question first at full emphasis, selectable choices, Escape = Cancel):
  `↻ Resume "<title>" · last ran on <display> @ <effort>` →
  `▸ Relaunch on <display> @ <effort>` (Enter, default) · `Pick another model…` · `Cancel`.
  Relaunch launches at once with the preselected model/effort; Pick another opens that lane's
  model list with the cursor on it and the banner on top (b → Home, the resume still applies);
  Cancel exits csl with nothing launched.
  - **The last model is a hint, never a requirement** (user, 2026-12-17). Resuming must never
    fail because the session's last model can't be launched from csl. Cases, all non-fatal:
    - paid session (Opus, Sonnet, …: no free marker; name it from the last assistant record's
      `message.model`, e.g. `claude-opus-5-5` — verified on a paid transcript 2026-12-17. Only
      when there is NO free marker: free sessions write their spoof id (`claude-*`) into that
      same field, so the marker, not `message.model`, decides paid vs free),
    - a free model that is no longer launchable here (retired from the catalog, not on disk,
      no API key, excluded in prefs, unknown alias),
    - an ambiguous old remote marker, or `--resume` with no id (nothing known yet).
    In every case, skip the Relaunch choice and show the question as
    `↻ Resume "<title>" · last ran on <name> — not available in csl` with
    `▸ Pick a model…` (default) · `Cancel`. Pick opens the last session's lane list (Remote for
    a paid session, which has no free lane) with no preselection, or Home when the lane is
    unknown. The session then continues on whichever free model is picked.
  - "Launchable" is checked with the same availability data the picker already shows (on-disk ●,
    key ✓, not excluded), not by a separate probe, so the question and the list can't disagree.
- **Banner** (on the model list / Home): `Resuming <title or first prompt> · last ran on <display> @ <effort>`
  (or the reason there is no preselection). Title (designer's call): the transcript's last
  `customTitle`/summary record if present, else the first genuine user prompt, read with a
  bounded scan (first ~200 records) and truncated to one line; failure to find one shows the id.
- `command_for()` appends the args to whichever launch the user picks (local via
  `csl --picker-launch <alias> <effort> <args…>`, remote after the alias), **once**: the env var
  is cleared after the first launch so a later pick from the same picker is a normal new session.

### 4. Help and docs

`--help` of csl, remote-session.sh, local-session.sh and launch-claude-agent.sh list the forwarded
set and the refused set. README section updated (readme-drift check must stay green).

## Testing (builder fills in detail)

- Flag gate: each refused flag exits 2 with its name; an unknown-to-us flag passes through.
- Local launcher: `--dry-run <alias> --resume X` shows the flags in the would-run command; effort
  positional vs a flag directly after the alias.
- csl menu: `CSL_CLAUDE_ARGS` reaches `command_for()` for both lanes and is gone after one launch
  (picker model tests, no real launch).
- Preselection: fixture transcripts — local marker, new remote marker with `model_alias`, old
  remote marker (unique and ambiguous catalog match), two markers (last wins), no marker.
- Wrong-folder id → exit 2 before any UI.
- Unavailable last model never errors: paid transcript (Opus/Sonnet), retired remote alias,
  not-on-disk local alias, keyless provider → question shows "not available in csl", Pick
  opens the right lane list, and a pick launches with the resume flags.
- **One real dogfood**: restart a live free session with `csl --resume <id>` and confirm the
  conversation continues on the preselected model.

## Open risk (to check early, before building the menu part)

- **Resuming a paid session on a free model** replays Anthropic-signed thinking blocks to a
  non-Anthropic model behind the proxy. It may be rejected or need stripping. A quick manual test
  (`csl remote <alias> --resume <paid-id>`) decides whether the secondary use works as-is or
  needs a proxy-side fix; the primary use (free → free restart) is unaffected either way.

## Calls made by the designer (check these)

- Denylist rather than allowlist for forwarded flags.
- `model_alias` added to the marker, schema version unchanged (additive field).
- Resume flags apply to exactly one launch from the menu.
- Wrong-folder id fails before the menu opens rather than inside claude.
- Transcript located by id + `cwd` match, not by re-deriving claude's folder slug.
- Banner title: last `customTitle`/summary, else first user prompt, bounded scan.
- Last model not launchable (paid, retired, missing, keyless, unknown) → the question offers
  only "Pick a model…" / Cancel; a paid session lands on the Remote list.

## Left to the builder

Helper file name and encoding of `CSL_CLAUDE_ARGS`; where the banner sits on Home; test file
layout; the exact catalog lookup call for old remote markers.

Builder check: run 2026-12-17 on a free dispatch (Gemini 3.8 Flash). Four questions: slug
derivation, title source and effort set were settled above as designer's calls; the
Home-vs-list question went to the user (→ confirm question first).
