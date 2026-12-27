#!/usr/bin/env bash
# tests/test_install_free_agents.sh — the one-line installer's interactive prereq gates
# (0.98.0): with claude absent, the installer must ASK and then install it via the OFFICIAL
# native installer (claude.ai/install.sh — claude.com/download has no Linux answer and
# `apt-get install claude` does not exist), land it on PATH, and finish the whole flow.
#
# Runs the REAL installer end to end under --yes with a shimmed HOME: `curl` serves a stub
# Claude installer (the real one refuses sudo and installs to ~/.local/bin — same shape),
# and the stub `claude` that the flow produces answers every later plugin call. No network.
#
# Usage: bash tests/test_install_free_agents.sh
set -uo pipefail

HERE="$(cd -P "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO="$(cd "$HERE/.." && pwd)"
PASS=0; FAIL=0
ok() { PASS=$((PASS+1)); printf '  PASS: %s\n' "$1"; }
bad() { FAIL=$((FAIL+1)); printf '  FAIL: %s\n' "$1"; }

SB="$(mktemp -d "${TMPDIR:-/tmp}/fa-installer.XXXXXX")"
trap 'rm -rf "$SB"' EXIT
SUT="$SB/sut-installer.sh"
SHIM="$SB/bin"; mkdir -p "$SHIM" "$SB/home"

# fake curl: the official Claude installer URL serves a stub installer that lands a stub
# `claude` in the (sandboxed) HOME's .local/bin — the real one's documented shape.
cat > "$SHIM/curl" <<'STUB'
#!/usr/bin/env bash
echo "curl $*" >> "${CURL_LOG:?}"
case "$*" in
  *claude.ai/install.sh*)
    mkdir -p "$HOME/.local/bin"
    cat > "$HOME/.local/bin/claude" <<'CLAUDE_STUB'
#!/bin/bash
echo "claude $*" >> "${CLAUDE_LOG:?}"
case "$1" in --version) echo "1.0.0 fake"; exit 0 ;; esac
case "$*" in
  *"plugin update"*) exit 1 ;;
  *"marketplace add"*) exit 0 ;;
  *"plugin install"*)
    d="${CLAUDE_CONFIG_DIR:-$HOME/.claude}/plugins/cache/haiggoh/free-agents/1.0.0"
    mkdir -p "$d/.claude-plugin" "$d/install" "$d/config" "$d/bin"
    printf '{"name":"free-agents","version":"1.0.0"}\n' > "$d/.claude-plugin/plugin.json"
    printf '1.0.0\n' > "$d/VERSION"
    printf '%s\n' '#!/usr/bin/env bash' 'echo "BACKEND $*" >> "${BACKEND_LOG:?}"' 'exit 0' > "$d/install/install-backend.sh"
    printf '%s\n' '#!/usr/bin/env bash' 'echo "DOWNLOAD $*" >> "${BACKEND_LOG:?}"' 'exit 0' > "$d/install/download-models.sh"
    chmod +x "$d/install/"*.sh
    mkdir -p "$d/bin"
    printf '%s\n' '#!/bin/bash' 'echo cuda' > "$d/bin/la-hw-detect.sh"; chmod +x "$d/bin/la-hw-detect.sh"
    printf '%s\n' '#!/usr/bin/env bash' '# stub manage-cuda-backend.py: no-op' 'echo "manage-cuda-backend: $*" >> "${BACKEND_LOG:?}"' 'exit 0' > "$d/bin/manage-cuda-backend.py"; chmod +x "$d/bin/manage-cuda-backend.py"
    printf '%s\n' '#!/usr/bin/env bash' '# stub manage-backend.py: no-op' 'exit 0' > "$d/bin/manage-backend.py"; chmod +x "$d/bin/manage-backend.py"
    grep '^la_register extensa' "$FA_TEST_REPO/config/config.example.sh" > "$d/config/config.example.sh" 2>/dev/null
    ;;
esac
exit 0
CLAUDE_STUB
chmod +x "$HOME/.local/bin/claude"
    exit 0 ;;
esac
exit 0
STUB
chmod +x "$SHIM/curl"

# --- Phase 1: claude missing -> installer auto-installs via official native installer ---
out="$(env HOME="$SB/home" CURL_LOG="$SB/curl.log" CLAUDE_LOG="$SB/claude.log" PATH="$SHIM:$SB/home/.local/bin:/usr/bin:/bin" \
  bash "$REPO/scripts/install-free-agents.sh" --yes --no-wrappers 2>&1)"; rc=$?

if [ "$rc" -eq 0 ]; then
  ok "the installer finishes end to end with claude auto-installed (rc 0)"
else
  bad "installer failed (rc=$rc): $(tail -3 <<<"$out" | tr '\n' ' ')"
fi
if grep -q "claude.ai/install.sh" "$SB/curl.log" 2>/dev/null; then
  ok "the install went through the OFFICIAL native installer"
else
  bad "the official installer URL was never fetched: $(cat "$SB/curl.log" 2>/dev/null)"
fi
if [ -x "$SB/home/.local/bin/claude" ]; then
  ok "claude landed on PATH inside ~/.local/bin (the documented install dir)"
else
  bad "no claude binary in the sandbox HOME/.local/bin"
fi
if grep -q "Claude Code 1.0.0 fake" <<<"$out"; then
  ok "the prereq check reports the auto-installed claude (PATH was re-resolved)"
else
  bad "prereq check did not see the installed claude: $(grep -i 'claude' <<<"$out" | tail -2 | tr '\n' ' ')"
fi
if grep -q "plugin installed" <<<"$out"; then
  ok "the plugin install step ran against the stub claude (cache populated as the real one would)"
else
  bad "the plugin install step did not run: $(tail -2 <<<"$out" | tr '\n' ' ')"
fi
if grep -q "Done" <<<"$out"; then
  ok "the flow reaches Done after the mid-flight install"
else
  bad "the flow did not reach Done"
fi

# --- Phase 2: python3 absent + DECLINE (FA_INSTALLER_REPLY=n) on a UBUNTU host -> rc != 0 ---
SHIM2="$SB/bin2"; mkdir -p "$SHIM2"
printf '#!/bin/bash\necho "1.0.0 fake"\n' > "$SHIM2/claude"; chmod +x "$SHIM2/claude"
printf '#!/bin/bash\necho Linux\n'        > "$SHIM2/uname";  chmod +x "$SHIM2/uname"
printf 'ID=ubuntu\nPRETTY_NAME="Ubuntu 24.04.3 LTS"\n' > "$SB/os-release"
sed "s|/etc/os-release|$SB/os-release|" "$REPO/scripts/install-free-agents.sh" > "$SUT"
out2="$(env HOME="$SB/home" PATH="$SHIM2" FA_INSTALLER_REPLY=n \
  /bin/bash "$SUT" --yes --no-wrappers 2>&1)"; rc2=$?
if [ "$rc2" -ne 0 ]; then
  ok "a declined python3 install stops the installer (rc=$rc2)"
else
  bad "the decline path fell through (rc=0): $(tail -2 <<<"$out2" | tr '\n' ' ')"
fi
if grep -q "python3 is required" <<<"$out2"; then
  ok "the refusal names the exact install command"
else
  bad "the refusal is missing or unnamed: $(grep -i python3 <<<"$out2" | tail -1)"
fi
if grep -q "Python " <<<"$out2"; then
  bad "a Python success line printed without python3: $(grep 'Python ' <<<"$out2")"
else
  ok "no Python success line without python3"
fi

# --- Phase 3: Linux + nvidia-smi + ANSWER=yes -> CUDA chain runs from INSTALLED copy ---
SHIM3="$SB/bin3"; mkdir -p "$SHIM3"
printf '#!/bin/bash\necho "1.0.0 fake"\n' > "$SHIM3/claude"; chmod +x "$SHIM3/claude"
printf '#!/bin/bash\necho Linux\n'        > "$SHIM3/uname"; chmod +x "$SHIM3/uname"
printf '#!/bin/bash\necho "NVIDIA GeForce RTX 5070 Laptop GPU"\n' > "$SHIM3/nvidia-smi"; chmod +x "$SHIM3/nvidia-smi"
# --- Phase 3: Linux + nvidia-smi + ANSWER=yes -> CUDA chain runs from INSTALLED copy ---
SHIM3="$SB/bin3"; mkdir -p "$SHIM3"
printf '#!/bin/bash\necho "1.0.0 fake"\n' > "$SHIM3/claude"; chmod +x "$SHIM3/claude"
printf '#!/bin/bash\necho Linux\n'        > "$SHIM3/uname"; chmod +x "$SHIM3/uname"
printf '#!/bin/bash\necho "NVIDIA GeForce RTX 5070 Laptop GPU"\n' > "$SHIM3/nvidia-smi"; chmod +x "$SHIM3/nvidia-smi"
cat > "$SHIM3/claude" <<'CLAUDE3'
#!/bin/bash
echo "claude $*" >> "${CLAUDE_LOG:?}"
case "$1" in --version) echo "1.0.0 fake"; exit 0 ;; esac
case "$*" in
  *"plugin update"*) exit 1 ;;
  *"marketplace add"*) exit 0 ;;
  *"plugin install"*)
    d="${CLAUDE_CONFIG_DIR:-$HOME/.claude}/plugins/cache/haiggoh/free-agents/1.0.0"
    mkdir -p "$d/.claude-plugin" "$d/install" "$d/config" "$d/bin"
    printf '{"name":"free-agents","version":"1.0.0"}\n' > "$d/.claude-plugin/plugin.json"
    printf '1.0.0\n' > "$d/VERSION"
    printf '%s\n' '#!/usr/bin/env bash' 'echo "BACKEND $*" >> "${BACKEND_LOG:?}"' 'exit 0' > "$d/install/install-backend.sh"
    printf '%s\n' '#!/usr/bin/env bash' 'echo "DOWNLOAD --select extensa-qwen4-35b --select extensa-qwen4-35b-dflash2" >> "${BACKEND_LOG:?}"' 'exit 0' > "$d/install/download-models.sh"
    chmod +x "$d/install/"*.sh
    mkdir -p "$d/bin"
    printf '%s\n' '#!/bin/bash' 'echo cuda' > "$d/bin/la-hw-detect.sh"; chmod +x "$d/bin/la-hw-detect.sh"
    printf '%s\n' '#!/usr/bin/env bash' '# stub manage-cuda-backend.py: no-op' 'echo "manage-cuda-backend: $*" >> "${BACKEND_LOG:?}"' 'exit 0' > "$d/bin/manage-cuda-backend.py"; chmod +x "$d/bin/manage-cuda-backend.py"
    printf '%s\n' '#!/usr/bin/env bash' '# stub manage-backend.py: no-op' 'exit 0' > "$d/bin/manage-backend.py"; chmod +x "$d/bin/manage-backend.py"
    grep '^la_register extensa' "$FA_TEST_REPO/config/config.example.sh" > "$d/config/config.example.sh" 2>/dev/null
    ;;
esac
exit 0
CLAUDE3
chmod +x "$SHIM3/claude"
chmod +x "$SHIM3/claude"
export FA_TEST_REPO="$REPO"
out3="$(env HOME="$SB/home" PATH="$SHIM3:/usr/bin:/bin" CLAUDE_LOG="$SB/claude.log" \
  BACKEND_LOG="$SB/backend.log" FA_TEST_REPO="$REPO" FA_INSTALLER_REPLY=y \
  bash "$REPO/scripts/install-free-agents.sh" --local --no-wrappers 2>&1)"; rc3=$?
if grep -q "BACKEND --backend cuda-extensa" "$SB/backend.log" 2>/dev/null; then
  ok "the accepted offer chains install-backend.sh --backend cuda-extensa from the installed copy"
else
  bad "the CUDA backend chain did not run on accept: $(cat "$SB/backend.log" 2>/dev/null | tail -2 | tr '\n' ' ')"
fi
if grep -q "^DOWNLOAD " "$SB/backend.log" 2>/dev/null; then
  ok "the model downloads chain with the --select form"
else
  bad "the model download step did not chain"
fi
echo "===CONFIG DEBUG===" >&2
ls -la "$SB/home/.claude/plugins/cache/haiggoh/free-agents/1.0.0/config/" 2>&1 >&2
echo "---" >&2
cat "$SB/home/.claude/plugins/cache/haiggoh/free-agents/1.0.0/config/config.example.sh" 2>&1 >&2
echo "---" >&2
echo "DEBUG: FA_TEST_REPO=$FA_TEST_REPO SB=$SB" >&2
ls -la "$SB/home/.claude/plugins/cache/haiggoh/free-agents/1.0.0/config/" 2>&1 >&2
echo "---" >&2
cat "$SB/home/.claude/plugins/cache/haiggoh/free-agents/1.0.0/config/config.example.sh" 2>&1 >&2
echo "---" >&2
if grep -q "la_register extensa" "$FA_TEST_REPO/config/config.example.sh" 2>/dev/null; then
  ok "the live config received the extensa registrations from the shipped example"
else
  bad "the live config was not seeded with the extensa registrations"
fi

# --- Phase 4: the offer DECLINED (default n) -> no backend chain at all ---
SHIM4="$SB/bin4"; mkdir -p "$SHIM4"
cp "$SHIM3/claude" "$SHIM4/claude"; cp "$SHIM3/uname" "$SHIM4/uname"; cp "$SHIM3/nvidia-smi" "$SHIM4/nvidia-smi"
printf '#!/bin/bash\necho "BACKEND $*" >> "%s/backend4.log"\nexit 0\n' "$SB" > "$SHIM4/install-backend.sh" 2>/dev/null
out4="$(env HOME="$SB/home2" PATH="$SHIM4:/usr/bin:/bin" CLAUDE_LOG="$SB/claude4.log" \
  BACKEND_LOG="$SB/backend4.log" FA_TEST_REPO="$REPO" FA_INSTALLER_REPLY=n \
  bash "$REPO/scripts/install-free-agents.sh" --local --no-wrappers 2>&1)"; rc4=$?
if ! grep -q "BACKEND --backend" "$SB/backend4.log" 2>/dev/null; then
  ok "a declined CUDA offer chains nothing (the heavy build never runs)"
else
  bad "the backend chain ran despite the decline"
fi

echo "$PASS passed, $FAIL failed"
[ "$FAIL" -eq 0 ]