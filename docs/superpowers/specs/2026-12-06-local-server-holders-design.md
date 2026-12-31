# Local model servers: declared lifetimes (holders) — design

Date: 2026-12-06 · Status: approved approach (A), design under review · Waypoint: `free-agents-evict-orphaned`

## Intent

Local model servers (oMLX, Rapid-MLX, vllm-mlx, mlx_lm on the model-server port range) must not
outlive the purpose they were started for. On 2026-12-06 five orphaned servers (:8000-8004, up to
5 days old, no client) held ~137 GB, 84 GB of it in swap, leaving 5.5 GB of disk;
`la-evict.sh --orphans` cleared them by hand. The user's rule: **cleanup is default behaviour, by
anticipation, not by hindsight.** Whoever starts (or reuses) a server declares at that moment how
long it needs it; the server is stopped gracefully when the last declared need ends. A server can
always be started again, so keeping one needs a reason we already know.

## Goals

- A full local session's server stops when that session exits.
- A stateless dispatch declares its need: **one-off** (default) or **for the rest of this run**.
  One-off ⇒ stopped right after the reply, if nobody else holds it.
- A deliberate keep (user's known reason) is explicit and expires.
- Mistakes are caught by a fallback, not by the main path.

## Non-goals

- No launchd/cron job shipped with free-agents (user, 2026-12-06). Fallbacks run at moments that
  already happen (server start, session start).
- No holder mechanism for the LiteLLM proxy band (see LiteLLM below).
- No change to la-evict's tier ladder or its emergency semantics.

## Anti-goals (failure even if it "works")

- Stopping a server a live session or an in-flight dispatch is using. Sharing is the reason
  hotswap reuses servers (weights are tens of GB); the design must keep sharing safe.
- Idle-sweeping a full session's server. A session left open and idle for 24 h is legitimate and
  must stay attached to its backend.
- A default that keeps servers resident when the caller declared nothing.

## Current state (recon, 2026-12-06, `origin/main` 8c8ef68c)

- `bin/local-llm-hotswap.sh` reuses a healthy matching server or starts a detached one, prints
  `SUCCESS_PORT=N`, writes `~/.claude/logs/local-agents-configs/server_<port>.meta` (`pid=`…).
  Reuse is only signalled by prose ("already healthy via … on port N", ~line 354).
- `bin/free-agent-tool.py` local lane calls hotswap and deliberately never stops the server
  (`_orphan_pids`, ~line 272: "Reported, never killed by the dispatcher").
- `launch-claude-agent-omlx.sh` and `launch-claude-agent-rapid-auto.sh` stop their server in an
  EXIT/INT/TERM/HUP trap. `launch-claude-agent.sh` (hotswap route, ~line 559) and
  `launch-local-auto-mode.sh` have no trap — their servers outlive the session.
- `bin/la-evict.sh` `attached_ports()` (~line 201) treats a port as attached only when a live
  `claude` process has `ANTHROPIC_BASE_URL` on it; dispatch/tournament/warming servers look orphaned.
- Other server-starting routes: `tournament-dispatch.py` (detaches), `librarian-dispatch.py`,
  `git-local-review`, `csl`, `lowkey` (call the primitives; lifecycle unverified).
- free-agents already ships `SessionStart` and `SessionEnd` hooks (`hooks/hooks.json`).

## Approaches considered

- **A. Holder list per server — chosen.** Every route that starts or reuses a server registers a
  holder with a declared lifetime; the server stops when the last holder releases. Intent is
  declared where the server is obtained; default is one-off, so forgetting errs toward freeing RAM.
- B. Batch brackets (`--open-batch` … `--close-batch`): explicit but a forgotten close is a leak.
- C. Time-limited leases renewed per dispatch: needs something to notice expiry ⇒ hindsight
  sweeping as the main mechanism, which the user rejected.

## Design (decided by the user unless marked "my call")

### Holder records

Each server keeps a holder list next to its existing `server_<port>.meta` (same directory, one
small file per holder so concurrent writers never rewrite each other — *my call*). A holder names:
kind, owner pid (+ process start time, since pids recycle), owning Claude session id when known,
created-at, and for `keep` an expiry and reason. A holder is **live** while its owner process is
alive (pid AND start time match) and, for `keep`, before its expiry.

**A server is stopped when its last live holder releases** — gracefully (SIGTERM, wait, SIGKILL
after a bound; the omlx launcher's existing `cleanup()` is the precedent), only by its own pid,
and only after re-checking that no `claude` process is attached to the port
(`la-evict.sh attached_ports()` semantics).

| Holder kind | Registered by | Released when |
|---|---|---|
| `session` | every full-session launcher, at server obtain | the launcher exits (EXIT/INT/TERM/HUP trap) |
| `once` (default for dispatches) | `free-agent-tool.py` local lane and the other dispatch routes | right after the reply (success or failure) |
| `run` | a dispatch that declares more dispatches to the same server during this session | the owning session's `SessionEnd` hook, or explicit `--release <port>` |
| `keep` | user: `la-evict.sh --keep PORT --reason "…" --for 4h` | expiry (user decision: marker + expiry), or `--unkeep PORT` |

- Dispatch declaration: a task-JSON field (e.g. `"server": "once" | "run"`), default `once`. The
  session driver chooses; skills that teach dispatch (`offload`, `compose-the-payload`) say when
  to choose `run`. *(exact field name: builder's call)*
- **Reuse never transfers ownership.** Reusing a server adds a holder; a `once` caller that reused
  a server someone else holds releases only its own holder, and the server keeps running.
- hotswap must report started-vs-reused machine-readably (e.g. a `SERVER_STARTED=0|1` line next
  to `SUCCESS_PORT`), replacing the prose-only signal.
- `launch-claude-agent.sh` and `launch-local-auto-mode.sh` gain the exit release the omlx and
  rapid-auto launchers already have; all four use the same holder release. `exec` discards an EXIT
  trap, so the launcher must run claude as a child where it currently `exec`s (known trap from the
  remote lane).
- `la-evict.sh --status` lists holders per port (kind, owner, age, keep reason + expiry).

### Fallbacks (catch oversights only)

1. **Dead-holder reclaim at the moments that already happen** — before hotswap starts a NEW
   server (exactly when RAM is needed) and once in the existing `SessionStart` hook: drop holders
   whose owner is dead, then stop servers left with zero live holders AND no attached session.
   This covers launchers killed by SIGKILL/crash, whose trap never ran.
2. **Idle sweep — ONLY for servers whose holders are all dispatch kinds (`once`/`run`)**, after a
   very generous idle time: **6 h** with no connection and no request (*my call* on the number;
   one config value). A server with any `session` or `keep` holder is NEVER idle-swept: a full
   session left open and idle for 24 h is legitimate (user, 2026-12-06). Runs at the same two
   moments as (1); no launchd.
3. Servers with NO holder file at all (started before this ships, or by an unconverted route) are
   treated like dispatch-only servers by (2), and reported by `--status` as `unowned`.

### LiteLLM proxy band (4141-4190) — checked, no holder mechanism

Verified 2026-12-06: `remote-session.sh` `_teardown` stops its own proxy on exit
(`stop_one_proxy "$PORT"`) unless `LA_REMOTE_KEEP_PROXY=1`; live check found 12 proxies, each with
exactly one live session on its port, no orphans. Ownership is already 1:1 and never shared, so no
holder list. Only gap: a launcher killed before its trap runs. *(my call)*: when `remote-session.sh`
allocates a port, stop band proxies whose launcher pid is dead AND that no live session points at.
`la-evict.sh` stays barred from the band.

## Constraints

- No shipped launchd/cron (user). Hooks/launchers/hotswap only.
- Never stop a server a live session is attached to; never blanket-stop; stop only by recorded pid.
- macOS bash 3.2 compatibility for shipped scripts; no `timeout` binary.
- Every new behaviour gets a csl-native off switch (house rule for new guards/barriers).
- Tests may not touch real servers or the real meta dir (`FA_HOTSWAP_META_DIR` override exists).

## Left to the builder

- Holder file format and location details; the task-JSON field name; the config key for the idle
  time; how `SessionEnd` maps a session id to its `run` holders.
- Which of `librarian-dispatch.py`, `git-local-review`, `csl`, `lowkey`, `tournament-dispatch.py`
  start servers themselves vs go through `free-agent-tool.py` — each that starts one registers a
  holder (tournament: `run` for the tournament's lifetime, released when it ends).
- How the idle timer measures "last request" per backend (server log mtime vs connection sampling).

## Builder check (2026-12-06, free dispatch → Codestral) and resulting calls

No question needed the user: six were items listed above as the builder's, one (keep holders never
idle-swept) is answered in Fallbacks. Calls made for the rest (*my calls*):
- Dead-holder reclaim scans the holder files of every `server_<port>.meta` port; a holder's
  liveness is owner pid + process start time; no in-memory registry.
- LiteLLM dead-launcher check: `remote-session.sh` records its own launcher pid + start time
  next to each proxy it starts; the allocator stops only a band proxy whose recorded launcher is
  dead and that no live `claude` points at.
- hotswap prints `SERVER_STARTED=1|0` on its own line next to `SUCCESS_PORT=N`.

## Evidence from the same dispatch (why failure paths matter)

The builder-check dispatch itself ran four LOCAL attempts first (qwen-3.6 :8000, gemma, ministral
:8002, nemotron) although `--list` ranked Gemini first; each failed with `model loading` or a dead
backend, and every server it started stayed resident afterwards. So:
- a `once` holder MUST release on failure, timeout and fall-through to the next attempt, not only
  after a successful reply — one test per path;
- a failed attempt whose server is still loading counts as started-by-this-call.
The `--list` vs run-order divergence is a separate defect (waypoint), not part of this design.
