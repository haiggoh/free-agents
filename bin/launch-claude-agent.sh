#!/usr/bin/env bash
# launch-claude-agent.sh — start an interactive Claude Code session driven by a LOCAL model.
#
# Config-driven (config/config.local.sh overlay). Routes Claude Code DIRECTLY to vllm-mlx's
# Anthropic-compatible endpoint — no proxy, no relay — so native transcripts + history.jsonl
# persist normally. Works whether you invoke plain `claude` (vanilla) or wrap it.
#
# Usage:  launch-claude-agent.sh <alias> [effort-override]
#   <alias>          a model registered in your config (see config.example.sh)
#   [effort-override] optional: low|medium|high|xhigh|max (overrides the alias's default effort)
#
# Flags:
#   --help       Show this help and exit
#   --dry-run    Validate configuration and show what would launch, without starting a session
set -uo pipefail

# ---- headless helpers (same LA_HEADLESS_RUNDIR contract as bin/remote-session.sh) ------
_hd_status_write() { # _hd_status_write <dir> <value> — atomic (temp + mv)
    local tmp
    tmp="$(mktemp "$1/.status.XXXXXX")" || return 1
    printf '%s\n' "$2" > "$tmp" && mv -f "$tmp" "$1/status"
}

_hd_mark_failed() { # write `failed` IFF the run is still `running` (idempotent)
    [[ "${HD_ACTIVE:-0}" == "1" && -n "${HD_RUNDIR:-}" ]] || return 0
    local s
    s="$(cat "$HD_RUNDIR/status" 2>/dev/null || true)"
    [[ "$s" == "running" ]] && _hd_status_write "$HD_RUNDIR" "failed"
    return 0
}

_hd_finish() { # _hd_finish <rc> — terminal status, exit_code into meta.json, resumable hand-back
    local rc="$1"
    if [[ "$rc" -eq 0 ]]; then
        _hd_status_write "$HD_RUNDIR" "done"
    else
        _hd_status_write "$HD_RUNDIR" "failed"
    fi
    # Fail-open: missing/unparseable/id-less result.json writes NO session_id, never crashes.
    python3 - "$HD_RUNDIR" "$rc" "${LA_HEADLESS_RESUMABLE:-0}" "${MODEL_ALIAS:-}" <<'PY' 2>/dev/null || true
import json, os, sys, tempfile
rundir, rc, resumable, alias = sys.argv[1], int(sys.argv[2]), sys.argv[3] == "1", sys.argv[4]
path = os.path.join(rundir, "meta.json")
try:
    with open(path) as f:
        meta = json.load(f)
except Exception:
    meta = {}
meta["exit_code"] = rc
fd, tmp = tempfile.mkstemp(dir=rundir, prefix=".meta.")
with os.fdopen(fd, "w") as f:
    json.dump(meta, f)
os.rename(tmp, path)
if rc == 0 and resumable:
    sid = ""
    try:
        sid = str(json.load(open(os.path.join(rundir, "result.json"))).get("session_id", "") or "")
    except Exception:
        sid = ""
    if sid:
        fd, tmp = tempfile.mkstemp(dir=rundir, prefix=".sid.")
        with os.fdopen(fd, "w") as f:
            f.write(sid + "\n")
        os.rename(tmp, os.path.join(rundir, "session_id"))
        print("new-local-window.sh %s -- --resume %s" % (alias, sid))
PY
}

_headless_detach() { # _headless_detach <orig args…> — detached copy of "$0", --background stripped
    # The PARENT prints `run:` and exits at once; the child must lead its OWN session so a
    # killed caller process group (what a dying Bash-tool job does) cannot reach it.
    # Why Python: macOS ships no `setsid` command (Linux has one in util-linux), so the
    # portable route is fork + Python's os.setsid() + execv; os.setsid exists on macOS,
    # Linux and WSL alike. `nohup … &` is NOT enough: it ignores SIGHUP but stays in the
    # caller's process group, so a group-wide kill still takes the run down. The child's
    # server hold is released by the normal R3 exit trap; no extra teardown is added.
    local -a child_args=()
    local a
    for a in "$@"; do
        [[ "$a" == "--background" ]] && continue
        child_args+=("$a")
    done
    export LA_HEADLESS_RUNDIR="$HD_RUNDIR" LA_HEADLESS_CHILD=1
    python3 - "$0" "$HD_RUNDIR" ${child_args[@]+"${child_args[@]}"} <<'PY' || exit 1
import os, sys
script, rundir, args = sys.argv[1], sys.argv[2], sys.argv[3:]
pid = os.fork()
if pid > 0:
    sys.exit(0)   # parent: do NOT wait — the detached child owns the run now
try:
    os.setsid()   # new session + process group (no setsid binary on macOS, see above)
    log = os.open(os.path.join(rundir, "log"), os.O_WRONLY | os.O_CREAT | os.O_APPEND, 0o600)
    os.dup2(log, 1); os.dup2(log, 2)
    devnull = os.open(os.devnull, os.O_RDONLY)
    os.dup2(devnull, 0)
    os.execv(script, [script] + args)
except Exception as exc:
    # The parent already returned 0: nobody else can close this run, so the child that
    # could not start marks it failed itself (never `running` forever).
    try:
        with open(os.path.join(rundir, "log"), "a") as fh:
            fh.write("headless detach: the detached child could not start: %s\n" % exc)
        tmp = os.path.join(rundir, ".status.detach")
        with open(tmp, "w") as fh:
            fh.write("failed\n")
        os.replace(tmp, os.path.join(rundir, "status"))
    finally:
        os._exit(1)
PY
    printf 'run: %s\n' "$HD_RUNDIR"
    exit 0
}

ORIG_ARGS=("$@")   # --background re-execs this script and needs the pre-parse argv

# Argument parsing BEFORE any work (must support --help without side effects)
case "${1:-}" in
  -h|--help)
    cat <<'HELP'
launch-claude-agent.sh — start a LOCAL Claude Code session (MLX inference on this machine)

Usage: launch-claude-agent.sh <alias> [effort-override]
       launch-claude-agent.sh --help
       launch-claude-agent.sh --dry-run <alias> [effort-override]
       launch-claude-agent.sh --dry-run-skip-preflight <alias> [effort-override]
       launch-claude-agent.sh --enable-mcp <alias> [effort-override]
       launch-claude-agent.sh --temperature VALUE <alias> [effort-override]
       launch-claude-agent.sh --priority <alias> [effort-override]

  <alias>           Model alias from config (e.g., qwen-3.8-operator, qwen-3.8-thinking)
                    Role names also accepted: operator, reasoner, validator, utility
  [effort-override] Optional: low | medium | high | xhigh | max (overrides config default)
  [claude-flags…]   Forwarded to claude verbatim after the alias/effort (a leading -- is
                    dropped): -r/--resume [id], -c/--continue, --fork-session,
                    --session-id <uuid>, -n/--name <name>, --add-dir <dirs…>,
                    -w/--worktree [name], --from-pr [value], --agent <agent>,
                    -d/--debug [filter], --verbose. Resume runs from the session's folder.
                    Refused — the launcher sets these itself: --model, --settings,
                    --permission-mode, --tools, --system-prompt(-file),
                    --append-system-prompt(-file), --strict-mcp-config, --mcp-config,
                    --plugin-dir, --dangerously-skip-permissions.

Flags:
  --help                  Show this help and exit
  --dry-run               Validate config, show resolved model/backend/effort/port, do NOT launch
  --dry-run-skip-preflight  Dry-run without RAM preflight (quick config inspection)
  --enable-mcp            Enable MCP tools in blind-trust auto mode (sets LA_ENABLE_MCP=1)
  --temperature VALUE     Set sampling temperature 0.0-2.0 (passed to Rapid-MLX as --default-temperature)
  --priority              Register this session in the NVIDIA limiter's priority lane (sets LA_LIMITER_PRIORITY=1; queue-jump, share-capped under contention)

Launch flags (after the alias / effort word, before any claude flags):
  --prompt-file PATH      The launch's first prompt, from a file (its CONTENT reaches claude)
  --prompt TEXT           The launch's first prompt, inline (mutually exclusive with --prompt-file)
  --background            Headless: detach — return at once printing the run dir
  LA_HEADLESS_RUNDIR      Set to an existing dir ⇒ headless run: claude gets
                          -p --output-format json; <dir> gets status / result.json / log /
                          meta.json; first stdout line is 'run: <dir>' (see bin/fa-headless)
  LA_HEADLESS_RESUMABLE=1 Keep this run's transcript (omits --no-session-persistence)

Environment (set by csl or caller):
  LA_AUTO_MODE=1                    Enable auto mode (permission-mode=auto)
  LA_BLIND_AUTO=1                   Blind-trust auto mode (no classifier)
  LA_TELEMETRY=0|1                  Disable/enable nonessential outbound traffic (default 0)
  LA_QUEUE_STOP_HOOK=0|1            Queued-prompt stop hook (default 0)
  LA_STRICT_MCP=true|false          Exclude MCP servers from prompt (default true)
  LA_SKIP_RAM_PREFLIGHT=1           Bypass RAM check (not recommended)
  LA_DRY_RUN_SKIP_PREFLIGHT=1       Skip RAM preflight in --dry-run (quick config inspection)
  LA_ENABLE_MCP=1                   Enable MCP tools in blind-trust auto mode (default 0)
                                    Ignored when LA_STRICT_MCP=true (MCP servers excluded from prompt)
  LA_TEMPERATURE=0.0-2.0            Sampling temperature for local models (Rapid-MLX --default-temperature)

Examples:
  launch-claude-agent.sh qwen-3.8-operator
  launch-claude-agent.sh operator high
  launch-claude-agent.sh --dry-run qwen-3.8-thinking max
  launch-claude-agent.sh --dry-run-skip-preflight qwen-3.8-operator
  launch-claude-agent.sh --enable-mcp qwen-3.8-operator
  launch-claude-agent.sh --temperature 0.7 qwen-3.8-operator
HELP
    exit 0
    ;;
  --dry-run)
    DRY_RUN=1
    shift
    ;;
  --dry-run-skip-preflight)
    DRY_RUN=1
    export LA_DRY_RUN_SKIP_PREFLIGHT=1
    shift
    ;;
  --enable-mcp)
    export LA_ENABLE_MCP=1
    shift
    ;;
  --priority)
    _d="$(cd -P "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
    eval "$("$_d/rl-lane-env.sh" --priority)"
    LA_PRIORITY_REQUESTED=1
    shift
    ;;
  --temperature)
    [[ $# -ge 2 ]] || { printf 'launch-claude-agent.sh: --temperature needs a value (0.0-2.0)\n' >&2; exit 2; }
    if ! python3 -c '
import math, sys
# No try/except around sys.exit: a bare `except:` also catches SystemExit, which turned the
# sys.exit(0) of every VALID value into exit 1 (0.34.5) — no local session with a temperature
# could launch. float() is the only call that can raise, so only it is guarded.
try:
    v = float(sys.argv[1])
except ValueError:
    sys.exit(1)
sys.exit(0 if math.isfinite(v) and 0.0 <= v <= 2.0 else 1)
' "$2"; then
        printf 'launch-claude-agent.sh: --temperature must be a number 0.0-2.0, got '\''%s'\''\n' "$2" >&2
        exit 2
    fi
    export LA_TEMPERATURE="$2"
    shift 2
    ;;
  -?*)
    printf 'launch-claude-agent.sh: unrecognised option: %s\n' "$1" >&2
    printf "Try 'launch-claude-agent.sh --help'.\n" >&2
    exit 2
    ;;
esac

# Resolve symlinks so invocation via a symlink (e.g. ~/.claude/scripts/local-inference/…) still
# finds this repo's config. Portable (no readlink -f, works on macOS bash 3.2).
_s="${BASH_SOURCE[0]}"; while [ -h "$_s" ]; do _d="$(cd -P "$(dirname "$_s")" && pwd)"; _s="$(readlink "$_s")"; case "$_s" in /*) ;; *) _s="$_d/$_s";; esac; done
LAUNCH_DIR="$(cd -P "$(dirname "$_s")" && pwd)"
# shellcheck source=/dev/null
. "$LAUNCH_DIR/../config/config-lib.sh"
# la_mktemp_json STEM -> a unique, mode-600 temp file ending in .json. BSD mktemp only
# randomises TRAILING Xs, so "name.XXXXXX.json" was one literal file: the first launch
# worked, every later one hit "File exists" and silently lost its settings overlay
# (the theme). Inlined, not sourced: a missing helper must never break a launch.
la_mktemp_json() {
    local stem="$1" tmp
    tmp="$(mktemp "${stem}.XXXXXX")" || return 1
    if mv "$tmp" "$tmp.json" 2>/dev/null; then
        chmod 600 "$tmp.json" 2>/dev/null
        printf '%s\n' "$tmp.json"
    else
        rm -f "$tmp"; return 1
    fi
}
# Load shared emoji constants (single source of truth)
# shellcheck source=../config/emoji.sh
. "$LAUNCH_DIR/../config/emoji.sh"
. "$LAUNCH_DIR/la-memguard-run.sh"
la_load_config || exit 1

MODEL_ALIAS="${1:-}"

# Claude flags passthrough (resume etc.): args after the alias and the optional
# effort word go to claude verbatim (a leading -- is dropped). The effort positional
# counts only when it is exactly an effort word; launcher-owned claude flags are
# refused by the shared gate before any work.
CLAUDE_PASSTHRU=()

# No alias provided -> show usage with registered aliases, do NOT redirect to csl.
# csl is the interactive front-end; this script is the direct launcher.
# A missing alias is a usage error here — the caller (or user) should invoke csl for the menu.
if [ -z "$MODEL_ALIAS" ]; then
    echo "Usage: $0 <alias> [effort-override] [claude-flags…|-- claude-flags…]" >&2
    echo "Registered aliases:" >&2
    la_aliases_help >&2
    echo >&2
    echo "Tip: run '$LAUNCH_DIR/csl' with no arguments to pick from a numbered menu instead." >&2
    exit 1
fi
# --auto: hand off to the local auto-mode launcher (Phase 8). Instead of accepting edits, this
# launches a session in `auto` permission mode whose SEPARATE safety-classifier is pointed at a
# warmed local backend (with a free slot), so a cloud 429 / budget-limit can't force the acceptEdits
# fallback.
#
# Auto mode is controlled by the env var LA_AUTO_MODE=1 (set by the CSL toggle). The --auto
# positional flag is retained for backward compatibility (launch-local-auto-mode.sh dispatch path)
# but is superseded by the env var — callers should set LA_AUTO_MODE=1 instead.
#
# When auto mode is on we also set LA_HOTSWAP_FORCE_FRESH=1 so the server is (re)started with
# --max-num-seqs=2, giving the classifier a slot even if a matching server was already running.
# The --max-num-seqs default is 2 (see config-lib.sh), so LA_RAPID_MAX_NUM_SEQS needs no override.
if [ "$MODEL_ALIAS" = "--auto" ]; then
    exec "$LAUNCH_DIR/launch-local-auto-mode.sh" "${@:2}"
fi

# Effort positional + claude flags passthrough. $1 here is the alias (validated above);
# shift it off, then an effort word only if it is exactly one, then a literal --, and
# everything that remains goes to claude through the shared gate.
shift
EFFORT_OVERRIDE=""
if [ $# -gt 0 ]; then
    case "$1" in
        low|medium|high|xhigh|max) EFFORT_OVERRIDE="$1"; shift ;;
    esac
fi
# Launcher-owned launch flags (first prompt, --background) come before any claude flags.
PROMPT_FILE=""
BACKGROUND=0
while [ $# -gt 0 ]; do
    case "$1" in
        --prompt-file) [ $# -ge 2 ] || { printf 'launch-claude-agent.sh: --prompt-file needs a path\n' >&2; exit 2; }
                       PROMPT_FILE="$2"; shift 2 ;;
        --prompt)      [ $# -ge 2 ] || { printf 'launch-claude-agent.sh: --prompt needs text\n' >&2; exit 2; }
                       PROMPT_TEXT="$2"; shift 2 ;;
        --background)  BACKGROUND=1; shift ;;
        *) break ;;
    esac
done
if [ "${1:-}" = "--" ]; then
    shift
fi
if [ $# -gt 0 ]; then
    CLAUDE_PASSTHRU=("$@")
    . "$LAUNCH_DIR/fa-claude-flags.sh"
    fa_claude_flags_check launch-claude-agent ${CLAUDE_PASSTHRU[@]+"${CLAUDE_PASSTHRU[@]}"} || exit $?
fi

# C0-mirrored first-prompt validation, BEFORE any work — a bad prompt never costs a hotswap.
if [[ -n "${PROMPT_FILE:-}" || ${PROMPT_TEXT+set} ]]; then
    if [[ -n "${PROMPT_FILE:-}" && ${PROMPT_TEXT+set} ]]; then
        printf 'launch-claude-agent.sh: --prompt-file and --prompt are mutually exclusive\n' >&2; exit 2
    fi
    if [[ -n "${PROMPT_FILE:-}" ]]; then
        if [[ ! -f "$PROMPT_FILE" ]]; then
            printf 'launch-claude-agent.sh: --prompt-file: no such file: %s\n' "$PROMPT_FILE" >&2; exit 2
        fi
        if [[ ! -s "$PROMPT_FILE" ]] || [[ -z "$(tr -d '[:space:]' < "$PROMPT_FILE")" ]]; then
            printf 'launch-claude-agent.sh: --prompt-file is empty or whitespace-only: %s\n' "$PROMPT_FILE" >&2; exit 2
        fi
    elif [[ -z "$(printf '%s' "$PROMPT_TEXT" | tr -d '[:space:]')" ]]; then
        printf 'launch-claude-agent.sh: --prompt is empty\n' >&2; exit 2
    fi
fi

# ---- headless run-dir protocol (the LA_HEADLESS_RUNDIR env contract) -----------------
# Same contract as remote-session.sh. Run dirs live under the same base the shim resolves.
HD_ACTIVE=0
HD_RUNDIR=""
if [[ -n "${LA_HEADLESS_RUNDIR:-}" || "$BACKGROUND" == "1" ]]; then
    if [[ -n "${LA_HEADLESS_RUNDIR:-}" ]]; then
        [[ -d "$LA_HEADLESS_RUNDIR" ]] || {
            printf 'launch-claude-agent.sh: LA_HEADLESS_RUNDIR is set but is not a directory: %s\n' "$LA_HEADLESS_RUNDIR" >&2
            exit 2
        }
        # A run folder is single-use (same rule as remote-session.sh): a finished run keeps its
        # result, and a folder another launch claimed (meta.json present) is never shared.
        case "$(cat "$LA_HEADLESS_RUNDIR/status" 2>/dev/null)" in
            done|failed)
                printf 'launch-claude-agent.sh: run already finished (%s): %s — its result is kept; start a new run (fa-headless makes a fresh folder; reopen a --resumable run with the new-local-window.sh line it printed)\n' "$(cat "$LA_HEADLESS_RUNDIR/status")" "$LA_HEADLESS_RUNDIR" >&2
                exit 2 ;;
        esac
        if [[ -e "$LA_HEADLESS_RUNDIR/meta.json" ]]; then
            printf 'launch-claude-agent.sh: run folder already in use by another launch (meta.json present): %s — give each run its own folder\n' "$LA_HEADLESS_RUNDIR" >&2
            exit 2
        fi
        HD_RUNDIR="$LA_HEADLESS_RUNDIR"
    else
        _hd_base="${LA_REMOTE_RUNDIR:-${TMPDIR:-/tmp}/local-agents-remote}"
        mkdir -p "$_hd_base/headless"
        HD_RUNDIR="$(mktemp -d "$_hd_base/headless/$(date -u +%Y%m%d-%H%M%S)-XXXXXXXX")" || {
            printf 'launch-claude-agent.sh: could not create a headless run dir under %s/headless\n' "$_hd_base" >&2
            exit 1
        }
        unset _hd_base
    fi
    # Claim the folder atomically the moment it is accepted (mkdir is atomic), so a second
    # launch pointed here is refused at once, long before meta.json exists. The detached
    # child inherits its parent's claim.
    if [[ "${LA_HEADLESS_CHILD:-0}" != "1" ]] && ! mkdir "$HD_RUNDIR/.claim" 2>/dev/null; then
        printf '%s: run folder already in use by another launch (claimed): %s — give each run its own folder\n' "launch-claude-agent.sh" "$HD_RUNDIR" >&2
        exit 2
    fi
    if [[ "$BACKGROUND" == "1" && "${LA_HEADLESS_CHILD:-0}" != "1" ]]; then
        _hd_status_write "$HD_RUNDIR" "running"
        _headless_detach ${ORIG_ARGS[@]+"${ORIG_ARGS[@]}"}
    fi
    HD_ACTIVE=1
    export LA_MEMGUARD=0   # headless: plain `claude` child (stdout is result.json, no TTY)
    HD_LAUNCHER_START="$(date -u +%Y-%m-%dT%H:%M:%SZ)"
    if [[ ! -e "$HD_RUNDIR/status" ]]; then
        _hd_status_write "$HD_RUNDIR" "running" || true
    fi
    if [[ "${LA_HEADLESS_CHILD:-0}" != "1" ]]; then
        printf 'run: %s\n' "$HD_RUNDIR"
    fi
    exec 2>>"$HD_RUNDIR/log"   # launcher stderr joins the run log; stdout keeps the `run:` line
    # Preliminary traps until the R3 holder trap (_la_on_exit, which also marks failed) is set.
    trap '_hd_mark_failed' EXIT
    trap '_hd_mark_failed; exit 130' INT
    trap '_hd_mark_failed; exit 143' TERM
    trap '_hd_mark_failed; exit 129' HUP
fi
: "${LA_AUTO_MODE:=0}"
: "${LA_BLIND_AUTO:=0}"

# Give repeated classifier calls message-aligned transcript blocks so a backend
# with a trimmable prefix cache can reuse the stable history and prefill only
# the newly appended delta. This is local-launch scoped, defaults on only for
# Auto Mode, and can be disabled for one launch with:
#   LA_AUTO_MODE_SEGMENTED_TRANSCRIPT=0
#
# BLIND-TRUST MODE (LA_BLIND_AUTO=1, LA_AUTO_MODE=1): this is auto mode with NO
# classifier in the loop. The classifier env is still enabled (the backend may
# be used by something else), but the launcher must NEVER attempt to boot a
# classifier server or verify classifier readiness — that is the whole point of
# blind-trust. The guard below ensures LA_BLIND_AUTO=1 can never be silently
# ignored and fall back to acceptEdits.
la_configure_auto_mode_env "$LA_AUTO_MODE" || exit 2

# oMLX is the preferred local Auto Mode runtime when explicitly selected.
# It serves the session and classifier as different model IDs on one endpoint,
# and its paged prefix cache has demonstrated near-complete reuse of growing
# classifier transcripts. Rapid remains available with:
#   LA_AUTO_MODE_RUNTIME=rapid
: "${LA_AUTO_MODE_RUNTIME:=rapid}"
case "$LA_AUTO_MODE_RUNTIME" in
    rapid) ;;
    omlx)
        if [ "$LA_AUTO_MODE" = "1" ]; then
            exec "$LAUNCH_DIR/launch-claude-agent-omlx.sh" \
                "$MODEL_ALIAS" "$EFFORT_OVERRIDE"
        fi
        ;;
    *)
        echo "ERROR: LA_AUTO_MODE_RUNTIME must be rapid or omlx" >&2
        exit 2
        ;;
esac

if [ "$LA_AUTO_MODE" = "1" ]; then
    # Keep the configured second slot for compatibility, but do not mistake it
    # for the long-context fix: measured failing classifier calls were already
    # admitted with running=1 waiting=0. Their failure was prefill latency.
    : "${LA_HOTSWAP_FORCE_FRESH:=1}"
fi

# Nonessential outbound traffic. LA_TELEMETRY=0 (the DEFAULT for a local session) suppresses it;
# set LA_TELEMETRY=1 to keep stock Claude Code behaviour.
#
# Why default it off here rather than only in the picker: "local" is the promise this launcher makes,
# and a session that still reports to Statsig/Sentry and polls for updates is not local, however local
# the inference is. Measured 2026-09-05 — a session whose every inference request provably went to
# 127.0.0.1 still held outbound HTTPS sockets to Anthropic (160.79.104.10) and Google/Statsig
# (34.149.66.165). Neither is the gateway, so neither shows up in cost or routing checks.
#
# The umbrella variable is the one the installed build documents in its own refusal messages
# ("... has been disabled via the CLAUDE_CODE_DISABLE_NONESSENTIAL_TRAFFIC environment variable").
# The three granular ones are set as well, deliberately: they are independently honoured, so a build
# that ever narrows the umbrella still gets the specific suppressions rather than silently resuming.
#
# KNOWN TRADE-OFF, not a bug: the umbrella also disables /design-sync and Projects, and the update
# check. All three are irrelevant to a local session (DesignSync is already in LA_DENY_TOOLS), and
# backend updates are handled by the weekly launchd check, not by the CLI's own poller.
: "${LA_TELEMETRY:=0}"
if [ "$LA_TELEMETRY" = "0" ]; then
    export CLAUDE_CODE_DISABLE_NONESSENTIAL_TRAFFIC=1
    export DISABLE_TELEMETRY=1
    export DISABLE_ERROR_REPORTING=1
    export DISABLE_AUTOUPDATER=1
fi
# Classifier source for Auto Mode (when not blind-trust).
#   0 = NVIDIA API (fallback: Devstral local)
#   1 = Local Devstral (always)
#   2 = Auto: local classifier on local session, NVIDIA API on remote session
# Default is 2 (Auto) to match the picker default.
: "${LA_CLASSIFIER_SOURCE:=2}"

# Resolve classifier source to actual backend
# When blind-trust (LA_BLIND_AUTO=1), classifier source is irrelevant (no classifier in loop)
if [ "${LA_AUTO_MODE:-0}" = "1" ] && [ "${LA_BLIND_AUTO:-0}" = "0" ]; then
    # In auto mode with classifier, determine which classifier backend to use
    case "${LA_CLASSIFIER_SOURCE}" in
        0)  # NVIDIA API
            export LA_AUTO_MODE_CLASSIFIER_BACKEND="nvidia"
            ;;
        1)  # Local Devstral (always)
            export LA_AUTO_MODE_CLASSIFIER_BACKEND="local"
            export LA_AUTO_MODE_RUNTIME="rapid"
            # Devstral uses Rapid-MLX with mistral parser
            ;;
        2)  # Auto: local on local, remote on remote
            if [[ "${ANTHROPIC_BASE_URL:-}" == http://localhost:* ]] || [ "${CLAUDE_IS_LOCAL:-0}" = "1" ]; then
                export LA_AUTO_MODE_CLASSIFIER_BACKEND="local"
                export LA_AUTO_MODE_RUNTIME="rapid"
            else
                export LA_AUTO_MODE_CLASSIFIER_BACKEND="nvidia"
            fi
            ;;
        *)
            echo "WARNING: Unknown LA_CLASSIFIER_SOURCE=$LA_CLASSIFIER_SOURCE, defaulting to Auto" >&2
            export LA_AUTO_MODE_CLASSIFIER_BACKEND="local"
            export LA_AUTO_MODE_RUNTIME="rapid"
            ;;
    esac
fi

# Accept a ROLE NAME (operator/reasoner/validator/utility) wherever an alias is accepted, so a
# caller never has to hardcode a model name that goes stale silently. An alias still wins, so this
# cannot change what any existing invocation does.
if [ -n "$MODEL_ALIAS" ]; then
    _resolved="$(la_resolve_target "$MODEL_ALIAS" 2>/dev/null || true)"
    if [ -n "$_resolved" ] && [ "$_resolved" != "$MODEL_ALIAS" ]; then
        echo "🎯 role '$MODEL_ALIAS' -> $_resolved (resolved from the on-disk role bindings)"
        MODEL_ALIAS="$_resolved"
    fi
fi
if [ -z "$MODEL_ALIAS" ] || ! la_lookup "$MODEL_ALIAS"; then
    la_retired_hint "$MODEL_ALIAS" || true
    echo "Usage: $0 <alias> [effort-override]"; echo "Registered aliases:"; la_aliases_help
    # Signpost the menu front-end for the bad-alias path (the no-arg path goes there automatically).
    echo; echo "Tip: run '$LAUNCH_DIR/csl' with no arguments to pick from a numbered menu instead."
    exit 1
fi
# spoof_id may be a comma-separated preference list (newest Claude model first). The SERVER
# answers to all of them; the CLIENT must be handed exactly one, so use the preferred (first).
MODEL_SPOOF="${LA_CUR_SPOOF%%,*}"
# If no effort override was passed and the alias's configured effort is the default (medium),
# prompt interactively so the user can pick — mirroring what remote-session.sh's e) picker does.
# 0.62.0 C6: an omitted effort resolves through bin/effort_resolve.py (explicit >
# saved local_session lane default > last-launch > provider default LA_CUR_EFFORT).
if [ -z "$EFFORT_OVERRIDE" ]; then
    _resolved="$(python3 "$LAUNCH_DIR/effort_resolve.py" resolve --lane local_session 2>/dev/null || true)"
    _eff="${_resolved%% *}"
    case "$_eff" in
        low|medium|high|xhigh|max) EFFORT="$_eff" ;;
        *) EFFORT="${LA_CUR_EFFORT:-medium}" ;;
    esac
else
    EFFORT="$EFFORT_OVERRIDE"
fi
if [ -z "$EFFORT_OVERRIDE" ] && [ "$EFFORT" = "medium" ]; then
    _efforts=("low" "medium" "high" "xhigh" "max")
    _def=2
    _i=1
    echo "  Effort levels (higher = more thinking, slower):" >&2
    for _eff in "${_efforts[@]}"; do
        printf "    %d) %s\n" "$_i" "$_eff" >&2
        _i=$((_i + 1))
    done
    read -r -p "  Select effort [$_def]: " _sel >&2
    _sel="${_sel:-$_def}"
    if [[ "$_sel" =~ ^[0-9]+$ ]] && [ "$_sel" -ge 1 ] && [ "$_sel" -le ${#_efforts[@]} ]; then
        EFFORT="${_efforts[$((_sel - 1))]}"
        echo "  Effort set to: $EFFORT" >&2
    else
        echo "  Invalid selection, keeping: $EFFORT" >&2
    fi
fi

# Export MODEL_ALIAS so la-session-identity.sh can resolve the actual model name
export MODEL_ALIAS

# --- Manifest Gate: validate manifest-derived config BEFORE hotswap/server start ---
# A MISSING manifest must NOT fail: print exactly one warning line and continue (legacy fallback)
manifest_json="$(la_load_manifest "$MODEL_ALIAS")"
if [ -n "$manifest_json" ]; then
    # Extract values from manifest for validation
    effective="$(la_manifest_effective_context "$manifest_json" 2>/dev/null || echo "")"
    # Use the manifest's DECLARED autocompaction (claude_autocompact_tokens) for validation,
    # not the computed one, so we catch mismatches between declared and derived values.
    autocompact=$(echo "$manifest_json" | python3 -c 'import json,sys; doc=json.loads(sys.stdin.read()); caps=doc.get("capabilities",{}); print(caps.get("claude_autocompact_tokens") or "")' 2>/dev/null || echo "")
    server_ctx=$(echo "$manifest_json" | python3 -c 'import json,sys; doc=json.loads(sys.stdin.read()); rq=doc.get("runtime_qualification") or {}; print(rq.get("server_context_tokens") or "")' 2>/dev/null || echo "")

    # Validate
    if ! la_validate_manifest_config "$MODEL_ALIAS" "$manifest_json" "$server_ctx" "$autocompact" "$effective"; then
        # Print the model alias, artifact context, server/effective context, the selected autocompaction and the corrective action
        echo "❌ Manifest validation failed for model alias: $MODEL_ALIAS"
        artifact_ctx=$(echo "$manifest_json" | python3 -c 'import json,sys; doc=json.loads(sys.stdin.read()); art=doc.get("artifact",{}); caps=doc.get("capabilities",{}); print("kind=" + str(art.get("kind")) + ", native_ctx=" + str(caps.get("native_context_tokens")) + ", configured_ctx=" + str(caps.get("configured_context_tokens")) + ", ext_ctx=" + str(caps.get("extended_context_tokens")))')
        echo "   Artifact context: $artifact_ctx"
        echo "   Server context: ${server_ctx:-<none>}"
        echo "   Effective context: ${effective:-<none>}"
        echo "   Autocompaction: ${autocompact:-<none>}"
        echo "   Corrective action: Fix the model manifest (see .local-model-manifest.json in the model directory) or remove it to use legacy fallback."
        exit 1
    fi
else
    # Missing manifest: print exactly one warning line and continue (legacy fallback)
    echo "⚠️  No manifest found for $MODEL_ALIAS — using legacy fallback (LA_MAX_MODEL_LEN=${LA_MAX_MODEL_LEN})"
fi

EFFORT_FLAG="--effort $EFFORT"

# Optional, validated per-launch Claude Code controls. These deliberately avoid
# unrestricted argument forwarding so callers cannot override launcher-owned
# routing, compatibility identity, permission mode, or runtime safety.
: "${LA_AGENT_PROMPT_FILE:=$LAUNCH_DIR/../config/local-agent-system-prompt.txt}"
: "${LA_CLAUDE_SETTINGS:=}"
: "${LA_CLAUDE_TOOLS:=}"
: "${LA_AUTO_COMPACT_WINDOW:=}"

CLAUDE_EXTRA_ARGS=()
# Every settings file this launch wants, folded into ONE --settings at the end. Claude Code
# keeps only the LAST --settings it is given (measured on 2.1.296: a statusLine in the first
# of two files never ran), so appending several flags silently dropped all but one -- in
# blind-trust mode that was the theme + spinner overlay. Base first, then layers in order.
LA_SETTINGS_BASE=""
LA_SETTINGS_LAYERS=()

if [ ! -r "$LA_AGENT_PROMPT_FILE" ]; then
    echo "❌ Local agent prompt file is not readable: $LA_AGENT_PROMPT_FILE"
    exit 1
fi

if [ -n "$LA_CLAUDE_SETTINGS" ]; then
    if [ ! -f "$LA_CLAUDE_SETTINGS" ]; then
        echo "❌ LA_CLAUDE_SETTINGS is not a file: $LA_CLAUDE_SETTINGS"
        exit 1
    fi
    if ! command -v python3 >/dev/null 2>&1; then
        echo "❌ python3 is required to validate LA_CLAUDE_SETTINGS."
        exit 1
    fi
    if ! python3 -c 'import json,sys; json.load(open(sys.argv[1], encoding="utf-8"))' \
        "$LA_CLAUDE_SETTINGS" >/dev/null 2>&1
    then
        echo "❌ LA_CLAUDE_SETTINGS is not valid JSON: $LA_CLAUDE_SETTINGS"
        exit 1
    fi
    LA_SETTINGS_LAYERS+=("$LA_CLAUDE_SETTINGS")
fi

if [ -n "$LA_CLAUDE_TOOLS" ]; then
    case "$LA_CLAUDE_TOOLS" in
        *[!A-Za-z0-9_,]*|,*|*,|*,,*)
            echo "❌ LA_CLAUDE_TOOLS must be a comma-separated built-in tool list."
            exit 1
            ;;
    esac

    if [ -n "${LA_DENY_TOOLS:-}" ]; then
        _la_tool_overlap=$(
            python3 -c '
import sys
allowed = {item for item in sys.argv[1].split(",") if item}
denied = {item for item in sys.argv[2].split(",") if item}
print(",".join(sorted(allowed & denied)))
' "$LA_CLAUDE_TOOLS" "$LA_DENY_TOOLS"
        )
        if [ -n "$_la_tool_overlap" ]; then
            echo "❌ Tool(s) appear in both LA_CLAUDE_TOOLS and LA_DENY_TOOLS: $_la_tool_overlap"
            echo "   For an Agent-enabled research profile, remove Agent from that launch's LA_DENY_TOOLS."
            exit 1
        fi
    fi

    CLAUDE_EXTRA_ARGS+=(--tools "$LA_CLAUDE_TOOLS")
fi

# --- Memory guard: RAM-calibrated auto-compact window (Phase 4 plumbing) ------------------------
# OFF by default (LA_MEMGUARD_WINDOW=0): the figures are seeded, and Phase 6 measures the real
# ones. Fills LA_AUTO_COMPACT_WINDOW only when the switch is on AND the caller has not set it
# explicitly (explicit env always wins, like every LA_MEMGUARD_* knob) AND a model manifest gave
# the effective context that caps the math. The existing validation below still gates the value.
: "${LA_MEMGUARD_WINDOW:=0}"
MG_KV_CUR="auto"
if [ "${LA_MEMGUARD_WINDOW}" = "1" ] || [ "${DRY_RUN:-0}" = "1" ]; then
    MG_KV_CUR="$(python3 "$LAUNCH_DIR/session_menu_state.py" kv-get "$MODEL_ALIAS" 2>/dev/null || echo auto)"
fi
# Only serve values the window module actually calibrates; mlx_lm and friends die silently on
# argparse otherwise and the dry-run would claim a window that was never computed.
MG_SERVE=""
case "${LA_CUR_SERVE:-rapid}" in rapid|vllm|omlx) MG_SERVE="$LA_CUR_SERVE" ;; esac
if [ "${LA_MEMGUARD_WINDOW}" = "1" ] && [ -z "${LA_AUTO_COMPACT_WINDOW:-}" ] && [ -n "${effective:-}" ] \
   && [ -n "${LA_SIZE[$MODEL_ALIAS]:-}" ] && [ -n "$MG_SERVE" ]; then
    # An explicitly exported LA_MEMGUARD_SOFT_PCT wins over the menu store — the same
    # explicit-env-wins convention every other LA_MEMGUARD_* knob follows.
    if [ -n "${LA_MEMGUARD_SOFT_PCT:-}" ]; then MG_SOFT="$LA_MEMGUARD_SOFT_PCT"
    else MG_SOFT="$(python3 "$LAUNCH_DIR/session_menu_state.py" memguard-env 2>/dev/null | sed -n 's/^LA_MEMGUARD_SOFT_PCT=//p')"; fi
    MG_WINDOW="$(python3 "$LAUNCH_DIR/la-memguard-window.py" window \
        --weights-gb "${LA_SIZE[$MODEL_ALIAS]}" --backend "$MG_SERVE" --kv "$MG_KV_CUR" \
        --model-id "${LA_REPO[$MODEL_ALIAS]:-}" \
        --ceiling-gb "${LA_STATUSLINE_CAP_GB:-103.9}" \
        --soft-pct "${MG_SOFT:-85}" --context-tokens "$effective" 2>/dev/null || true)"
    if [ -n "$MG_WINDOW" ]; then
        export LA_AUTO_COMPACT_WINDOW="$MG_WINDOW"
        echo "🧠 RAM usage out-of-memory protection: RAM-calibrated auto-compact window = $MG_WINDOW tokens (seeded figures; LA_MEMGUARD_WINDOW=1)."
    fi
fi

if [ -n "$LA_AUTO_COMPACT_WINDOW" ]; then
    if ! command -v python3 >/dev/null 2>&1; then
        echo "❌ python3 is required to validate LA_AUTO_COMPACT_WINDOW."
        exit 1
    fi
    if ! python3 -c '
import re
import sys

value = sys.argv[1].strip().lower()
if value == "auto":
    raise SystemExit(0)

match = re.fullmatch(r"([0-9]+)([km]?)", value)
if not match:
    raise SystemExit(1)

amount = int(match.group(1))
suffix = match.group(2)
multiplier = {"": 1, "k": 1000, "m": 1000000}[suffix]
tokens = amount * multiplier
raise SystemExit(0 if 100000 <= tokens <= 1000000 else 1)
' "$LA_AUTO_COMPACT_WINDOW"
    then
        echo "❌ LA_AUTO_COMPACT_WINDOW must be auto or 100k–1m tokens."
        exit 1
    fi
    CLAUDE_EXTRA_ARGS+=(--autocompact "$LA_AUTO_COMPACT_WINDOW")
fi
# Preserve the registry values under backend-neutral local names. The old
# banner read an unset THINK variable and therefore displayed "off" even
# when LA_CUR_THINK=true and the server reasoning parser was enabled.
THINK="$LA_CUR_THINK"
# Resolved backend (rapid | vllm | mlx_lm), plus the declaration it came from. The BANNER shows the
# combined "rapid (mlx->rapid)" form because it is for humans; the session LOG keeps them as two
# separate single-token fields, because it is space-separated key=value and local-watch.sh greps it
# — a value containing a space would corrupt the field it sits in.
BACKEND="$LA_CUR_SERVE"
BACKEND_DECLARED="${LA_SERVE_DECLARED[$MODEL_ALIAS]:-}"
BACKEND_DISPLAY="$(la_serve_display "$MODEL_ALIAS")"

# DRY-RUN with RAM preflight skip option: LA_DRY_RUN_SKIP_PREFLIGHT=1 or --dry-run-skip-preflight
# Allows seeing config without the preflight warning when you just want to inspect settings.
if [ "${DRY_RUN:-0}" = "1" ] && [ "${LA_DRY_RUN_SKIP_PREFLIGHT:-0}" = "1" ]; then
    # Skip RAM preflight for quick config inspection
    :
else
    # RAM PREFLIGHT — before any weights load. Booting a model while other servers hold RAM has
    # frozen this machine hard (Terminal AND the force-quit menu became unresponsive), and there is no
    # graceful recovery from that state, so the check must precede the load, not follow a failure.
    # It short-circuits: if the model already fits, it never even looks at the other ports.
    # This MUST run even in --dry-run to warn about concurrent sessions that would block the launch.
    if [ -x "$LAUNCH_DIR/la-ram-preflight.sh" ]; then
        if ! "$LAUNCH_DIR/la-ram-preflight.sh" "$MODEL_ALIAS"; then
            echo
            echo "🛑 Not launching $MODEL_ALIAS — see the RAM preflight above."
            echo "   Override with LA_SKIP_RAM_PREFLIGHT=1 if you are certain the numbers are wrong."
            [ "${LA_SKIP_RAM_PREFLIGHT:-0}" = "1" ] || exit 1
            echo "   LA_SKIP_RAM_PREFLIGHT=1 set — continuing at your own risk."
        fi
    fi
fi

# DRY-RUN: show resolved configuration and exit without launching
if [ "${DRY_RUN:-0}" = "1" ]; then
    # Try to determine what port would be used (without starting server)
    # For dry-run we can't know the exact port, but we can show the range
    echo "=== DRY RUN — Configuration validated, would launch: ==="
    echo "  Model alias   : $MODEL_ALIAS"
    echo "  Spoof ID      : ${LA_CUR_SPOOF%%,*}"
    echo "  Backend       : $LA_CUR_SERVE (declared: ${LA_SERVE_DECLARED[$MODEL_ALIAS]:-$LA_CUR_SERVE})"
    echo "  Backend display: $(la_serve_display "$MODEL_ALIAS")"
    echo "  Effort        : $EFFORT"
    echo "  Thinking      : $([ "$LA_CUR_THINK" = "true" ] && echo "ON" || echo "OFF")$([ -n "${LA_THINKING_OVERRIDE:-}" ] && echo " (override: LA_THINKING_OVERRIDE=$LA_THINKING_OVERRIDE)")"
    echo "  Auto mode     : $([ "$LA_AUTO_MODE" = "1" ] && echo "ON ($([ "$LA_BLIND_AUTO" = "1" ] && echo "blind-trust" || echo "classifier"))" || echo "OFF")"
    echo "  Telemetry     : $([ "$LA_TELEMETRY" = "0" ] && echo "OFF" || echo "ON")"
    echo "  Stop hook     : $([ "$LA_QUEUE_STOP_HOOK" = "1" ] && echo "ON" || echo "OFF")"
    echo "  Strict MCP    : $([ "${LA_STRICT_MCP:-true}" = "true" ] && echo "ON (excluded)" || echo "OFF (included)")"
    if [ "${LA_AUTO_MODE:-0}" = "1" ] && [ "${LA_BLIND_AUTO:-0}" = "1" ] && [ "${LA_ENABLE_MCP:-0}" = "1" ] && [ "${LA_BLIND_TRUST_OPTION:-B}" = "B" ]; then
        echo "  MCPs (blind)  : ENABLED (mcp__* allowlisted in generated settings)"
    else
        echo "  MCPs (blind)  : DISABLED (set LA_ENABLE_MCP=1 with blind-trust Option B to enable)"
    fi
    echo "  Port range    : $LA_PORT_START - $LA_PORT_MAX"
    echo "  Endpoint      : http://localhost:<port> (NO /v1 — Claude Code appends /v1/messages)"
    echo "  Auth token    : local (backend ignores)"
    echo "  Max output    : $LA_MAX_OUTPUT_TOKENS tokens"
    echo "  Timeouts      : API_TIMEOUT_MS=$LA_API_TIMEOUT_MS, FORCE_IDLE_TIMEOUT=0, STREAM_WATCHDOG=0"
    echo "  Session name  : ${SESSION_EMOJI_LOCAL} $MODEL_ALIAS"
    echo "  Prompt file   : $LA_AGENT_PROMPT_FILE"
    if [ "${#CLAUDE_PASSTHRU[@]}" -gt 0 ]; then
        printf '  claude flags :'
        for _claude_flag in ${CLAUDE_PASSTHRU[@]+"${CLAUDE_PASSTHRU[@]}"}; do
            printf ' %q' "$_claude_flag"
        done
        printf '\n'
    else
        echo "  claude flags : (none)"
    fi
    [ -n "${LA_CLAUDE_SETTINGS:-}" ] && echo "  Settings      : $LA_CLAUDE_SETTINGS"
    [ -n "${LA_CLAUDE_TOOLS:-}" ] && echo "  Tools         : $LA_CLAUDE_TOOLS"
    [ -n "${LA_AUTO_COMPACT_WINDOW:-}" ] && echo "  Autocompact   : $LA_AUTO_COMPACT_WINDOW"
    if [ "${LA_MEMGUARD_WINDOW:-0}" = "1" ] && [ -n "${LA_AUTO_COMPACT_WINDOW:-}" ]; then
        echo "  OOM protection: window ON ($LA_AUTO_COMPACT_WINDOW), KV precision $MG_KV_CUR"
    elif [ "${LA_MEMGUARD_WINDOW:-0}" = "1" ]; then
        echo "  OOM protection: window ON but NOT SET (backend ${LA_CUR_SERVE:-rapid} uncalibrated, no manifest context, or context below the 100k floor), KV precision $MG_KV_CUR"
    else
        echo "  OOM protection: window off (LA_MEMGUARD_WINDOW=0), KV precision $MG_KV_CUR"
    fi
    [ -n "${LA_MCP_CONFIG:-}" ] && echo "  MCP config    : $LA_MCP_CONFIG"
    [ -n "${LA_TEMPERATURE:-}" ] && echo "  Temperature   : $LA_TEMPERATURE"
    exit 0
fi

echo "⏳ Initializing local engine for $MODEL_ALIAS..."
LAUNCH_OUTPUT=$(FA_HOLDER_KIND=session FA_HOLDER_OWNER_PID=$$ "$LAUNCH_DIR/local-llm-hotswap.sh" "$MODEL_ALIAS" ${LA_TEMPERATURE:+--temperature "$LA_TEMPERATURE"}); echo "$LAUNCH_OUTPUT"
VLLM_PORT=$(echo "$LAUNCH_OUTPUT" | grep -o "SUCCESS_PORT=[0-9]*" | cut -d'=' -f2)
[ -z "$VLLM_PORT" ] && { echo "❌ Could not determine the server port."; exit 1; }
# R3: this session holds its server; on exit the holder is released and the server stops unless
# a dispatch or another session still holds it (claude runs as a CHILD below, so the trap fires).
LA_HOLDER_ID=$(la_holder_id "$LAUNCH_OUTPUT")
_la_on_exit() {
    _la_status=$?
    trap - EXIT INT TERM HUP
    # headless: release chatter must not follow the `run:` (or reopen) line on stdout.
    if [[ "$HD_ACTIVE" == "1" ]]; then exec 1>>"$HD_RUNDIR/log"; fi
    _hd_mark_failed   # headless: a post-hotswap death still marks the run failed
    la_hold_release "$VLLM_PORT" "$LA_HOLDER_ID"
    exit "$_la_status"
}
trap _la_on_exit EXIT INT TERM HUP

# headless: meta.json once the port is known (lane=local; exit_code lands via _hd_finish)
if [[ "$HD_ACTIVE" == "1" ]]; then
    _hd_prompt_source="-"
    [[ -n "${PROMPT_FILE:-}" ]] && _hd_prompt_source="$PROMPT_FILE"
    [[ -n "${PROMPT_TEXT:-}" ]] && _hd_prompt_source="inline"
    python3 - "$HD_RUNDIR" "$MODEL_ALIAS" "$VLLM_PORT" "${HD_LAUNCHER_START:-}" "$_hd_prompt_source" "$$" <<'PY' 2>/dev/null || true
import json, os, sys, tempfile
from datetime import datetime, timezone
rundir, alias, port, launcher_start, prompt_source, launcher_pid = sys.argv[1:7]
meta = {
    "lane": "local",
    "alias": alias,
    "port": int(port),
    "launcher_pid": int(launcher_pid),
    "launcher_start": launcher_start,
    "started": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
    "prompt_source": prompt_source,
}
fd, tmp = tempfile.mkstemp(dir=rundir, prefix=".meta.")
with os.fdopen(fd, "w") as f:
    json.dump(meta, f)
os.rename(tmp, os.path.join(rundir, "meta.json"))
PY
fi

# Parse DISPATCH_MODEL from hotswap output (new contract: tells caller which model ID
# the server actually serves for dispatch). This is the primary source of truth.
# For Rapid-MLX: DISPATCH_MODEL=spoof_id (claude-opus-5)
# For vllm-mlx: DISPATCH_MODEL=alias (qwen-3.8-operator)
# For mlx_lm: DISPATCH_MODEL=model_dir
DISPATCH_MODEL=$(echo "$LAUNCH_OUTPUT" | grep -o "DISPATCH_MODEL=[^[:space:]]*" | cut -d'=' -f2 | tail -1)

# Pick a spoof id THIS PORT ACTUALLY SERVES. hotswap REUSES an already-healthy server rather
# than relaunching, so the resolved port may be hosting a process started from an older config
# that predates a spoof_id change — handing it our newest preferred id would just 404:
#   {"detail":"The model `claude-opus-5` does not exist. Available models: `claude-opus-4-8`..."}
# Intersecting the configured preference list with /v1/models makes the launcher correct against
# servers of any vintage, with no restart required.
_served=$(curl -s --max-time 5 "http://localhost:$VLLM_PORT/v1/models" 2>/dev/null \
          | grep -oE '"id"[[:space:]]*:[[:space:]]*"[^"]*"' | sed -E 's/.*:[[:space:]]*"([^"]*)"/\1/' | tr '\n' ' ')
MODEL_SPOOF=""

# For Rapid-MLX, DISPATCH_MODEL is the spoof ID (only served model). Use it directly.
# For vllm-mlx, DISPATCH_MODEL is the alias; we still need a spoof ID for Claude Code.
# For mlx_lm, DISPATCH_MODEL is model_dir; not used for interactive sessions.
if { [ "$LA_CUR_SERVE" = "rapid" ] || [ "$LA_CUR_SERVE" = "omlx" ]; } && [ -n "$DISPATCH_MODEL" ]; then
    # Both serve exactly ONE id, the spoof, so the server's own answer is authoritative.
    MODEL_SPOOF="$DISPATCH_MODEL"
    echo "[i] $LA_CUR_SERVE: using DISPATCH_MODEL as spoof ID: $MODEL_SPOOF"
else
    # vllm-mlx or fallback: find a spoof ID from /v1/models
    for _cand in $(printf '%s' "$LA_CUR_SPOOF" | tr ',' ' '); do
        case " $_served " in *" $_cand "*) MODEL_SPOOF="$_cand"; break ;; esac
    done
    if [ -z "$MODEL_SPOOF" ]; then
        MODEL_SPOOF="${LA_CUR_SPOOF%%,*}"
        echo "⚠️  Port $VLLM_PORT advertises none of the configured spoof ids ($LA_CUR_SPOOF)."
        echo "    Served: ${_served:-<none>}"
        echo "    Falling back to '$MODEL_SPOOF'. If the session 404s, restart that server so it"
        echo "    picks up the current config (its ids are fixed at launch time)."
    fi
fi

# mlx_lm.server tiers (e.g. Llama-4) serve OpenAI-only under a path id — no Anthropic /v1/messages,
# so a direct interactive session can't reach them. They stay dispatch-only (curl / librarian-dispatch).
if [ "$LA_CUR_SERVE" = "mlx_lm" ]; then
    echo "ℹ️  $MODEL_ALIAS is dispatch-only (mlx_lm.server). Dispatch against port $VLLM_PORT with"
    echo "    model=\"$LA_CUR_DIR\" via curl / bin/librarian-dispatch.py."; exit 0
fi

# --- DIRECT routing (no proxy/relay): the backend (rapid-mlx, oMLX or vllm-mlx) serves the Anthropic
# /v1/messages endpoint itself, under the spoof id. All three expose it; mlx_lm.server does not.
export ANTHROPIC_BASE_URL="http://localhost:${VLLM_PORT}"    # NO /v1 — Claude Code appends /v1/messages
export ANTHROPIC_AUTH_TOKEN="local"                           # backend ignores auth; avoids the API-key prompt
export CLAUDE_IS_LOCAL="true"                                 # generic signal that this session is local
export LA_SESSION_LAUNCHER="launch-claude-agent.sh"            # names the launcher for plugin hooks (stop-hook gate)
# Queued-prompt Stop hook. ON unless the caller (csl `s`, or the env) turned it off.
# Exported explicitly so the hook sees an unambiguous value rather than inheriting one.
export LA_QUEUE_STOP_HOOK="${LA_QUEUE_STOP_HOOK:-0}"
export CLAUDE_CODE_MAX_OUTPUT_TOKENS="$LA_MAX_OUTPUT_TOKENS"   # bound worst-case turn time + stay under max_model_len
# Timeouts: Claude Code's defaults assume a fast cloud endpoint. A local 27B doing a big prefill over
# many tools routinely exceeds them, causing a "Request timed out" + retry-loop mid-session. Relax both
# for local sessions (see README "Timeouts"): API_TIMEOUT_MS = overall per-request cap (default 600000
# =10min); API_FORCE_IDLE_TIMEOUT=0 disables the 5-min "no bytes arrived yet" abort that a slow first
# token (long prefill) would otherwise trip before generation even starts.
export API_TIMEOUT_MS="$LA_API_TIMEOUT_MS"
export API_FORCE_IDLE_TIMEOUT=0
# THIRD guard, and the one that actually bit (diagnosed 2026-08-19). CLI 2.1.196 turned on a separate
# "streaming idle watchdog ... on by default for all providers — it aborts and retries when a response
# stream produces no events for 5 minutes". API_FORCE_IDLE_TIMEOUT=0 does NOT cover it, so a local
# session silently regained a ceiling: two 5-minute windows (abort + one retry) killed every turn at
# almost exactly 600s having emitted just 2 chunks, because a big prefill emits NOTHING while it runs.
# Observed on a real session: 8 turns dead at elapsed=600.0s / 2 chunks, while turns that got as far as
# emitting tokens survived to 689s. Because each dead turn still grew the context, it could never
# recover — a permanent retry loop, not slowness.
# Turning the watchdog off is safe here rather than reckless: API_TIMEOUT_MS above still caps the
# request, and vllm-mlx's own --timeout bounds it server-side, so a genuinely hung stream is still
# bounded. On a local model a silent multi-minute prefill is normal, not a hang.
export CLAUDE_ENABLE_STREAM_WATCHDOG=0

# SESSION ID GENERATION — create stable session ID before identity resolution.
# This ID persists across the transcript lifecycle and enables transition detection.
# Format: YYYYMMDD-HHMMSS-PID-alias-hash
_ts=$(date -u +"%Y%m%d-%H%M%S")
_pid=$$
_alias_hash=$(printf '%s' "${MODEL_ALIAS:-unknown}" | cksum | cut -d' ' -f1 | cut -c1-6)
LA_SESSION_ID="${_ts}-${_pid}-${_alias_hash}"
export LA_SESSION_ID

# 0.54.0 Task 10a: identity steps fail OPEN but never silently — stderr is captured to the
# identity log and ONE visible warning line names the failed step (the launch still proceeds).
fa_identity_log() { printf '%s\n' "${XDG_STATE_HOME:-$HOME/.local/state}/free-agents/identity-last.log"; }
fa_identity_run() {  # fa_identity_run <step-name> <cmd...> — prints stdout, warns on failure
    local step="$1"; shift
    local out rc logf
    logf="$(fa_identity_log)"
    mkdir -p "$(dirname "$logf")" 2>/dev/null
    out="$("$@" 2>>"$logf")"; rc=$?
    if [ "$rc" -eq 0 ]; then
        printf '%s' "$out"
    else
        echo "⚠ session identity: $step failed — see $(fa_identity_log)" >&2
    fi
    return 0
}

# SESSION IDENTITY RESOLUTION — emit deterministic identity for consumers
# (statusline, transcript marker, hooks). Must run AFTER endpoint is known.
if [ -x "$LAUNCH_DIR/la-session-identity.sh" ]; then
    SESSION_IDENTITY=$(fa_identity_run "la-session-identity.sh" "$LAUNCH_DIR/la-session-identity.sh")
    if [ -n "$SESSION_IDENTITY" ]; then
        export LA_SESSION_IDENTITY="$SESSION_IDENTITY"
        # Export individual fields for easy consumption by hooks/statusline
        LA_SESSION_KIND=$(printf '%s' "$SESSION_IDENTITY" | grep -o '"session_kind":"[^"]*"' | cut -d'"' -f4); export LA_SESSION_KIND
        LA_ACTUAL_MODEL=$(printf '%s' "$SESSION_IDENTITY" | grep -o '"actual_model_id":"[^"]*"' | cut -d'"' -f4); export LA_ACTUAL_MODEL
        LA_PROVIDER_DISPLAY=$(printf '%s' "$SESSION_IDENTITY" | grep -o '"provider_display":"[^"]*"' | cut -d'"' -f4); export LA_PROVIDER_DISPLAY
        LA_ACTUAL_MODEL_DISPLAY=$(printf '%s' "$SESSION_IDENTITY" | grep -o '"actual_model_display":"[^"]*"' | cut -d'"' -f4); export LA_ACTUAL_MODEL_DISPLAY
        LA_BANNER_MODEL_LABEL=$(printf '%s' "$SESSION_IDENTITY" | grep -o '"actual_model_display":"[^"]*"' | cut -d'"' -f4); export LA_BANNER_MODEL_LABEL
        LA_TRANSCRIPT_MARKER_VERSION=$(printf '%s' "$SESSION_IDENTITY" | grep -o '"transcript_marker_version":[0-9]*' | cut -d':' -f2); export LA_TRANSCRIPT_MARKER_VERSION
        LA_SESSION_KIND_EMOJI=$(printf '%s' "$SESSION_IDENTITY" | grep -o '"session_emoji":"[^"]*"' | cut -d'"' -f4); export LA_SESSION_KIND_EMOJI
        LA_SESSION_ID=$(printf '%s' "$SESSION_IDENTITY" | grep -o '"session_id":"[^"]*"' | cut -d'"' -f4); export LA_SESSION_ID
    fi
fi

# F3 (0.67.1): --priority must not self-approve through the env alone — also write the
# user-approved owners entry through the limiter's CLI. Runs only after LA_SESSION_ID is
# final (the identity block above may have replaced it); the env var alone grants nothing
# (bin/rate_limiter.py _owner_opts). Fail open: a limiter hiccup must not block the launch.
if [ "${LA_PRIORITY_REQUESTED:-0}" = "1" ]; then
    "$LAUNCH_DIR/rl-lane-owner-write.sh" || true
fi

# SESSION-IDENTITY MOD — model-weighted spinner words (mods/session-identity). The helper
# prints the mod folder only for a local/free session on a CLI with the mods API, so a gateway
# session never loads it. Runs BEFORE the settings generator, which switches spinnerVerbs to
# append (keeping Claude Code's own words for the turns the mod leaves alone) when it is on.
LA_MOD_DIR=$(fa_identity_run "la-mod-attach.sh" "$LAUNCH_DIR/la-mod-attach.sh")
if [ -n "$LA_MOD_DIR" ]; then
    # shellcheck disable=SC2097,SC2098  # exports the SAME value to the child; intentional
    LA_MODEL_SPINNER_WORDS="$(fa_identity_run "generate-local-settings.py --emit-model-words" \
        env LAUNCH_DIR="$LAUNCH_DIR" "$LAUNCH_DIR/generate-local-settings.py" \
        --emit-model-words --identity-json "${LA_SESSION_IDENTITY:-{\}}")"
    [ -n "$LA_MODEL_SPINNER_WORDS" ] || LA_MODEL_SPINNER_WORDS='[]'
    export LA_MODEL_SPINNER_WORDS
    LA_MOD_ATTACHED=1; export LA_MOD_ATTACHED
    CLAUDE_EXTRA_ARGS+=(--plugin-dir "$LA_MOD_DIR")
fi

# PER-SESSION SETTINGS — generate theme + spinner overlay for local sessions only.
# This creates a transient settings file passed via --settings, NOT written to user's
# persistent ~/.claude/settings.json. Only applied for local sessions (session_kind=local).
if [ "${LA_SESSION_KIND:-}" = "local" ] && [ -x "$LAUNCH_DIR/generate-local-settings.py" ]; then
    SETTINGS_FILE="$(
        la_mktemp_json "${TMPDIR:-/tmp}/local-agents-settings"
    )"
    chmod 600 "$SETTINGS_FILE"
    # shellcheck disable=SC2097,SC2098  # exports the SAME value to the child; intentional
    fa_identity_run "generate-local-settings.py --output" \
        env LA_SPOOF_MODEL_ID="$MODEL_SPOOF" LAUNCH_DIR="$LAUNCH_DIR" "$LAUNCH_DIR/generate-local-settings.py" \
        --identity-json "$LA_SESSION_IDENTITY" \
        --output "$SETTINGS_FILE" >/dev/null
    if [ -f "$SETTINGS_FILE" ] && [ -s "$SETTINGS_FILE" ]; then
        LA_SETTINGS_LAYERS+=("$SETTINGS_FILE")
    fi

    # THE THEME FILE the overlay's "theme":"custom:local-color" selects. Same convention as
    # remote-session.sh: a persistent, user-visible file in ~/.claude/themes, written only
    # when absent or changed, so a hand-edited colour survives until our content differs.
    LA_THEME_DIR="$HOME/.claude/themes"
    LA_THEME_FILE="$LA_THEME_DIR/local-color.json"
    # Slug renamed local-sky -> local-color: carry a hand-edited legacy theme file over once,
    # so a user's custom colour survives the rename (the legacy file is never deleted).
    if [ ! -f "$LA_THEME_FILE" ] && [ -f "$LA_THEME_DIR/local-sky.json" ]; then
        cp "$LA_THEME_DIR/local-sky.json" "$LA_THEME_FILE"
    fi
    if mkdir -p "$LA_THEME_DIR" 2>/dev/null; then
        # shellcheck disable=SC2097,SC2098  # exports the SAME value to the child; intentional
        LA_THEME_NEW="$(fa_identity_run "generate-local-settings.py --emit-theme-file" \
            env LAUNCH_DIR="$LAUNCH_DIR" "$LAUNCH_DIR/generate-local-settings.py" --emit-theme-file)"
        if [ -n "$LA_THEME_NEW" ]; then
            if [ ! -f "$LA_THEME_FILE" ] || [ "$LA_THEME_NEW" != "$(cat "$LA_THEME_FILE" 2>/dev/null)" ]; then
                printf '%s' "$LA_THEME_NEW" > "$LA_THEME_FILE" || true
            fi
        fi
    fi
fi

# SESSION NAME — DO NOT set at launch. Let Claude Code auto-generate the session name
# from the first prompt, then our UserPromptSubmit hook will prepend the prefix.
# This gives us: "<emoji> <model-alias> <auto-generated-name>"
# The hook reads LA_SESSION_KIND_EMOJI and MODEL_ALIAS from the environment.
# export LA_SESSION_KIND_EMOJI and MODEL_ALIAS already done above by identity resolver.
# SESSION_NAME="${LA_SESSION_KIND_EMOJI:-$SESSION_EMOJI_LOCAL} ${MODEL_ALIAS}"

# STARTUP BANNER — deliberately loud. A local session's identity used to be a couple of plain
# lines that the long waypoints banner buried, leaving no way to tell at a glance which model is
# actually driving the session. Box-drawing + emoji survive that noise.
_think_label=$([ "${THINK:-false}" = "true" ] && echo "ON 🧠" || echo "off")
cat <<BANNER

╔══════════════════════════════════════════════════════════════════════════╗
║  🖥️  LOCAL SESSION — inference runs on THIS MACHINE, \$0 per token         ║
╚══════════════════════════════════════════════════════════════════════════╝
   🤖 model    : ${MODEL_ALIAS}   (presenting as ${MODEL_SPOOF})
   ⚙️  backend  : ${BACKEND_DISPLAY}
   🎚️  effort   : ${EFFORT}
   🧠 thinking : ${_think_label}
   🔌 port     : ${VLLM_PORT}   →  ${ANTHROPIC_BASE_URL}
   📊 watch it : ${LAUNCH_DIR}/local-watch.sh --attach <session-pid>
   ⚠️  NOT the cloud model. Budget/cap warnings from hooks do not apply here.
──────────────────────────────────────────────────────────────────────────────
BANNER

# TRANSCRIPT MARKER — now handled by SessionStart hook (hooks/transcript-identity.py)
# which appends FREE_AGENTS_SESSION_IDENTITY_V{version}|<json> to the transcript file.
# This ensures transition markers on resume and idempotent SessionStart handling.
# The hook receives the transcript path via stdin and LA_SESSION_IDENTITY via env.

# --- prompt weight: keep the tool surface off the local model's prefill path -------------------
# The dominant cost of a local interactive turn is PREFILL, and tool definitions dominate the
# prompt. --strict-mcp-config drops the configured MCP servers' tools (measured on this stack:
# 99 -> 28 defs, ~46.9k -> ~23.9k tokens). Announce the choice either way: a silently missing MCP
# tool would look like a broken session instead of a deliberate speed trade.
STRICT_FLAG=""
case "${LA_STRICT_MCP:-true}" in
    true|1|yes)
        STRICT_FLAG="--strict-mcp-config"
        # --strict-mcp-config is all-or-nothing on its own, but it composes with --mcp-config: point
        # LA_MCP_CONFIG at a small JSON declaring only the servers worth their prefill (e.g. one that
        # supplies a search tool) and you get exactly those, instead of choosing between all and none.
        if [ -n "${LA_MCP_CONFIG:-}" ] && [ -f "$LA_MCP_CONFIG" ]; then
            STRICT_FLAG="$STRICT_FLAG --mcp-config $LA_MCP_CONFIG"
            echo "🪶 Lean prompt: only the MCP servers in $LA_MCP_CONFIG are loaded (all others excluded)."
        elif [ -n "${LA_MCP_CONFIG:-}" ]; then
            echo "⚠️  LA_MCP_CONFIG points at a missing file ($LA_MCP_CONFIG) — loading NO MCP servers."
            echo "🪶 Lean prompt: MCP servers excluded (--strict-mcp-config) — ~23k fewer prefill tokens/turn."
        else
            echo "🪶 Lean prompt: MCP servers excluded (--strict-mcp-config) — ~23k fewer prefill tokens/turn."
            echo "   MCP tools are NOT available in this session. Set LA_STRICT_MCP=false to keep them all,"
            echo "   or LA_MCP_CONFIG=<file.json> to keep only the ones you actually want."
        fi
        ;;
    *)
        echo "🐢 MCP servers included (LA_STRICT_MCP=false) — their tool definitions add ~23k tokens the"
        echo "   local model must prefill. Expect slower turns than a lean session."
        ;;
esac

# Built-in tools are the other half of the prompt, and --disallowedTools (unlike --allowedTools) drops
# their DEFINITIONS from the payload, not just their permission to run. Withhold the ones a local
# session cannot use anyway — see LA_DENY_TOOLS in config-lib.sh for the per-tool reasoning.
# Subagents (0.27.0): Agent/Workflow stay available in a local session. Their requests carry other
# claude-* model ids, which Rapid serves under its spoof id anyway, so they land on THIS server; the
# cap keeps parallel subagents (and ultracode fan-out) within the engine's slots instead of
# queueing extra sequences on one MLX engine.
export CLAUDE_CODE_MAX_CONCURRENT_SUBAGENTS="${LA_SUBAGENT_MAX_CONCURRENT:-${LA_RAPID_MAX_NUM_SEQS:-2}}"
export CLAUDE_CODE_SUBAGENT_MODEL="${CLAUDE_CODE_SUBAGENT_MODEL:-$MODEL_SPOOF}"

case ",${LA_DENY_TOOLS:-}," in
    *,Agent,*) echo "🤖 Subagents: Agent withheld by LA_DENY_TOOLS (your config)." ;;
    *) echo "🤖 Subagents: Agent + Workflow on this server, at most $CLAUDE_CODE_MAX_CONCURRENT_SUBAGENTS in parallel." ;;
esac
DENY_FLAG=""
if [ -n "${LA_DENY_TOOLS:-}" ]; then
    DENY_FLAG="--disallowedTools $LA_DENY_TOOLS"
    _deny_n=$(printf '%s' "$LA_DENY_TOOLS" | tr ',' '\n' | grep -c .)
    echo "🚫 Withholding $_deny_n built-in tool definitions this session (LA_DENY_TOOLS)."
    echo "   They are absent, not merely denied — that is the point (a definition costs prefill even"
    echo "   when unused). Set LA_DENY_TOOLS= (empty) in your config to send the full tool surface."
fi

# Local-model behavior is maintained as a data template rather than embedded
# launcher prose. The file is read, never sourced or executed.
AGENT_PROMPT=$(cat "$LA_AGENT_PROMPT_FILE")
AGENT_PROMPT=${AGENT_PROMPT//__LA_MODEL_ALIAS__/$MODEL_ALIAS}
AGENT_PROMPT=${AGENT_PROMPT//__LA_MODEL_SPOOF__/$MODEL_SPOOF}
AGENT_PROMPT=${AGENT_PROMPT//__LA_BACKEND__/$BACKEND}
AGENT_PROMPT=${AGENT_PROMPT//__LA_CURRENT_PORT__/$VLLM_PORT}
AGENT_PROMPT=${AGENT_PROMPT//__LA_PORT_START__/$LA_PORT_START}
AGENT_PROMPT=${AGENT_PROMPT//__LA_PORT_MAX__/$LA_PORT_MAX}
AGENT_PROMPT=${AGENT_PROMPT//__LA_HOTSWAP_PATH__/$LAUNCH_DIR\/local-llm-hotswap.sh}

if printf '%s' "$AGENT_PROMPT" | grep -Eq '__LA_[A-Z0-9_]+__'; then
    echo "❌ Unresolved placeholder in local agent prompt: $LA_AGENT_PROMPT_FILE"
    exit 1
fi

# SHARED shipping/verification rules, appended from ONE file that the remote launcher reads
# too. These are lane-independent (they are about how to verify and ship work, not about
# local vs remote), so keeping them in a single file is what stops the two prompts drifting.
# Deliberately INLINED rather than pointed at: a weaker model reliably ignores a "go read
# this file" instruction, and these rules exist because such models skipped exactly these
# steps. Hard-fail rather than continue silently: a session launched WITHOUT them looks
# identical to one with them until it ships something broken.
: "${LA_SHARED_RULES_FILE:=$LAUNCH_DIR/../config/shared-agent-shipping-rules.txt}"
if [ -r "$LA_SHARED_RULES_FILE" ]; then
    AGENT_PROMPT="$AGENT_PROMPT

$(cat "$LA_SHARED_RULES_FILE")"
else
    echo "❌ Shared agent rules file is not readable: $LA_SHARED_RULES_FILE"
    exit 1
fi

echo "🧾 Local agent prompt: $LA_AGENT_PROMPT_FILE ($(printf '%s' "$AGENT_PROMPT" | wc -c | tr -d ' ') bytes)"

# Optional per-machine additions from config (only if set):
[ -n "${LA_MEMORY_DIR:-}" ] && AGENT_PROMPT="$AGENT_PROMPT Your Claude Code auto-memory lives at ${LA_MEMORY_DIR} — read from there, don't guess memory paths."
[ -n "${LA_COUNCIL_NOTE:-}" ] && AGENT_PROMPT="$AGENT_PROMPT ${LA_COUNCIL_NOTE}"

# Log which model drives this session (the spoof id is shared across tiers, so the alias lives here).
mkdir -p "$HOME/.claude/logs"
if [ "${LA_BLIND_AUTO:-0}" = "1" ] && [ "$LA_AUTO_MODE" = "1" ]; then _LA_MODE="auto (blind)"
elif [ "$LA_AUTO_MODE" = "1" ]; then _LA_MODE="auto (classifier)"
else _LA_MODE="direct"; fi
echo "$(date '+%Y-%m-%d %H:%M:%S')  alias=$MODEL_ALIAS  spoof=$MODEL_SPOOF effort=$EFFORT  backend=$BACKEND  declared=$BACKEND_DECLARED  vllm_port=$VLLM_PORT  mode=$_LA_MODE" >> "$HOME/.claude/logs/local-agents-sessions.log"

# Boxed headline — matches the remote picker's style
_session_emoji="${LA_SESSION_KIND_EMOJI:-$SESSION_EMOJI_LOCAL}"
echo "╔══════════════════════════════════════════════════════════╗"
printf '║  %s Local Session: %-41s ║\n' "$_session_emoji" "$MODEL_ALIAS"
printf '║  backend=%-20s effort=%-6s mode=%-10s  ║\n' "$BACKEND" "$EFFORT" "$_LA_MODE"
echo "╠══════════════════════════════════════════════════════════╣"
echo "$_session_emoji Session engine: $MODEL_ALIAS  (direct; logged to ~/.claude/logs/local-agents-sessions.log)"
# State the traffic posture out loud. A suppression the user cannot see is indistinguishable from one
# that silently stopped working, and this one has no other visible symptom.
if [ "$LA_TELEMETRY" = "0" ]; then
    echo "$EMOJI_TELEMETRY_OFF Telemetry: OFF — no nonessential outbound traffic (LA_TELEMETRY=1 restores stock behaviour)"
else
    echo "$EMOJI_TELEMETRY_ON Telemetry: ON — stock Claude Code reporting and update checks are active"
fi

# Record WHICH transcript this session writes, so watchers never have to guess it.
# Why the launcher and not the watcher: Claude Code exposes no session id on the process, and it
# does NOT hold a lasting file handle on its .jsonl (measured 2026-08-18: lsof on a live `claude`
# shows ZERO jsonl handles across repeated samples), so the old lsof correlation in local-watch.sh
# could never resolve a running session. Content-matching is worse than useless from a supervising
# session, because watching a log copies the watched session's prompts into the WATCHER's own
# transcript. The launcher is the one uncontaminated observer: it knows its own start instant and
# cwd, so the first transcript appearing in this project dir afterwards is this session's.
# Fully detached and best-effort — every failure is swallowed, so it can never affect the session.
# Publish the PORT immediately too (the transcript only appears on turn 1, but a watcher can start
# tailing engine health right away). Keyed by the same pid, so `local-watch.sh --attach <pid>` can
# find both halves of one session without guessing. NOTE this works because csl/`exec` REPLACES the
# shell with the launcher, so $$ here is the very pid a watcher will see in pgrep.
printf '%s\n' "$VLLM_PORT" > "$HOME/.claude/logs/local-agents-session-$$.port" 2>/dev/null || true

_LA_SIDECAR="$HOME/.claude/logs/local-agents-session-$$.transcript"
(
  _la_proj="$HOME/.claude/projects/$(pwd | sed 's/[^a-zA-Z0-9]/-/g')"
  # FIXED 2026-08-22: this used `find -newer <marker>`, which matches any transcript MODIFIED since
  # launch — so with a second local session already live, that session's constantly-appended
  # transcript won the race and this sidecar pointed a watcher at the WRONG session (observed:
  # --attach on the deepseek launcher showed the qwen session). Track NEW FILES instead: snapshot
  # the set that exists now, then accept only a path that was not in it.
  _la_before=$(mktemp -t la-before) || exit 0
  find "$_la_proj" -maxdepth 1 -name '*.jsonl' 2>/dev/null | sort > "$_la_before"
  # Poll for up to ~20 min: the .jsonl is created on the FIRST TURN, not at startup (measured gap
  # of 8.5 min on a real session), so a short window would miss it on a slow local model.
  _la_i=0
  while [ "$_la_i" -lt 600 ]; do
    _la_new=$(find "$_la_proj" -maxdepth 1 -name '*.jsonl' 2>/dev/null | sort | comm -13 "$_la_before" - | head -1)
    if [ -n "$_la_new" ]; then printf '%s\n' "$_la_new" > "$_LA_SIDECAR"; break; fi
    _la_i=$((_la_i+1)); sleep 2
  done
  rm -f "$_la_before"
) >/dev/null 2>&1 &
# Drop sidecars whose launcher is gone, so the dir does not grow without bound.
for _la_old in "$HOME"/.claude/logs/local-agents-session-*.transcript "$HOME"/.claude/logs/local-agents-session-*.port; do
  [ -e "$_la_old" ] || continue
  _la_pid=${_la_old##*-session-}; _la_pid=${_la_pid%.transcript}; _la_pid=${_la_pid%.port}
  case "$_la_pid" in ''|*[!0-9]*) continue;; esac
  kill -0 "$_la_pid" 2>/dev/null || rm -f "$_la_old"
done

# --permission-mode: auto when LA_AUTO_MODE=1 (set by the CSL triple-toggle), acceptEdits otherwise.
# In Auto Mode, unresolved consequential calls are judged by the separate classifier.
# The classifier follows the local Anthropic endpoint. Segmented transcripts are enabled
# above so repeated long-context decisions can expose stable cache boundaries; routing
# locally is not itself proof that the backend reuses those boundaries.
#
# CSL triple-toggle maps to these env vars:
#   state=0 (blind-trust)  → LA_AUTO_MODE=1 LA_BLIND_AUTO=1
#   state=1 (classifier)   → LA_AUTO_MODE=1 LA_BLIND_AUTO=0
#   state=2 (off)          → LA_AUTO_MODE=0
#
# BLIND-TRUST MODE (LA_BLIND_AUTO=1, LA_AUTO_MODE=1): auto mode with NO classifier in the loop.
# Every consequential call is routed directly to auto without waiting for classifier approval.
# The launcher NEVER boots a classifier server or verifies classifier readiness in this mode —
# that is the whole point. This is the DEFAULT state because the genuine classifier path is not
# yet reliable; blind-trust gives auto-mode behaviour immediately.
#
# Guard: LA_BLIND_AUTO=1 requires LA_AUTO_MODE=1. If someone passes LA_BLIND_AUTO=1 without
# LA_AUTO_MODE, refuse rather than silently picking acceptEdits — that would contradict the user's
# intent (blind-trust IS an auto-mode variant, not a subset of acceptEdits).
if [ "${LA_BLIND_AUTO:-0}" = "1" ] && [ "$LA_AUTO_MODE" != "1" ]; then
    echo "ERROR: LA_BLIND_AUTO=1 requires LA_AUTO_MODE=1. Set auto mode (CSL_AUTO_MODE_STATE=0 or 1, or 'a'/'b' in csl) first." >&2
    exit 2
fi
# BLIND-TRUST MODE (LA_BLIND_AUTO=1, LA_AUTO_MODE=1): use bypassPermissions to BYPASS the cloud classifier
# entirely. This is the measured winner from blind_trust_mechanism_probe.py (C1: 0 classifier requests).
# The old LA_CLASSIFIER_CMD mechanism was never read by Claude Code (0 occurrences in binary).
BLIND_TRUST_SETTINGS_FILE=""
# LA_GH_RELEASE_DENIED=1 only where the deny entry is really installed (blind-trust + the
# setting): rtc-ship reads it — the deny rule alone misses `gh release create` inside a script
export LA_GH_RELEASE_DENIED=0
if [ "${LA_AUTO_MODE:-0}" = "1" ] && [ "${LA_BLIND_AUTO:-0}" = "1" ]; then
    _PERM_MODE="bypassPermissions"
    _AUTO_MODE_APPEND="You are running in LOCAL auto mode with blind-trust (bypassPermissions + DESTRUCTIVE_DENY). Every consequential action is allowed without waiting for a safety check."
    # Generate settings via the single source of truth (blind-trust-settings.py)
    BLIND_TRUST_SETTINGS_FILE="${TMPDIR:-/tmp}/claude-blind-trust-settings-local-$$.json"
    # Resolve allowlist files: user file in ~/.claude/launch-profiles/ if exists, else shipped example
    _MASTER_ALLOWLIST_FILE="$HOME/.claude/launch-profiles/allowlist-master.json"
    if [ ! -f "$_MASTER_ALLOWLIST_FILE" ]; then
        _MASTER_ALLOWLIST_FILE="$LAUNCH_DIR/../config/launch-profiles/allowlist-master.example.json"
        echo "📋 Using example allowlist-master (copy to ~/.claude/launch-profiles/ to customize)" >&2
    fi
    _PROFILE_ALLOWLIST_FILE="${LA_CLAUDE_SETTINGS:-$HOME/.claude/launch-profiles/lean-local-general.json}"
    if [ ! -f "$_PROFILE_ALLOWLIST_FILE" ]; then
        _PROFILE_ALLOWLIST_FILE="$LAUNCH_DIR/../config/launch-profiles/lean-local-general.example.json"
        echo "📋 Using example lean-local-general (copy to ~/.claude/launch-profiles/ to customize)" >&2
    fi
    MCP_FLAG=()
    [ "${LA_ENABLE_MCP:-0}" = "1" ] && MCP_FLAG=(--enable-mcp)
    EXTRA_BT_FLAGS=()
    if [ "${LA_DENY_GH_RELEASE:-0}" = "1" ]; then
        EXTRA_BT_FLAGS+=(--deny-gh-release)
        export LA_GH_RELEASE_DENIED=1
        echo "🚫 releases: blocked — rtc-ship stops after the tag (\"Always block Github releases in blind-trust mode\")" >&2
    fi
    # No classifier-capable local model installed -> hide native auto mode from the
    # Shift+Tab cycle (bypass stays reachable; auto cannot be cycled into a dead
    # classifier). Same resolver that picks the default classifier model.
    if ! bash "$LAUNCH_DIR/local-classifier-default.sh" --dir-only >/dev/null 2>&1; then
        EXTRA_BT_FLAGS+=(--disable-auto-mode)
        echo "⚠️ No classifier-capable local model installed — auto mode hidden from the cycle; blind-trust + deny list active." >&2
    fi
    python3 "$LAUNCH_DIR/blind-trust-settings.py" \
        --master "$_MASTER_ALLOWLIST_FILE" \
        --profile "$_PROFILE_ALLOWLIST_FILE" \
        --out "$BLIND_TRUST_SETTINGS_FILE" \
        "${MCP_FLAG[@]}" \
        "${EXTRA_BT_FLAGS[@]}" \
        --mechanism bypass || {
        echo "❌ Failed to generate blind-trust settings" >&2; exit 1; }
    LA_SETTINGS_BASE="$BLIND_TRUST_SETTINGS_FILE"
    echo "🔌 Blind-trust mode: bypassPermissions + DESTRUCTIVE_DENY (no classifier, measured 0 calls)"
else
    _PERM_MODE="acceptEdits"
    _AUTO_MODE_APPEND=""
fi
# --append-system-prompt with auto mode to remind the session of its mode (no-op in acceptEdits).
if [ -n "$_AUTO_MODE_APPEND" ]; then
    CLAUDE_EXTRA_ARGS+=(--append-system-prompt "$_AUTO_MODE_APPEND")
fi

# Startup announcement for local sessions — shows route and real model at a glance.
# This is a bounded experiment; if placement is unreliable, status line and session
# title remain the authoritative surfaces.
if [ "${LA_SESSION_KIND:-}" = "local" ]; then
    printf '%s Local inference session — %s (via %s)\n' "$SESSION_EMOJI_LOCAL" "${MODEL_ALIAS}" "${BACKEND_DISPLAY}"
fi

# FOLD THE SETTINGS into one file (see LA_SETTINGS_LAYERS above). merge-settings.py keeps
# blind-trust's permissions/sandbox (deny is a union, never dropped) and lets each later layer
# win for everything else, so the theme and spinner overlay survive alongside bypass mode.
LA_SETTINGS_FINAL="$LA_SETTINGS_BASE"
for _layer in ${LA_SETTINGS_LAYERS[@]+"${LA_SETTINGS_LAYERS[@]}"}; do
    if [ -z "$LA_SETTINGS_FINAL" ]; then
        LA_SETTINGS_FINAL="$_layer"
        continue
    fi
    _merged="$(la_mktemp_json "${TMPDIR:-/tmp}/local-agents-merged-settings")"
    chmod 600 "$_merged"
    if python3 "$LAUNCH_DIR/merge-settings.py" --base "$LA_SETTINGS_FINAL" --overlay "$_layer" \
        --output "$_merged" 2>/dev/null && [ -s "$_merged" ]; then
        LA_SETTINGS_FINAL="$_merged"
    else
        echo "⚠️  could not merge settings layer $_layer; continuing without it" >&2
    fi
done
[ -n "$LA_SETTINGS_FINAL" ] && CLAUDE_EXTRA_ARGS+=(--settings "$LA_SETTINGS_FINAL")

# headless: -p --output-format json (+ quiet-by-default persistence) ride before the prompt.
if [[ "$HD_ACTIVE" == "1" ]]; then
    CLAUDE_EXTRA_ARGS+=(-p --output-format json)
    if [[ "${LA_HEADLESS_RESUMABLE:-0}" != "1" ]]; then
        CLAUDE_EXTRA_ARGS+=(--no-session-persistence)
    fi
fi
# The first prompt rides as claude's positional initial prompt, BEFORE the claude-flag
# passthrough; its CONTENT reaches claude, never the file path (C0 rule).
if [[ -n "${PROMPT_FILE:-}" ]]; then
    CLAUDE_EXTRA_ARGS+=("$(<"$PROMPT_FILE")")
elif [[ -n "${PROMPT_TEXT:-}" ]]; then
    CLAUDE_EXTRA_ARGS+=("$PROMPT_TEXT")
fi

if [[ "$HD_ACTIVE" == "1" ]]; then
    # headless: claude's stdout IS result.json; stdin is /dev/null so the run never blocks
    # on a TTY read. rc is captured IMMEDIATELY after the launch.
    la_memguard_claude "$BACKEND" "$VLLM_PORT" "$MODEL_ALIAS" -- --model "$MODEL_SPOOF" $EFFORT_FLAG $STRICT_FLAG $DENY_FLAG --permission-mode "$_PERM_MODE" --append-system-prompt "$AGENT_PROMPT" "${CLAUDE_EXTRA_ARGS[@]}" ${CLAUDE_PASSTHRU[@]+"${CLAUDE_PASSTHRU[@]}"} \
        > "$HD_RUNDIR/result.json" 2>>"$HD_RUNDIR/log" < /dev/null
    _hd_launch_rc=$?
    _hd_finish "$_hd_launch_rc"
    exit "$_hd_launch_rc"   # the R3 exit trap still releases the server hold
fi
la_memguard_claude "$BACKEND" "$VLLM_PORT" "$MODEL_ALIAS" -- --model "$MODEL_SPOOF" $EFFORT_FLAG $STRICT_FLAG $DENY_FLAG --permission-mode "$_PERM_MODE" --append-system-prompt "$AGENT_PROMPT" "${CLAUDE_EXTRA_ARGS[@]}" ${CLAUDE_PASSTHRU[@]+"${CLAUDE_PASSTHRU[@]}"}
