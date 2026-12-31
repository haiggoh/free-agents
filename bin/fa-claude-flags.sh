#!/usr/bin/env bash
# fa-claude-flags.sh — one gate for launcher-owned claude flags.
#
# Sourced by the launchers (launch-claude-agent.sh, remote-session.sh) to refuse
# claude flags they set themselves; everything else passes through to claude.
#   fa_claude_flags_check <caller> [args…]      rc 0, or rc 2 + message on stderr
#   fa_claude_flags_resume_intent [args…]       prints resume|continue|from-pr or nothing
# Direct run:
#   fa-claude-flags.sh --help                   this text
#   fa-claude-flags.sh --check <args…>          run the check (used by tests)
#   fa-claude-flags.sh --resume-intent [args…]  run the intent scan (used by tests)

# Refused: the launchers set these themselves (--flag value and --flag=value both) —
# a passthrough copy would silently override the spoof model id / settings / tool
# list the free lane depends on.
_fa_flags_is_refused() {
    case "$1" in
        --model|--settings|--permission-mode|--tools|--system-prompt|\
--system-prompt-file|--append-system-prompt|--append-system-prompt-file|\
--strict-mcp-config|--mcp-config|--plugin-dir|--dangerously-skip-permissions)
            return 0 ;;
        *) return 1 ;;
    esac
}

_fa_flags_consume_value() {
    # $1 = the caller's NEXT arg ("" when the flag is last). Prints how many args
    # the caller should ADVANCE past the flag: 2 when the next arg is this flag's
    # value (does not start with '-'), else 1. The CALLER reads its own next arg
    # and passes it in — a helper cannot ${!j} into the caller's positionals
    # (function positionals are its own, which both misread values and, under
    # the launcher's set -u, aborts on an unset index).
    case "$1" in
        ""|-*) printf '1\n' ;;
        *)     printf '2\n' ;;
    esac
}

fa_claude_flags_check() {
    [ $# -ge 1 ] || { echo 'fa_claude_flags_check: need a caller name' >&2; return 2; }
    local caller="$1"; shift
    local i=1 n=$# a f
    while [ "$i" -le "$n" ]; do
        a="${!i}"
        case "$a" in
            --name|-n)
                i=$(_fa_flags_consume_value_always "$i" "$n"); continue ;;
            --resume|--session-id|--add-dir|--from-pr|--agent|--debug|\
--worktree|-r|-w|-d)
                local k
                k=$((i + 1))
                local next="" adv
                if [ "$k" -le "$n" ]; then next="${!k}"; fi
                adv="$(_fa_flags_consume_value "$next")"
                i=$((i + adv))
                continue ;;
            --*)
                f="$a"
                case "$a" in --*=*) f="${a%%=*}" ;; esac
                if _fa_flags_is_refused "$f"; then
                    printf '%s: %s is set by the free launcher and can'"'"'t be passed through\n' \
                        "$caller" "$f" >&2
                    return 2
                fi
                ;;
        esac
        i=$((i + 1))
    done
    return 0
}

fa_claude_flags_value_take() {
    # PUBLIC wrapper for callers that walk their own argv (csl's flag loop):
    # prints 2 when the next arg is this flag's value, else 1.
    _fa_flags_consume_value "$1"
}


fa_claude_flags_resume_intent() {
    local i=1 n=$# a
    while [ "$i" -le "$n" ]; do
        a="${!i}"
        case "$a" in
            -r|--resume|--resume=*) printf 'resume\n'; return 0 ;;
            -c|--continue)          printf 'continue\n'; return 0 ;;
            --from-pr|--from-pr=*)  printf 'from-pr\n'; return 0 ;;
            --name|-n)
                i=$(_fa_flags_consume_value_always "$i" "$n"); continue ;;
            --session-id|--add-dir|--agent|--debug|--worktree|-w|-d)
                local k
                k=$((i + 1))
                local next="" adv
                if [ "$k" -le "$n" ]; then next="${!k}"; fi
                adv="$(_fa_flags_consume_value "$next")"
                i=$((i + adv))
                continue ;;
        esac
        i=$((i + 1))
    done
    return 0
}

_fa_flags_consume_value_always() {
    # --name/-n: the next arg is always its value (a session may legitimately be
    # called "--model"); echo the index to CONTINUE at — past the value when
    # present, else past the flag itself (a trailing --name must not re-scan).
    local i="$1" n="$2"
    local j=$((i + 1))
    if [ "$j" -le "$n" ]; then printf '%s\n' "$((j + 1))"; else printf '%s\n' "$j"; fi
}

fa_claude_flags_usage() {
    cat <<'USAGE'
fa-claude-flags.sh — refuse launcher-owned claude flags, forward everything else.

Sourced interface (what the launchers call):
  fa_claude_flags_check <caller> [args…]      rc 0 ok; rc 2 + stderr message on a refused flag
  fa_claude_flags_resume_intent [args…]       prints resume | continue | from-pr, or nothing

Direct use:
  fa-claude-flags.sh --help                   this text
  fa-claude-flags.sh --check <args…>          run the check (used by tests)
  fa-claude-flags.sh --resume-intent [args…]  run the intent scan (used by tests)

Forwarded set (documented, not a filter — new claude flags pass through):
  -r/--resume [id]  -c/--continue  --fork-session  --session-id <uuid>  -n/--name <name>
  --add-dir <dirs…>  -w/--worktree [name]  --from-pr [value]  --agent <agent>
  -d/--debug [filter]  --verbose

Refused — set by the free launcher itself (--flag value and --flag=value both refused):
  --model  --settings  --permission-mode  --tools  --system-prompt  --system-prompt-file
  --append-system-prompt  --append-system-prompt-file  --strict-mcp-config  --mcp-config
  --plugin-dir  --dangerously-skip-permissions

Not forwarded on purpose (they route through Anthropic's cloud; documented here, not filtered):
  --bg  --remote-control  --teleport
USAGE
}

if [ "${BASH_SOURCE[0]}" = "$0" ]; then
    case "${1:-}" in
        --help|-h)
            fa_claude_flags_usage; exit 0 ;;
        --check)
            shift
            fa_claude_flags_check fa-claude-flags "$@"
            exit $? ;;
        --resume-intent)
            shift
            fa_claude_flags_resume_intent "$@"
            exit 0 ;;
        "")
            fa_claude_flags_usage >&2
            exit 2 ;;
        *)
            printf 'fa-claude-flags: unknown option: %s (use --help)\n' "$1" >&2
            exit 2 ;;
    esac
fi
