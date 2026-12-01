#!/usr/bin/env bash
# la-scrub-inherited-session.sh — sourced by the launchers: la_scrub_session_identity <claude args...>
#
# A NEW top-level session must not inherit ANOTHER session's identity. Claude Code exports these
# into every shell it spawns; a Terminal.app cold-started from such a shell (osascript do script)
# keeps them and hands them to EVERY later window (2026-12-01: an auto-takeover successor ran with
# transcript saving OFF — "inherited CLAUDE_CODE_CHILD_SESSION marker" — and another session's id).
# A headless child (-p / --print) keeps them: it IS a child of the session that started it.
# Route variables (ANTHROPIC_*, CLAUDE_CODE_USE_*, ...) are never touched here.
# bash 3.2-compatible (macOS /bin/bash). Keep LA_SESSION_IDENTITY_VARS identical to
# SESSION_IDENTITY_VARS in bin/fa-takeover (pinned by tests/test_session_identity_scrub.py).

LA_SESSION_IDENTITY_VARS="CLAUDE_CODE_CHILD_SESSION CLAUDE_CODE_SESSION_ID CLAUDE_PID CLAUDECODE CLAUDE_CODE_ENTRYPOINT CLAUDE_CODE_MESSAGING_SOCKET CLAUDE_CODE_MESSAGING_TOKEN CLAUDE_CODE_SESSION_ATTENDED CLAUDE_CODE_CHILD_NOTES_DIR CLAUDE_PROJECT_DIR"

la_scrub_session_identity() {
    local a v
    for a in "$@"; do
        case "$a" in -p|--print) return 0 ;; esac
    done
    for v in $LA_SESSION_IDENTITY_VARS; do
        unset "$v"
    done
}

if [ "${BASH_SOURCE[0]}" = "$0" ]; then
    case "${1:-}" in
        -h|--help)
            echo "la-scrub-inherited-session.sh — a sourced helper: la_scrub_session_identity <claude args...>"
            echo "  Unsets another Claude session's identity before an INTERACTIVE session starts;"
            echo "  a headless start (-p / --print among the args) keeps it."
            echo "  Variables: $LA_SESSION_IDENTITY_VARS"
            echo "  Environment: none read."
            exit 0 ;;
        *) echo "usage: . la-scrub-inherited-session.sh  (a sourced helper; --help for details)" >&2; exit 2 ;;
    esac
fi
