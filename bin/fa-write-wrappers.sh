#!/usr/bin/env bash
# fa-write-wrappers.sh — write the free-agents PATH wrappers into a bin dir (default
# ~/.local/bin). Each wrapper execs the NEWEST free-agents copy installed in Claude Code's
# plugin cache (FREE_AGENTS_ROOT overrides). A target that exists and was NOT written by this
# tooling (no wrapper marker) or that is a get-haiggoh shim is left alone, with a note.
# bash-3.2-safe: the SessionStart hook and installers run this under any bash.
set -uo pipefail

WRAPPER_MARK="# managed by free-agents install-free-agents.sh"
BIN_DIR="${HOME}/.local/bin"
NAMES="csl free-agents free-agent"
MISSING_ONLY=0
rc=0

usage() {
    cat <<'EOF'
usage: fa-write-wrappers.sh [--bin-dir DIR] [--names "csl free-agents free-agent"] [--missing-only] [--help]

Writes one wrapper per name into DIR (default ~/.local/bin). Each wrapper execs the newest
free-agents copy in ${CLAUDE_CONFIG_DIR:-~/.claude}/plugins/cache/haiggoh/free-agents.
  --missing-only   write only names that do not exist yet
  --bin-dir DIR    target directory (created if missing)
  --names "..."    space-separated names; csl|free-agents|free-agent -> bin/<name>, lowkey|lk -> bin/lowkey

env: CLAUDE_CONFIG_DIR (plugin cache location), FREE_AGENTS_ROOT (honoured BY the wrappers)
EOF
}

while [ $# -gt 0 ]; do
    case "$1" in
        --bin-dir) [ $# -ge 2 ] || { echo "fa-write-wrappers.sh: --bin-dir needs a directory" >&2; exit 2; }; BIN_DIR="$2"; shift ;;
        --names) [ $# -ge 2 ] || { echo "fa-write-wrappers.sh: --names needs a list" >&2; exit 2; }; NAMES="$2"; shift ;;
        --missing-only) MISSING_ONLY=1 ;;
        -h|--help) usage; exit 0 ;;
        *) usage >&2; exit 2 ;;
    esac
    shift
done

mkdir -p "$BIN_DIR" || { echo "fa-write-wrappers.sh: cannot create $BIN_DIR" >&2; exit 1; }

write_one() { # $1 = name, $2 = rel path inside a free-agents copy
    local target="$BIN_DIR/$1"
    if [ -e "$target" ] || [ -L "$target" ]; then
        [ "$MISSING_ONLY" = "1" ] && return 0
        if grep -qF "haiggoh-shim" "$target" 2>/dev/null || ! grep -qF "$WRAPPER_MARK" "$target" 2>/dev/null; then
            echo "left alone: $target (not written by free-agents tooling)" >&2
            return 0
        fi
    fi
    cat >"$target" <<EOF
#!/usr/bin/env bash
$WRAPPER_MARK
# Runs the NEWEST free-agents copy Claude Code has installed; FREE_AGENTS_ROOT overrides.
root="\${FREE_AGENTS_ROOT:-}"
if [ -z "\$root" ]; then
    cache="\${CLAUDE_CONFIG_DIR:-\$HOME/.claude}/plugins/cache/haiggoh/free-agents"
    v=\$(ls -1 "\$cache" 2>/dev/null | grep -E '^[0-9]+[.][0-9]+[.][0-9]+\$' | sort -t. -k1,1n -k2,2n -k3,3n | tail -1)
    [ -n "\$v" ] && root="\$cache/\$v"
fi
[ -n "\$root" ] && [ -x "\$root/$2" ] || {
    echo "$1: free-agents is not installed in Claude Code (claude plugin install free-agents@haiggoh)" >&2
    exit 1
}
exec "\$root/$2" "\$@"
EOF
    local cat_rc=$?
    if [ "$cat_rc" -ne 0 ]; then
        echo "fa-write-wrappers.sh: could not write $target" >&2
        return 1
    fi
    chmod 755 "$target" || { echo "fa-write-wrappers.sh: cannot chmod $target" >&2; return 1; }
    echo "$target"
}

for name in $NAMES; do
    case "$name" in
        csl|free-agents|free-agent) rel="bin/$name" ;;
        lowkey|lk) rel="bin/lowkey" ;;
        *) echo "fa-write-wrappers.sh: unknown name: $name" >&2; rc=1; continue ;;
    esac
    write_one "$name" "$rel" || rc=1
done
exit $rc
