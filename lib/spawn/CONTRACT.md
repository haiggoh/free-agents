# Kit contract — `spawn`, `pretrust`, `tls`, and `door-kit` named kits

Frozen 2026-12-12 for plan `~/.claude/plans/2026-12-12-native-surface-spawning-PLAN.md` (design: `…-design.md`).
Source of truth: run-to-completion `lib/<kit>/`. Consumers vendor with `door-kit vendor --kit <kit> <repo>` and never edit the copy.

## 1. `lib/spawn/spawn.sh` (POSIX sh, bash 3.2 compatible)

### `spawn.sh detect`
Prints exactly one word and exits 0:
1. `desktop` — `CLAUDE_CODE_ENTRYPOINT` starts with `claude-desktop`
2. `herdr` — `HC_TERMINAL_ID` set AND `$SPAWN_HC_BIN get` (default `hc`) confirms that id (a stale id is not herdr)
3. `terminal` — `TERM_PROGRAM=Apple_Terminal`, or stdin/stdout is a tty
4. `none` — otherwise

### `spawn.sh open`
```
spawn.sh open --surface auto|terminal|herdr|desktop --cwd DIR --title TEXT
              [--prompt-file FILE] [--model ID] [--unattended] [--space NAME]
              [--desktop-action start_session|set_session_model] -- ARGV...
```
- `auto` = the `detect` result, EXCEPT (2026-12-20, user rule "Herdr whenever it is installed"): a `terminal` or `none` result becomes `herdr` when Herdr is usable — `hc` found (`SPAWN_HC_BIN`, else PATH, else `$HOME/.local/bin/hc`) AND `hc server status` answers within 5 s. A `desktop` result stays `desktop` (the caller owns the in-place / draft rung). The preferred rung prints NO `FELL_BACK`; Herdr not installed → `terminal`, silently (the right behaviour on machines without Herdr); installed but the server does not answer → `FELL_BACK herdr terminal unreachable`, then `terminal`.
- `herdr` needs NO parent terminal id (probe P-H: `hc run --no-parent` opens a tab with none, also under a launchd-like `env -i`). A live `HC_TERMINAL_ID` only lends its `herdr.space`; otherwise the space is `default`. `--space NAME` (herdr surface only; ignored elsewhere) overrides both: the tab goes to space NAME. An empty value, or one starting with `-`, is refused with exit 2. An explicit `--surface herdr` without `hc` → `FELL_BACK herdr terminal hc-not-installed`; with a down server → `FELL_BACK herdr terminal unreachable`. (Replaces `no-terminal-id` / `stale-terminal-id`.)
- Terminal opens in the parent's OWN app (2026-12-14 addendum): `TERM_PROGRAM=Apple_Terminal` → Terminal.app via osascript `do script`; `iTerm.app` → iTerm2 via osascript `create window with default profile` + `write text`; `WezTerm`/`wezterm` → `wezterm cli spawn --cwd <realpath> -- /bin/zsh -lic <inner>` (pane id printed as the `SPAWNED terminal <id>`); any other `TERM_PROGRAM` (or none) → `FELL_BACK terminal Terminal.app TERM_PROGRAM-<x>-not-scriptable` line + notice, then the Terminal.app path. Final line keeps the `SPAWNED terminal <id>` shape either way.
- `--cwd` is resolved to its real path first (`/tmp/x` → `/private/tmp/x`); a missing dir → `FAILED cwd-missing <dir>`.
- Pre-trust: `pretrust.py <realpath>` runs before any open.
  - python3 cannot run it: `--unattended` → `FAILED pretrust python-unavailable`; attended → `FELL_BACK pretrust none python-unavailable`, then continue.
  - it exits 3 or 4: `--unattended` → `FAILED pretrust not-possible|write-failed`; attended → `FELL_BACK pretrust none not-possible|write-failed`, then continue (a person is there to answer the trust dialog).
  - it exits 2: `FAILED pretrust usage` (a kit bug — never continue).
- `--model ID`: terminal/herdr append `--model ID` to ARGV unless ARGV already contains `--model`; desktop reports it as `pick=<ID>`.
- Prompt delivery: terminal/herdr append the prompt file's contents as the first positional prompt after ARGV; desktop puts it in `q` (> 262,144 chars → `FAILED prompt too long for desktop link`).
- Desktop and ARGV: the link carries no CLI flags. ARGV is ignored for desktop; each dropped flag is named in the notice (`dropped=<flags>` appended to the final line).
- **Which Desktop result:** `--desktop-action <tool>` → `DESKTOP_ACTION {"tool":"<tool>","args":{…}}` (only meaningful when the caller is an agent turn inside Desktop; attended). Without `--desktop-action` → the `claude://code/new` draft. `--unattended` does not change this: an unattended caller may open the draft, but **the kit never waits** — the caller owns any "draft, then window" timeout and its own `FELL_BACK desktop terminal draft-not-sent` line (free-agents `fa-takeover`, design §12), then calls `spawn.sh open --surface terminal|herdr`.
- No GUI login session (`launchctl managername` ≠ `Aqua`) → `FAILED no GUI session` (exit 1, nothing opened, no second attempt).

**Stdout = zero or more `FELL_BACK` lines, then exactly one final line:**

| final line | exit | meaning |
|---|---|---|
| `SPAWNED terminal <window-id>` | 0 | `osascript … do script` returned a non-empty window id |
| `SPAWNED herdr <tab-id>` | 0 | `hc run --label herdr.space/tab --no-parent …` exit 0 and printed a tab id |
| `SPAWNED desktop draft [pick=<model>]` | 0 | `open 'claude://code/new?q=…&folder=…'` exit 0 — a DRAFT the user must send, never a started session; `pick=` names what the link cannot carry |
| `DESKTOP_ACTION <json>` | 0 | caller is an agent turn inside Desktop and asked for `--surface desktop`: `{"tool":"start_session"\|"set_session_model","args":{…}}` for the agent to run (attended only) |
| `FAILED <reason>` | 1 | nothing opened |
| (usage error on stderr) | 2 | bad flags; nothing run |

`FELL_BACK <from> <to> <reason>` precedes the final line whenever a surface or step was substituted by the kit (e.g. `FELL_BACK herdr terminal unreachable`, `FELL_BACK pretrust none write-failed`). Every fallback also produces a user notice unless `SPAWN_NOTIFY=0`.

### Environment
| var | effect |
|---|---|
| `SPAWN_SINK=<file>` | test fence: append one JSON line `{"surface","argv","cwd","title","command"}` (`command` = the exact string handed to osascript / hc / open), open nothing, print `SPAWNED <surface> sink` (desktop: `SPAWNED desktop draft sink …` with the same `pick=`/`dropped=` fields) and exit 0. `FELL_BACK` lines and `FAILED` outcomes are produced exactly as without the sink. |
| `SPAWN_HC_BIN` | Herdr CLI path; set but not executable → abort naming it (exit 2) |
| `SPAWN_NOTIFY` | `0` disables the user notice |
| `CLAUDE_CODE_ENTRYPOINT`, `HC_TERMINAL_ID`, `TERM_PROGRAM` | read by `detect` |

Launchers translate their own fences: `FA_NOTIFY_SINK` (free-agents) and `LCS_TEST_DRIVER` (rtc) are exported as `SPAWN_SINK` before calling the kit.

## 2. `lib/spawn/pretrust.py`
`pretrust.py DIR [--config PATH] [--dry-run] [--json]` — writes only `projects[<realpath DIR>].hasTrustDialogAccepted = true` in `$CLAUDE_CONFIG_DIR/.claude.json` (default `~/.claude.json`), then re-reads to verify. Exit 0 trusted (already or now, verified) · 2 usage · 3 not possible (home folder, not a directory) · 4 write failed or did not hold. `--dry-run` writes nothing (a test asserts the file bytes are unchanged). Body = the union of the guards in free-agents `bin/fa_pre_trust.py` and run-to-completion `bin/claude_pre_trust.py` (the two copies have already drifted).

## 3. `lib/spawn/labels.json`
Shared UI wording, read by csl, NiceGUI csl and motion-pipeline (never re-typed). `{key}` is the
consumer's own shortcut (csl's free letters differ per screen, 2026-12-13); `surface_line` is the
info-only form used until the broker exists:
```json
{"surface_line": "Opens in: {current}",
 "surface_toggle": "Opens in: {current}  ·  {key} = switch Terminal/Herdr ⇄ Claude Desktop",
 "needs_broker": "Claude Desktop needs the free-agents broker entry (plan v2 Increment 2) — not set up yet",
 "model_names_toggle": "Model names: {current}  ·  {key} = switch real ⇄ spoofed (Claude-compatible)"}
```

## 4. `lib/tls/tls_trust.py`
`inject() -> bool`: injects `truststore` into `ssl` when importable and returns True; returns False when not importable; never raises; idempotent. CLI: `--help`, `--check` → prints `truststore: active|unavailable`. Python consumers load it by path with a unique module name:
`importlib.util.spec_from_file_location("<repo>_vendored_tls", Path(__file__).resolve().parent / "<rel>/lib/tls/tls_trust.py")`.

## 5. `door-kit` named kits
- `door-kit vendor [--kit NAME] <repo>` → copies `lib/NAME/*` to `<repo>/lib/NAME/`, writes `<repo>/lib/NAME/door-kit.json` = `{"source":"run-to-completion","kit":NAME,"kit_version":"<rtc version>","sha256":{"<path>":"<sha256>"}}` (the existing `sha256` key is kept so manifests already vendored by check-code and cost-tracker stay valid; `kit` absent = `door`). `--kit` defaults to `door` (unchanged behaviour).
- `door-kit check [--kit NAME] [--against RTC_ROOT] <repo>` → 0 clean · 1 edited/missing (named) · 2 no manifest · 3 stale vs `RTC_ROOT/lib/NAME/` (named) · 4 `--against` source unavailable (path named). Release gates fail on 1–4.
