#!/usr/bin/env bash
# local-session.sh — canonical direct launcher for LOCAL sessions.
# Provides both direct alias launch and no-arg picker entry point.
#
# Usage:
#   local-session.sh                      # session picker, Local screen (Quit, no Back)
#   local-session.sh <alias> [effort]     # launch that local agent directly
#   local-session.sh --help               # show this help
#   local-session.sh --dry-run <alias>    # show plan without launching
#   local-session.sh --inventory          # machine-readable roster for picker (TSV)
#
# Environment:
#   CSL_SELF              override csl path (default: bin/csl)
#   CSL_DIR               override bin directory
#   LA_ENABLE_MCP=1       Enable MCPs for this session (default: 0)
set -uo pipefail

SCRIPT_DIR="$(cd "$(dirname "$(readlink -f "${BASH_SOURCE[0]}" 2>/dev/null || echo "${BASH_SOURCE[0]}")")" && pwd)"

usage() {
    cat <<'HELP'
local-session.sh — launch a LOCAL Claude Code session (MLX inference on this machine)

Usage:
  local-session.sh                      # Local Session Picker directly (Quit, no Back)
  local-session.sh <alias> [effort]     # Direct launch (no picker)
  local-session.sh --help               # Show this help
  local-session.sh --dry-run <alias> [effort]  # Validate and show plan, don't launch
  local-session.sh --inventory          # Print session-capable local models as TSV

Positional arguments:
  <alias>          Model alias from config (e.g., qwen-3.8-operator, qwen-3.8-thinking)
                   Role names also accepted: operator, reasoner, validator, utility
  [effort]         Optional: low | medium | high | xhigh | max (overrides config default)

Flags:
  --help                  Show this help and exit
  --dry-run               Validate config, show resolved model/backend/effort/port, do NOT launch
  --dry-run-skip-preflight  Dry-run without RAM preflight (quick config inspection)
  --enable-mcp            Enable MCP tools in blind-trust auto mode (sets LA_ENABLE_MCP=1)
  --temperature VALUE     Set sampling temperature 0.0-2.0 (passed to Rapid-MLX as --default-temperature)
  --inventory             Print session-capable local models as TSV for the picker, then exit
  [claude-flags…]         After the alias/effort, flags go to claude verbatim (a leading --
                          is dropped): -r/--resume [id], -c/--continue, --fork-session,
                          --session-id <uuid>, -n/--name <name>, --add-dir <dirs…>,
                          -w/--worktree [name], --from-pr [value], --agent <agent>,
                          -d/--debug [filter], --verbose. Refused - the launcher sets these
                          itself: --model, --settings, --permission-mode, --tools,
                          --system-prompt(-file), --append-system-prompt(-file),
                          --strict-mcp-config, --mcp-config, --plugin-dir,
                          --dangerously-skip-permissions. Resume is folder-scoped.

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
  LA_THINKING_OVERRIDE=true|false   Session thinking toggle (picker `j`): beats the alias's
                                    configured thinking; unset = the alias value stands

Examples:
  local-session.sh
  local-session.sh qwen-3.8-operator
  local-session.sh operator high
  local-session.sh --dry-run qwen-3.8-thinking max
  local-session.sh --dry-run-skip-preflight qwen-3.8-operator
  local-session.sh --enable-mcp qwen-3.8-operator
  local-session.sh --temperature 0.7 qwen-3.8-operator

HELP
}

# --help is static text and is answered BEFORE la_load_config (2026-11-03): loading first made
# --help fail without a config, and under heavy load it ran past the help sweep's 15 s alarm.
# Same any-position semantics as the argument loop below. Test: tests/test_local_session_help_first.sh
for _arg in "$@"; do
    case "$_arg" in -h|--help) usage; exit 0 ;; esac
done

# Source config and shared emoji
# shellcheck source=/dev/null
. "$SCRIPT_DIR/../config/config-lib.sh"
# shellcheck source=/dev/null
. "$SCRIPT_DIR/../config/emoji.sh"
la_load_config || exit 2

# ---- argument parsing (BEFORE any work — --help must never launch anything) ----
ALIAS=""
EFFORT_OVERRIDE=""
CLAUDE_PASSTHRU=()
DRY_RUN=0
INVENTORY=0
LA_TEMPERATURE=""

while [[ $# -gt 0 ]]; do
    case "$1" in
        -h|--help)        usage; exit 0 ;;
        --dry-run)        DRY_RUN=1; shift ;;
        --dry-run-skip-preflight)
            DRY_RUN=1
            export LA_DRY_RUN_SKIP_PREFLIGHT=1
            shift ;;
        --enable-mcp)     export LA_ENABLE_MCP=1; shift ;;
        --inventory)      INVENTORY=1; shift ;;
        --temperature)    [[ $# -ge 2 ]] || { echo "local-session.sh: --temperature needs a value (0.0-2.0)" >&2; exit 2; }
                          LA_TEMPERATURE="$2"; shift 2 ;;
        --)               shift; if [[ $# -gt 0 ]]; then CLAUDE_PASSTHRU=("$@"); fi; break ;;
        -?*)              if [[ -z "$ALIAS" ]]; then
                              echo "local-session.sh: unrecognised option: $1; use --help" >&2; exit 2
                          fi
                          # After the alias, an unrecognised flag is a claude flag: forward
                          # everything that remains (the launcher's gate vets it).
                          CLAUDE_PASSTHRU=("$@"); break ;;
        *)                if [[ -z "$ALIAS" ]]; then ALIAS="$1"
                          elif [[ -z "$EFFORT_OVERRIDE" ]]; then
                              case "$1" in
                                  low|medium|high|xhigh|max) EFFORT_OVERRIDE="$1" ;;
                                  *) CLAUDE_PASSTHRU=("$@"); break ;;
                              esac
                          else
                              CLAUDE_PASSTHRU=("$@"); break
                          fi
                          shift ;;
    esac
done

# Refuse launcher-owned claude flags HERE too, so a dry run never plans a launch the
# gate would reject (the launcher runs the same gate again at exec time).
if [ ${#CLAUDE_PASSTHRU[@]} -gt 0 ]; then
    . "$SCRIPT_DIR/fa-claude-flags.sh"
    fa_claude_flags_check local-session ${CLAUDE_PASSTHRU[@]+"${CLAUDE_PASSTHRU[@]}"} || exit $?
fi

# Validate temperature if provided
if [[ -n "$LA_TEMPERATURE" ]]; then
    if ! python3 -c "import sys; v=float(sys.argv[1]); sys.exit(0 if 0.0<=v<=2.0 else 1)" "$LA_TEMPERATURE" 2>/dev/null; then
        echo "local-session.sh: --temperature must be a number 0.0-2.0, got '$LA_TEMPERATURE'" >&2
        exit 2
    fi
    export LA_TEMPERATURE
fi

# Handle inventory mode - output TSV for picker
if [[ $INVENTORY -eq 1 ]]; then
    # TSV: alias, backend, configured effort, roles, explicit family
    # First, registered aliases
    for a in "${LA_ALIASES[@]}"; do
        case "${LA_SERVE[$a]:-}" in
            rapid|vllm|omlx)
                la_on_disk "$a" || continue
                printf '%s\t%s\t%s\t%s\t%s\n' "$a" "$(la_serve_display "$a")" "${LA_EFFORT[$a]:-}" \
                  "$(la_roles_for_alias "$a")" ""
                ;;
        esac
    done
    # Then, auto-scanned models (on-disk but not registered)
    while IFS= read -r folder; do
        [[ -n "$folder" ]] || continue
        # Generate a sanitized alias from folder name
        alias=$(printf '%s' "$folder" | sed 's/[^a-zA-Z0-9_-]/-/g')
        # Skip if this folder is already registered under any alias
        registered=0
        for a in "${LA_ALIASES[@]}"; do
            if [[ "${LA_SUBDIR[$a]:-}" == "$folder" ]]; then
                registered=1
                break
            fi
        done
        [[ "$registered" == "1" ]] && continue
        # Output auto-scanned entry: alias, backend, effort, roles, family
        printf '%s\t%s\t%s\t%s\t%s\n' "$alias" "rapid (auto)" "medium" "auto-scanned" "$folder"
    done < <(la_auto_scan_models)
    exit 0
fi

# If no alias given, delegate to the shared picker at Local screen as DIRECT ROOT
if [[ -z "$ALIAS" ]]; then
    if [[ ! -t 0 || ! -t 1 ]]; then
        echo "local-session.sh: no alias given and no terminal for the picker; pass an alias or use csl." >&2
        exit 2
    fi
    exec "$SCRIPT_DIR/session-picker" local
fi

# Resolve alias - accept role names as aliases
case "$ALIAS" in
    operator|reasoner|validator|utility)
        # Find alias by role
        for a in "${LA_ALIASES[@]}"; do
            roles="$(la_roles_for_alias "$a")"
            if [[ "$roles" == *"$ALIAS"* ]]; then
                ALIAS="$a"
                break
            fi
        done
        ;;
esac

# Validate alias exists and is session-capable
if [[ -z "${LA_SERVE[$ALIAS]:-}" ]]; then
    echo "local-session.sh: unknown alias: $ALIAS" >&2
    la_aliases_help >&2
    exit 2
fi
case "${LA_SERVE[$ALIAS]}" in
    rapid|vllm|omlx) ;;
    *) echo "local-session.sh: alias '$ALIAS' is not session-capable (serve=${LA_SERVE[$ALIAS]:-none})" >&2; exit 2 ;;
esac
la_on_disk "$ALIAS" || { echo "local-session.sh: model '$ALIAS' is not on disk" >&2; exit 1; }

# Apply effort override if given
if [[ -n "$EFFORT_OVERRIDE" ]]; then
    case "$EFFORT_OVERRIDE" in
        low|medium|high|xhigh|max) LA_EFFORT["$ALIAS"]="$EFFORT_OVERRIDE" ;;
        *) echo "local-session.sh: invalid effort '$EFFORT_OVERRIDE'; use low|medium|high|xhigh|max" >&2; exit 2 ;;
    esac
fi

# Apply session profile using the unified precedence hierarchy:
# 1. Explicit per-session override (LA_SESSION_AUTO_COMPACT)
# 2. Explicit per-model local override (LA_MODEL_AUTOCOMPACT_OVERRIDE)
# 3. Catalogue extended context (if LA_USE_EXTENDED_CONTEXT=1)
# 4. Catalogue native context (from derived PSV)
# 5. LA_MAX_MODEL_LEN fallback
_apply_session_profile() {
    local alias="$1"
    local use_extended="${LA_USE_EXTENDED_CONTEXT:-false}"

    # Use the new unified precedence functions from config-lib.sh
    local autocompact
    autocompact="$(la_get_autocompaction "$alias" "$use_extended" 2>/dev/null || true)"
    if [ -n "$autocompact" ]; then
        export LA_AUTO_COMPACT_WINDOW="$autocompact"
        return
    fi

    # Final fallback: derive from LA_MAX_MODEL_LEN
    if [ "${LA_MAX_MODEL_LEN:-0}" -ge 100000 ]; then
        local fallback_floor=$(( (LA_MAX_MODEL_LEN / 100000) * 100000 ))
        if [ "$fallback_floor" -gt 1000000 ]; then
            fallback_floor=1000000
        fi
        export LA_AUTO_COMPACT_WINDOW="$fallback_floor"
    fi
}
_apply_session_profile "$ALIAS"

# Resolve the session thinking override (waypoint fa-thinking-toggle): the picker's choice
# beats the alias's configured value. One place, so dry-run shows what a launch would get.
LOCAL_THINK_RESOLVED="${LA_THINK[$ALIAS]:-false}"
LOCAL_THINK_NOTE=""
case "${LA_THINKING_OVERRIDE:-}" in
    true|false)
        LOCAL_THINK_RESOLVED="$LA_THINKING_OVERRIDE"
        LOCAL_THINK_NOTE=" (override: LA_THINKING_OVERRIDE=$LA_THINKING_OVERRIDE, alias config: ${LA_THINK[$ALIAS]:-?})"
        ;;
    "") ;;
    *) echo "local-session.sh: ignoring invalid LA_THINKING_OVERRIDE '$LA_THINKING_OVERRIDE' (use true|false)" >&2 ;;
esac

# DRY-RUN: show plan and exit
if [[ $DRY_RUN -eq 1 ]]; then
    echo "=== DRY RUN — local-session.sh configuration ==="
    echo "Alias: $ALIAS"
    echo "Backend: $(la_serve_display "$ALIAS")"
    echo "Effort: ${LA_EFFORT[$ALIAS]:-?}"
    echo "Thinking: $LOCAL_THINK_RESOLVED$LOCAL_THINK_NOTE"
    roles="$(la_roles_for_alias "$ALIAS")"
    [ -n "$roles" ] && echo "Roles: $roles" || echo "Roles: untagged"
    # Show precedence chain
    use_extended="${LA_USE_EXTENDED_CONTEXT:-false}"
    ac=$(la_get_autocompaction "$ALIAS" "$use_extended" 2>/dev/null || true)
    ctx=$(la_get_effective_context "$ALIAS" "$use_extended" 2>/dev/null || true)
    if [ -n "$ctx" ]; then
        echo "Effective context (precedence): $ctx"
    fi
    if [ -n "$ac" ]; then
        echo "Autocompaction (precedence): $ac"
    fi
    manifest_json="$(la_load_manifest "$ALIAS")"
    if [ -n "$manifest_json" ]; then
        effective="$(la_manifest_effective_context "$manifest_json" 2>/dev/null || echo "")"
        autocompact="$(la_manifest_autocompaction "$effective" 2>/dev/null || echo "")"
        if [ -n "$effective" ]; then
            echo "Manifest effective context: $effective"
            [ -n "$autocompact" ] && echo "Manifest autocompaction: $autocompact"
        fi
    fi
    echo "Autocompaction window: ${LA_AUTO_COMPACT_WINDOW:-<none>}"
    echo "Use extended context: $use_extended"
    echo "Auto-mode: $([ "${LA_AUTO_MODE:-0}" = "1" ] && echo "ON" || echo "OFF")"
    echo "Blind-trust: $([ "${LA_BLIND_AUTO:-0}" = "1" ] && echo "ON" || echo "OFF")"
    echo "Telemetry: $([ "${LA_TELEMETRY:-0}" = "1" ] && echo "ON" || echo "OFF")"
    echo "Stop hook: $([ "${LA_QUEUE_STOP_HOOK:-0}" = "1" ] && echo "ON" || echo "OFF")"
    echo "MCPs: $([ "${LA_ENABLE_MCP:-0}" = "1" ] && echo "ENABLED" || echo "DISABLED")"
    echo "Temperature   : ${LA_TEMPERATURE:-<model default>}"
    echo "Launcher: $SCRIPT_DIR/launch-claude-agent.sh"
    if [ "${#CLAUDE_PASSTHRU[@]}" -gt 0 ]; then
        printf 'claude flags :'
        for _claude_flag in ${CLAUDE_PASSTHRU[@]+"${CLAUDE_PASSTHRU[@]}"}; do
            printf ' %q' "$_claude_flag"
        done
        printf '\n'
    else
        echo "claude flags : (none)"
    fi
    exit 0
fi

# Direct launch - delegate to launch-claude-agent.sh
# LA_TEMPERATURE (exported above) reaches the launcher and hotswap through the environment; the
# launcher takes its options only BEFORE the alias, so it is not appended to this argv.
exec "$SCRIPT_DIR/launch-claude-agent.sh" "$ALIAS" "${LA_EFFORT[$ALIAS]}" ${CLAUDE_PASSTHRU[@]+"${CLAUDE_PASSTHRU[@]}"}
