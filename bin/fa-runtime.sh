#!/usr/bin/env bash
# fa-runtime.sh — find or install the runtime free-agents needs before csl can launch:
#   bash 4+, Python 3.10-3.14, the session-picker venv, and litellm[proxy].
# Homebrew first when present; without brew: micromamba (bash), uv (python, litellm).
# bash-3.2-safe on purpose — csl sources this file BEFORE re-execing under bash 4+:
#   no declare -A, no ${var,,}, no mapfile, no |&.
#
# Sourced by bin/csl (functions only); run directly for the CLI (see --help).
set -uo pipefail

FA_ROOT="$(cd -P "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
FA_RUNTIME_DIR="${FA_RUNTIME_DIR:-$HOME/.local/share/free-agents/runtime}"

# fa_brew — print the brew binary, rc 1 when absent. FA_BREW_CANDIDATES REPLACES the lookup.
fa_brew() {
    local c
    if [ -n "${FA_BREW_CANDIDATES:-}" ]; then
        for c in $FA_BREW_CANDIDATES; do
            [ -x "$c" ] && { printf '%s\n' "$c"; return 0; }
        done
        return 1
    fi
    c="$(command -v brew 2>/dev/null)"
    if [ -n "$c" ]; then printf '%s\n' "$c"; return 0; fi
    for c in /opt/homebrew/bin/brew /usr/local/bin/brew; do
        [ -x "$c" ] && { printf '%s\n' "$c"; return 0; }
    done
    return 1
}

# fa_find_bash — print the first bash >= 4, rc 1 if none. FA_BASH_CANDIDATES REPLACES the list.
fa_find_bash() {
    local c v
    if [ -n "${FA_BASH_CANDIDATES:-}" ]; then
        for c in $FA_BASH_CANDIDATES; do
            [ -x "$c" ] || continue
            v="$("$c" -c 'echo "${BASH_VERSINFO[0]}"' 2>/dev/null)" || continue
            case "$v" in ''|*[!0-9]*) continue ;; esac
            [ "$v" -ge 4 ] && { printf '%s\n' "$c"; return 0; }
        done
        return 1
    fi
    for c in "$FA_RUNTIME_DIR/env/bin/bash" /opt/homebrew/bin/bash /usr/local/bin/bash "$(command -v bash 2>/dev/null)"; do
        [ -n "$c" ] && [ -x "$c" ] || continue
        v="$("$c" -c 'echo "${BASH_VERSINFO[0]}"' 2>/dev/null)" || continue
        case "$v" in ''|*[!0-9]*) continue ;; esac
        [ "$v" -ge 4 ] && { printf '%s\n' "$c"; return 0; }
    done
    return 1
}

# fa_py_ok — rc 0 when $1 is a python with 3.10 <= version < 3.15
fa_py_ok() {
    local v
    v="$("$1" -c 'import sys; print("%d %d" % (sys.version_info[0], sys.version_info[1]))' 2>/dev/null)" || return 1
    # shellcheck disable=SC2086  # deliberate split: "3 12" -> $1=3 $2=12
    set -- $v
    [ $# -eq 2 ] || return 1
    case "$1$2" in *[!0-9]*) return 1 ;; esac
    [ "$1" -eq 3 ] && [ "$2" -ge 10 ] && [ "$2" -lt 15 ]
}

# fa_find_python — print the first suitable python, rc 1 if none. FA_PYTHON_CANDIDATES REPLACES the list.
fa_find_python() {
    local c p
    if [ -n "${FA_PYTHON_CANDIDATES:-}" ]; then
        for c in $FA_PYTHON_CANDIDATES; do
            [ -x "$c" ] || continue
            fa_py_ok "$c" && { printf '%s\n' "$c"; return 0; }
        done
        return 1
    fi
    for p in python3.14 python3.13 python3.12 python3.11 python3.10; do
        c="$(command -v "$p" 2>/dev/null)" || continue
        fa_py_ok "$c" && { printf '%s\n' "$c"; return 0; }
        c="/opt/homebrew/bin/$p"
        [ -x "$c" ] && fa_py_ok "$c" && { printf '%s\n' "$c"; return 0; }
    done
    if command -v uv >/dev/null 2>&1; then
        c="$(uv python find '>=3.10,<3.15' 2>/dev/null)" || c=""
        if [ -n "$c" ] && [ -x "$c" ] && fa_py_ok "$c"; then printf '%s\n' "$c"; return 0; fi
    fi
    c="$(command -v python3 2>/dev/null)" || return 1
    fa_py_ok "$c" && { printf '%s\n' "$c"; return 0; }
    return 1
}

fa_picker_ok() {
    local p
    p="${LA_PICKER_VENV:-$HOME/.local/share/free-agents/picker-venv}/bin/python"
    [ -x "$p" ] && "$p" -c 'import textual' >/dev/null 2>&1
}

# fa_missing — print the space-separated subset of "bash python picker litellm" that is missing
fa_missing() {
    local out=""
    fa_find_bash >/dev/null 2>&1 || out="$out bash"
    fa_find_python >/dev/null 2>&1 || out="$out python"
    fa_picker_ok || out="$out picker"
    command -v litellm >/dev/null 2>&1 || out="$out litellm"
    printf '%s' "${out# }"
}
fa_usage() {
    cat <<'EOF'
usage: fa-runtime.sh check
       fa-runtime.sh ensure [--yes] [--only "bash python picker litellm"]
       fa-runtime.sh --help

check   print the missing runtime items (bash python picker litellm); rc 0 when none
ensure  install what is missing; asks once on a TTY, --yes or FA_AUTO_INSTALL=1 skips
        rc 3 when declined or non-interactive, 2 on bad usage or uncreatable
        FA_RUNTIME_DIR, 1 when an install fails verification

env: FA_RUNTIME_DIR        no-brew install root (default ~/.local/share/free-agents/runtime)
     FA_AUTO_INSTALL=1     behave like --yes
     FA_BASH_CANDIDATES    space-separated list REPLACING the bash 4+ search
     FA_PYTHON_CANDIDATES  space-separated list REPLACING the python search
     FA_BREW_CANDIDATES    space-separated list REPLACING the brew lookup
     LA_PICKER_VENV        picker venv dir (default ~/.local/share/free-agents/picker-venv)
EOF
}

fa_route_for() {
    case "$1" in
        bash)    echo "brew, else micromamba (conda-forge)" ;;
        python)  echo "brew, else uv" ;;
        picker)  echo "install/setup-session-picker.sh" ;;
        litellm) echo "pipx, else uv tool" ;;
    esac
}

# fa_install_uv — make `uv` resolvable; the installer honours UV_NO_MODIFY_PATH -> ~/.local/bin
fa_install_uv() {
    command -v uv >/dev/null 2>&1 && return 0
    curl -LsSf https://astral.sh/uv/install.sh | env UV_NO_MODIFY_PATH=1 sh || true
    export PATH="$HOME/.local/bin:$PATH"
    command -v uv >/dev/null 2>&1
}

# Every installer is verified by OUTCOME (re-run the finder), never by the installer's rc.
fa_install_bash() {
    local brew arch
    if brew="$(fa_brew)"; then
        echo "free-agents: installing bash via brew…"
        "$brew" install bash || true
        fa_find_bash >/dev/null 2>&1 && return 0
    fi
    echo "free-agents: installing bash via micromamba…"
    # micromamba platform names: osx-arm64, osx-64, linux-64, linux-aarch64
    arch="$(uname -m)"
    case "$(uname -s)-$arch" in
        Darwin-arm64) arch="osx-arm64" ;;
        Darwin-*)     arch="osx-64" ;;
        *-aarch64|*-arm64) arch="linux-aarch64" ;;
        *)            arch="linux-64" ;;
    esac
    curl -fsSL "https://micro.mamba.pm/api/micromamba/$arch/latest" | tar -xj -C "$FA_RUNTIME_DIR" bin/micromamba || true
    [ -x "$FA_RUNTIME_DIR/bin/micromamba" ] || return 1
    "$FA_RUNTIME_DIR/bin/micromamba" create -y -p "$FA_RUNTIME_DIR/env" -c conda-forge bash || true
    fa_find_bash >/dev/null 2>&1
}

fa_install_python() {
    local brew
    if brew="$(fa_brew)"; then
        echo "free-agents: installing python via brew…"
        "$brew" install python@3.13 || true
        fa_find_python >/dev/null 2>&1 && return 0
    fi
    echo "free-agents: installing python via uv…"
    fa_install_uv || return 1
    uv python install 3.12 || true
    fa_find_python >/dev/null 2>&1
}
fa_install_picker() {
    echo "free-agents: installing the session picker venv…"
    "$FA_ROOT/install/setup-session-picker.sh" || true
    fa_picker_ok
}

fa_install_litellm() {
    local brew
    if ! command -v pipx >/dev/null 2>&1 && brew="$(fa_brew)"; then
        echo "free-agents: installing pipx via brew…"
        "$brew" install pipx || true
    fi
    if command -v pipx >/dev/null 2>&1; then
        echo "free-agents: installing litellm[proxy] via pipx…"
        pipx install 'litellm[proxy]' || true
    else
        fa_install_uv || return 1
        echo "free-agents: installing litellm[proxy] via uv tool…"
        # pinned: uv would otherwise take the first python on PATH (a distro 3.15 breaks remote sessions)
        uv tool install --python 3.12 'litellm[proxy]' || true
    fi
    command -v litellm >/dev/null 2>&1
}

fa_ensure_runtime() {
    local yes=0 only="" item missing todo ans
    while [ $# -gt 0 ]; do
        case "$1" in
            --yes) yes=1 ;;
            --only)
                [ $# -ge 2 ] || { echo "fa-runtime.sh: --only needs a list" >&2; return 2; }
                only="$2"; shift ;;
            -h|--help) fa_usage; return 0 ;;
            *) echo "fa-runtime.sh: unknown option: $1" >&2; fa_usage >&2; return 2 ;;
        esac
        shift
    done
    missing="$(fa_missing)"
    todo=""
    for item in bash python picker litellm; do
        case " $missing " in *" $item "*) ;; *) continue ;; esac
        if [ -n "$only" ]; then
            case " $only " in *" $item "*) ;; *) continue ;; esac
        fi
        todo="$todo $item"
    done
    todo="${todo# }"
    if [ -z "$todo" ]; then
        echo "free-agents: runtime OK"
        return 0
    fi
    if ! mkdir -p "$FA_RUNTIME_DIR" 2>/dev/null; then
        echo "fa-runtime.sh: FA_RUNTIME_DIR=$FA_RUNTIME_DIR cannot be created" >&2
        return 2
    fi
    if [ "$yes" -ne 1 ] && [ "${FA_AUTO_INSTALL:-0}" != "1" ]; then
        if [ -t 0 ] && [ -t 1 ]; then
            echo "free-agents needs: $todo"
            for item in $todo; do
                echo "  - $item ($(fa_route_for "$item"))"
            done
            printf 'Install now? [Y/n] '
            # stdin is the terminal here (the [ -t 0 ] guard above); /dev/tty would
            # block forever when the process ctty is not this tty (seen in CI harnesses)
            read -r ans || ans=""
            case "$ans" in
                [nN]*)
                    echo "free-agents needs: $todo. Run: $FA_ROOT/bin/fa-runtime.sh ensure --yes" >&2
                    return 3 ;;
            esac
        else
            echo "free-agents needs: $todo. Run: $FA_ROOT/bin/fa-runtime.sh ensure --yes" >&2
            return 3
        fi
    fi
    for item in $todo; do
        "fa_install_$item" || { echo "fa-runtime.sh: failed to install: $item" >&2; return 1; }
    done
    return 0
}

if [ "${BASH_SOURCE[0]}" = "$0" ]; then
    case "${1:-}" in
        -h|--help)
            fa_usage; exit 0 ;;
        check)
            m="$(fa_missing)"
            if [ -n "$m" ]; then echo "$m"; exit 1; fi
            exit 0 ;;
        ensure)
            shift
            fa_ensure_runtime "$@"
            exit $? ;;
        *)
            fa_usage >&2
            exit 2 ;;
    esac
fi
