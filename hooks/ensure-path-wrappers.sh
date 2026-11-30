#!/usr/bin/env bash
# ensure-path-wrappers.sh — SessionStart hook: make sure the free-agents PATH wrappers
# (csl, free-agents, free-agent) exist in ~/.local/bin. Offline and fast; never fails the
# session: always exit 0, problems go to stderr. Registered in hooks/hooks.json (timeout 5).
set -u
if [ "${1:-}" = "-h" ] || [ "${1:-}" = "--help" ]; then
    echo "ensure-path-wrappers.sh — SessionStart hook: ensure the free-agents PATH wrappers (csl, free-agents, free-agent) exist in ~/.local/bin. Takes no arguments; unknown arguments exit 2."
    exit 0
fi
if [ $# -gt 0 ]; then
    echo "ensure-path-wrappers.sh: unknown argument: $1 (try --help)" >&2
    exit 2
fi
ROOT="${CLAUDE_PLUGIN_ROOT:-}"
if [ -z "$ROOT" ]; then
    ROOT="$(cd -P "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
fi
BIN_DIR="${HOME:-}/.local/bin"   # ${:-}: set -u must not abort a stripped SessionStart env
case ":${PATH:-}:" in
    *":$BIN_DIR:"*) ;;
    *)
        flag="${HOME:-}/.local/state/free-agents/path-note-shown"
        if [ ! -e "$flag" ]; then
            echo "free-agents: $BIN_DIR is not on your PATH; add: export PATH=\"\$HOME/.local/bin:\$PATH\"" >&2
            mkdir -p "$(dirname "$flag")" 2>/dev/null && : > "$flag" 2>/dev/null || true
        fi
        ;;
esac
"$ROOT/bin/fa-write-wrappers.sh" --missing-only >/dev/null || true
exit 0
