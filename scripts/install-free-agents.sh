#!/usr/bin/env bash
# install-free-agents.sh — standalone installer for free-agents (macOS, Linux, WSL2).
#
# Installs the plugin through Claude Code's own CLI (the haiggoh marketplace), puts `csl`,
# `lowkey` and `lk` on your PATH as wrappers that always run the NEWEST installed plugin copy,
# then optionally sets up the remote lane (LiteLLM, picker UI, API keys) and local inference.
#
# Usage:
#   curl -fsSL https://github.com/haiggoh/free-agents/releases/latest/download/install-free-agents.sh | bash
#   curl -fsSL …/install-free-agents.sh | bash -s -- --remote-only --yes
#   bash install-free-agents.sh [options]
#
# Options:
#   --remote-only   skip local inference (backend + model downloads)
#   --local         include local inference without asking
#   --yes           accept every default without prompting (implies no local setup unless --local)
#   --bin-dir DIR   where the PATH wrappers go (default ~/.local/bin)
#   --no-wrappers   do not write csl/lowkey/lk wrappers
#   --help          print this help and exit
#
# Environment:
#   CLAUDE_CONFIG_DIR   Claude Code config dir (default ~/.claude); the plugin cache is read from it
#   FA_INSTALLER_REPLY  y|n: a scripted answer for EVERY prompt (beats --yes; tests and CI)
#   FREE_AGENTS_ROOT    honoured by the wrappers: run that checkout instead of the plugin cache
#
# Essentials install WITHOUT asking — free-agents does not work without them: Claude Code, the
# runtime (bash 4+, Python 3.10-3.14, the picker venv, LiteLLM — bin/fa-runtime.sh: Homebrew when
# present, else user-level uv / micromamba, never sudo) and the PATH line in your shell rc files.
# Only heavy or optional steps ask: local inference (tens of GB) and model downloads. Prompts are
# read from /dev/tty, so they work under `curl … | bash`. With no terminal the installer takes the
# defaults and skips the heavy steps. Every failed step is listed at the end with its re-run
# command, and the exit status is then 1. Existing commands named csl, lowkey or lk that this
# installer did not write are left alone.

# Everything runs inside main(), called on the last line, so a truncated download executes nothing.

set -uo pipefail

REPO="haiggoh/free-agents"
MARKETPLACE_SRC="haiggoh/get-haiggoh"
PLUGIN_REF="free-agents@haiggoh"
# WRAPPER_MARK lives in bin/fa-write-wrappers.sh (the single wrapper writer) — do not re-add here

MODE_LOCAL=ask
ASSUME_YES=0
BIN_DIR="$HOME/.local/bin"
WRAPPERS=1
FAILED=""      # newline-separated "what|re-run command" for the closing summary

fail_step() { FAILED="${FAILED}$1|$2
"; warn "$1 failed — re-run: $2"; }

if [ -t 1 ]; then
    C_B=$'\033[1m'; C_OK=$'\033[0;32m'; C_WARN=$'\033[1;33m'; C_ERR=$'\033[0;31m'; C_DIM=$'\033[0;36m'; C_0=$'\033[0m'
else
    C_B=; C_OK=; C_WARN=; C_ERR=; C_DIM=; C_0=
fi
step() { printf '\n%s▶ %s%s\n' "$C_B" "$1" "$C_0"; }
ok()   { printf '%s✓ %s%s\n' "$C_OK" "$1" "$C_0"; }
warn() { printf '%s⚠ %s%s\n' "$C_WARN" "$1" "$C_0"; }
err()  { printf '%s✗ %s%s\n' "$C_ERR" "$1" "$C_0" >&2; }
info() { printf '%s  %s%s\n' "$C_DIM" "$1" "$C_0"; }

# The help text lives in a function, not only in the header comment: under `curl … | bash` there is
# no file on disk to read the header from.
usage() {
    cat <<'HELP'
install-free-agents.sh — standalone installer for free-agents (macOS, Linux, WSL2).

Installs the plugin through Claude Code's own CLI (the haiggoh marketplace), puts csl, lowkey and lk
on your PATH as wrappers that always run the newest installed plugin copy, then optionally sets up the
remote lane (LiteLLM, picker UI, API keys) and local inference.

Essentials install without asking (Claude Code, runtime, PATH). It asks only about heavy optional
steps: local inference and model downloads. Failed steps are listed at the end; exit status 1.

Usage:
  curl -fsSL https://github.com/haiggoh/free-agents/releases/latest/download/install-free-agents.sh | bash
  curl -fsSL …/install-free-agents.sh | bash -s -- --remote-only --yes
  bash install-free-agents.sh [options]

Options:
  --remote-only   skip local inference (backend + model downloads)
  --local         include local inference without asking
  --yes           accept every default without prompting (no local setup unless --local)
  --bin-dir DIR   where the PATH wrappers go (default ~/.local/bin)
  --no-wrappers   do not write csl/lowkey/lk wrappers
  --help          print this help and exit

Environment:
  CLAUDE_CONFIG_DIR   Claude Code config dir (default ~/.claude); the plugin cache is read from it
  FREE_AGENTS_ROOT    honoured by the wrappers: run that checkout instead of the plugin cache
HELP
}

HAVE_TTY=0
if [ -r /dev/tty ] && { : </dev/tty; } 2>/dev/null; then HAVE_TTY=1; fi

# ask "question" default(y|n) -> 0 for yes
ask() {
    local q=$1 def=$2 reply hint="[Y/n]"
    [ "$def" = n ] && hint="[y/N]"
    if [ -n "${FA_INSTALLER_REPLY:-}" ]; then   # per-prompt scripted answer (tests, CI); beats --yes
        [ "$FA_INSTALLER_REPLY" = y ]; return
    fi
    if [ "$ASSUME_YES" = 1 ] || [ "$HAVE_TTY" = 0 ]; then   # no terminal -> use default
        [ "$def" = y ]; return
    fi
    printf '%s%s %s %s' "$C_WARN" "$q" "$hint" "$C_0" >/dev/tty
    IFS= read -r reply </dev/tty || reply=
    case "$reply" in
        [yY]|[yY][eE][sS]) return 0 ;;
        [nN]|[nN][oO]) return 1 ;;
        *) [ "$def" = y ] ;;
    esac
}

# The newest installed plugin copy (same rule as the Homebrew wrappers).
plugin_root() {
    local cache="${CLAUDE_CONFIG_DIR:-$HOME/.claude}/plugins/cache/haiggoh/free-agents" newest
    [ -d "$cache" ] || return 1
    # shellcheck disable=SC2010  # version-number dir names only; same rule as the Homebrew wrapper
    newest=$(ls -1 "$cache" 2>/dev/null | grep -E '^[0-9]+[.][0-9]+[.][0-9]+$' |
             sort -t. -k1,1n -k2,2n -k3,3n | tail -1)
    [ -n "$newest" ] && [ -f "$cache/$newest/.claude-plugin/plugin.json" ] || return 1
    printf '%s' "$cache/$newest"
}

check_prereqs() {
    step "Checking prerequisites"
    case "$(uname -s)" in
        Darwin) ok "macOS $(sw_vers -productVersion 2>/dev/null) on $(uname -m)" ;;
        Linux)  if grep -qi microsoft /proc/version 2>/dev/null; then ok "Linux (WSL2)"; else ok "Linux"; fi ;;
        *) err "Unsupported platform: $(uname -s). Native Windows needs WSL2."; return 1 ;;
    esac
    local distro distro_id
    distro=$(. /etc/os-release 2>/dev/null; printf '%s' "${PRETTY_NAME:-${NAME:-the system}}")
    distro_id=$(. /etc/os-release 2>/dev/null; printf '%s' "${ID:-unknown}")
    # a re-run in the same terminal: the native installer's ~/.local/bin is not on PATH yet
    if ! command -v claude >/dev/null 2>&1 && [ -x "$HOME/.local/bin/claude" ]; then
        export PATH="$HOME/.local/bin:$PATH"
    fi
    if ! command -v claude >/dev/null 2>&1; then
        # claude.com/download has no Linux answer and `apt-get install claude` does not
        # exist — the official install route on Linux/WSL2 is the native installer, which
        # lands in ~/.local/bin (home-dir install, refuses sudo).
        # essential: free-agents is a Claude Code plugin, so this never asks
        step "Installing Claude Code on ${distro} (official installer — lands in ~/.local/bin)"
        curl -fsSL https://claude.ai/install.sh | bash || {
            err "the Claude Code installer failed — run it yourself: curl -fsSL https://claude.ai/install.sh | bash"
            return 1
        }
        command -v claude >/dev/null 2>&1 || {
            [ -x "$HOME/.local/bin/claude" ] || { err "installed, but 'claude' is still not on PATH — open a new shell and re-run"; return 1; }
            export PATH="$HOME/.local/bin:$PATH"
        }
    fi
    ok "Claude Code $(claude --version 2>/dev/null | head -1)"
    if ! command -v python3 >/dev/null 2>&1; then
        local py_install=""
        case "$distro_id" in
            ubuntu|debian)            py_install="sudo apt-get update && sudo apt-get install -y python3" ;;
            fedora|rhel|rocky|alma)   py_install="sudo dnf install -y python3" ;;
        esac
        if [ -n "$py_install" ] && ask "python3 is not yet detected in this installation of ${distro}. Install it now?" y; then
            step "Installing python3"
            bash -c "$py_install" || { err "python3 install failed — run it yourself: $py_install"; return 1; }
        elif [ -z "$py_install" ]; then
            err "python3 not found (macOS: brew install python; otherwise use your distribution's package manager), then re-run"
            return 1
        else
            err "python3 is required — install it with: $py_install, then re-run"
            return 1
        fi
    fi
    ok "Python $(python3 --version 2>&1 | cut -d' ' -f2)"
}

install_plugin() {
    step "Installing the plugin through Claude Code"
    local markets
    markets=$(claude plugin marketplace list 2>/dev/null)   # buffered: pipefail + grep -q races (SC2337)
    if grep -q '❯ haiggoh$\|haiggoh/get-haiggoh' <<<"$markets"; then
        claude plugin marketplace update haiggoh >/dev/null 2>&1 || true
        ok "haiggoh marketplace already added (refreshed)"
    elif claude plugin marketplace add "$MARKETPLACE_SRC" >/dev/null 2>&1; then
        ok "haiggoh marketplace added"
    else
        err "Could not add the marketplace ($MARKETPLACE_SRC)."
        info "Inside Claude Code run:  /plugin marketplace add $MARKETPLACE_SRC"
        return 1
    fi
    if plugin_root >/dev/null; then
        if claude plugin update "$PLUGIN_REF" >/dev/null 2>&1; then ok "plugin already installed (update checked)"
        else warn "plugin already installed; the update check did not run"; fi
    elif claude plugin install "$PLUGIN_REF" --scope user >/dev/null 2>&1; then
        ok "plugin installed"
    else
        err "'claude plugin install $PLUGIN_REF' failed."
        info "Inside Claude Code run:  /plugin install $PLUGIN_REF"
        return 1
    fi
    FA=$(plugin_root) || { err "The plugin was installed but its directory was not found."; return 1; }
    ok "plugin $(cat "$FA/VERSION" 2>/dev/null) at $FA"
    # LA_OS (mac|linux|windows-wsl…), LA_DISTRO, LA_HARDWARE (mlx|cuda|cpu-only…) drive the
    # platform choices below — one detector for the installer, install-backend.sh and csl.
    # shellcheck source=/dev/null
    . "$FA/bin/la-hw-detect.sh" >/dev/null 2>&1 || true
    ok "platform: ${LA_OS:-unknown}${LA_DISTRO:+ ($LA_DISTRO)}, hardware: ${LA_HARDWARE:-unknown}"
}

# The PATH line in the shell rc files, written once (marker-guarded). `curl … | bash` cannot change
# the PATH of the shell it runs in, so the closing summary says how to pick it up now.
wire_path() {
    local d rc shell_rc wired=""
    shell_rc="$HOME/.$(basename "${SHELL:-bash}")rc"
    case ":$PATH:" in *":$BIN_DIR:"*) ;; *) PATH_HINT=1 ;; esac   # the caller's terminal lacks it
    for d in "$BIN_DIR" "$HOME/.local/bin"; do
        case " $wired " in *" $d "*) continue ;; esac
        wired="$wired $d"
        case ":$PATH:" in *":$d:"*) ;; *) export PATH="$d:$PATH" ;; esac
        for rc in "$HOME/.bashrc" "$HOME/.zshrc" "$shell_rc"; do
            case "$rc" in */.bashrc|*/.zshrc) ;; *) continue ;; esac   # bash/zsh syntax only
            [ -f "$rc" ] || [ "$rc" = "$shell_rc" ] || continue
            grep -qF "# free-agents PATH: $d" "$rc" 2>/dev/null && continue
            # shellcheck disable=SC2016  # $PATH is written literally into the rc file
            printf '\n# free-agents PATH: %s\ncase ":$PATH:" in *":%s:"*) ;; *) export PATH="%s:$PATH" ;; esac\n' \
                "$d" "$d" "$d" >> "$rc" || { fail_step "PATH line in $rc" "echo 'export PATH=\"$d:\$PATH\"' >> $rc"; continue; }
            case " ${PATH_RC:-} " in *" $rc "*) ;; *) PATH_RC="${PATH_RC:+$PATH_RC }$rc" ;; esac
        done
    done
    [ -n "${PATH_RC:-}" ] && ok "added the free-agents PATH line to: $PATH_RC"
    return 0
}

write_wrappers() {
    [ "$WRAPPERS" = 1 ] || return 0
    step "Putting csl, free-agents, free-agent, lowkey and lk on your PATH ($BIN_DIR)"
    # the wrapper template lives in bin/fa-write-wrappers.sh — one writer shared by this
    # installer and the SessionStart hook (hooks/ensure-path-wrappers.sh)
    if ! "$FA/bin/fa-write-wrappers.sh" --bin-dir "$BIN_DIR" --names "csl free-agents free-agent lowkey lk"; then
        fail_step "csl/lowkey/lk PATH wrappers" "$FA/bin/fa-write-wrappers.sh --bin-dir $BIN_DIR --names 'csl free-agents free-agent lowkey lk'"
    fi
}

setup_remote() {
    step "Remote lane (free cloud APIs)"
    # essential, never asked: bash 4+, Python 3.10-3.14, the picker venv and litellm[proxy], via
    # the same find-or-install chain csl uses (Homebrew when present; else pipx / user-level uv).
    if "$FA/bin/fa-runtime.sh" ensure --yes; then ok "runtime ready (bash, Python, session picker, LiteLLM)"
    else fail_step "runtime (bash / Python / session picker / LiteLLM)" "$FA/bin/fa-runtime.sh ensure --yes"; fi
    if [ "$HAVE_TTY" = 1 ] && [ "$ASSUME_YES" = 0 ]; then
        # NVIDIA, Antigravity, Google Gemini — one pass, each skippable; nothing is sent anywhere
        python3 "$FA/install/setup-api-keys.py" --recommended </dev/tty \
            || warn "key setup did not finish; later: csl setup-remote"
        info "Other providers (optional, any time): csl setup-remote"
    else
        info "Add provider keys later with:  csl setup-remote"
    fi
}

setup_local() {
    case "$MODE_LOCAL" in
        no) return 0 ;;
        ask) ask "Set up LOCAL inference too (backends + model downloads, tens of GB)?" n || {
                 info "Skipped. Later: $FA/install/install-backend.sh, then csl download-models"; return 0; } ;;
    esac
    step "Local inference"
    # Saying yes to local inference IS the go-ahead for its engine; only model downloads ask again.
    local cuda=0
    case "${LA_HARDWARE:-}" in
        cuda)
            cuda=1
            # stderr is teed (stdout keeps the terminal) so the build's own refusal can be read back
            local blog rc; blog=$(mktemp)
            { "$FA/install/install-backend.sh" --backend cuda-extensa 2>&1 1>&3 | tee "$blog" >&2; } 3>&1
            rc=${PIPESTATUS[0]}
            if [ "$rc" = 0 ]; then ok "CUDA engine installed"
            elif grep -q 'no CUDA toolkit found' "$blog" && [ -x "$FA/install/setup-wsl-extensa.sh" ] \
                 && ask "The CUDA toolkit is missing. Install it now (NVIDIA's apt repo, needs sudo), then build the engine?" y; then
                # </dev/null: under curl | bash, stdin is the rest of this installer
                if "$FA/install/setup-wsl-extensa.sh" --skip-models </dev/null; then ok "CUDA toolkit + engine installed"
                else fail_step "CUDA toolkit + engine" "$FA/install/setup-wsl-extensa.sh --skip-models"; rm -f "$blog"; return 0; fi
            else fail_step "CUDA engine build" "$FA/install/install-backend.sh --backend cuda-extensa"; rm -f "$blog"; return 0; fi
            rm -f "$blog" ;;
        mlx)
            if "$FA/install/install-backend.sh"; then ok "backends installed"
            else fail_step "local backend install" "$FA/install/install-backend.sh"; return 0; fi ;;
        *)
            warn "no local backend for this machine (hardware: ${LA_HARDWARE:-unknown}; local runs need Apple Silicon or an NVIDIA GPU) — the remote lane works"
            return 0 ;;
    esac
    # Model downloads — heavy opt-in (~50 GB for the default CUDA models);
    # runs on CUDA hardware only; generic download on other platforms.
    if [ "$cuda" = 1 ]; then
        if ask "Download CUDA models? (~50 GB for extensa-qwen4-35b + dflash2 drafter)" n; then
            "$FA/install/download-models.sh" --select extensa-qwen4-35b --select extensa-qwen4-35b-dflash2 </dev/null || {
                fail_step "model download" "$FA/install/download-models.sh --select extensa-qwen4-35b --select extensa-qwen4-35b-dflash2"; return 0; }
            ok "models downloaded"
        else
            info "Skipped. Later: $FA/install/download-models.sh --select extensa-qwen4-35b --select extensa-qwen4-35b-dflash2"
        fi
    elif ask "Download models? (~50 GB for default set)" n; then
        "$FA/install/download-models.sh" </dev/null || { fail_step "model download" "$FA/install/download-models.sh"; return 0; }
        ok "models downloaded"
    else
        info "Skipped. Later: $FA/install/download-models.sh"
    fi
}

main() {
    while [ $# -gt 0 ]; do
        case "$1" in
            -h|--help) usage; exit 0 ;;
            --remote-only) MODE_LOCAL=no ;;
            --local) MODE_LOCAL=yes ;;
            --yes|-y) ASSUME_YES=1 ;;
            --bin-dir) [ $# -ge 2 ] || { echo "--bin-dir needs a directory" >&2; exit 2; }; BIN_DIR=$2; shift ;;
            --no-wrappers) WRAPPERS=0 ;;
            *) echo "usage: install-free-agents.sh [--remote-only|--local] [--yes] [--bin-dir DIR] [--no-wrappers] [--help]" >&2; exit 2 ;;
        esac
        shift
    done
    [ -z "$MODE_LOCAL" ] && MODE_LOCAL=ask
    # --yes means "take defaults" but --local explicitly asks for local inference;
    # --local takes precedence.
    [ "$ASSUME_YES" = 1 ] && [ "$MODE_LOCAL" = ask ] && MODE_LOCAL=no
    # --local forces MODE_LOCAL=yes even under --yes; --remote-only forces no.

    printf '%sfree-agents installer%s — Claude Code on free inference\n' "$C_B" "$C_0"
    check_prereqs || exit 1
    install_plugin || exit 1
    wire_path
    write_wrappers
    setup_remote
    setup_local

    if [ "${PATH_HINT:-0}" = 1 ]; then
        warn "$BIN_DIR is not on your PATH in this terminal yet (new terminals have it). Here, run:"
        info "export PATH=\"$BIN_DIR:\$PATH\""
    fi
    if [ -n "$FAILED" ]; then
        step "INCOMPLETE — free-agents is installed, but these steps failed:"
        printf '%s' "$FAILED" | while IFS='|' read -r what cmd; do
            [ -n "$what" ] || continue
            err "$what"
            info "re-run: $cmd"
        done
        info "Fix what the messages above name, run those commands, or re-run this installer."
        exit 1
    fi
    step "Done"
    ok "Restart Claude Code (or run /reload-plugins) to load the skills and hooks."
    info "csl                 open the session picker"
    info "csl remote          launch a free remote session"
    info "README: https://github.com/$REPO#readme"
}

main "$@"
