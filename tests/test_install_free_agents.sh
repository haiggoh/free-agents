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
    printf '%s\n' '#!/bin/bash' 'LA_OS="${FA_TEST_OS:-linux}"; LA_HARDWARE="${FA_TEST_HW:-cuda}"' > "$d/bin/la-hw-detect.sh"; chmod +x "$d/bin/la-hw-detect.sh"
    printf '%s\n' '#!/bin/bash' 'echo "RUNTIME $*" >> "${RUNTIME_LOG:-/dev/null}"' 'exit "${RUNTIME_RC:-0}"' > "$d/bin/fa-runtime.sh"; chmod +x "$d/bin/fa-runtime.sh"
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
    printf '%s\n' '#!/usr/bin/env bash' 'echo "BACKEND $*" >> "${BACKEND_LOG:?}"' '[ "${FA_TEST_NO_TOOLKIT:-0}" = 1 ] && { echo "ERROR: no CUDA toolkit found (stub)" >&2; exit 1; }' 'exit 0' > "$d/install/install-backend.sh"
    printf '%s\n' '#!/usr/bin/env bash' 'echo "SETUP $*" >> "${BACKEND_LOG:?}"' 'exit 0' > "$d/install/setup-wsl-extensa.sh"
    printf '%s\n' '#!/usr/bin/env bash' 'echo "DOWNLOAD --select extensa-qwen4-35b --select extensa-qwen4-35b-dflash2" >> "${BACKEND_LOG:?}"' 'exit 0' > "$d/install/download-models.sh"
    chmod +x "$d/install/"*.sh
    mkdir -p "$d/bin"
    printf '%s\n' '#!/bin/bash' 'LA_OS="${FA_TEST_OS:-linux}"; LA_HARDWARE="${FA_TEST_HW:-cuda}"' > "$d/bin/la-hw-detect.sh"; chmod +x "$d/bin/la-hw-detect.sh"
    printf '%s\n' '#!/bin/bash' 'echo "RUNTIME $*" >> "${RUNTIME_LOG:-/dev/null}"' 'exit "${RUNTIME_RC:-0}"' > "$d/bin/fa-runtime.sh"; chmod +x "$d/bin/fa-runtime.sh"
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
# --- Phase 3b (2027-01-02 WSL dogfood): a CUDA box with no toolkit is OFFERED the toolkit install ---
# The engine build refuses "no CUDA toolkit found"; the installer must chain the setup script that
# installs it (and builds), not just print a re-run line that fails the same way.
# Own CLAUDE_CONFIG_DIR: under pytest a conftest fixture points it at ONE shared dir, so this phase
# would otherwise reuse an earlier phase's plugin cache (and its always-succeeding build stub).
out3b="$(env HOME="$SB/home3b" CLAUDE_CONFIG_DIR="$SB/home3b/.claude" PATH="$SHIM3:/usr/bin:/bin" CLAUDE_LOG="$SB/claude3b.log" \
  BACKEND_LOG="$SB/backend3b.log" FA_TEST_REPO="$REPO" FA_INSTALLER_REPLY=y FA_TEST_NO_TOOLKIT=1 \
  bash "$REPO/scripts/install-free-agents.sh" --local --no-wrappers 2>&1)"
if grep -q "^SETUP --skip-models" "$SB/backend3b.log" 2>/dev/null && grep -q "no CUDA toolkit found" <<<"$out3b"; then
  ok "a missing CUDA toolkit chains setup-wsl-extensa.sh --skip-models (the toolkit installer)"
else
  bad "missing toolkit was not offered the setup script: $(tail -3 "$SB/backend3b.log" 2>/dev/null | tr '\n' ' ') / $(grep -E 'toolkit|INCOMPLETE' <<<"$out3b" | head -2 | tr '\n' ' ')"
fi
if ! grep -q "CUDA engine build failed" <<<"$out3b"; then
  ok "a successful toolkit+engine setup does not report the engine build as failed"
else
  bad "engine reported failed although the setup script succeeded"
fi

# Fresh-install alias proof: every alias the installer hands download-models.sh --select must
# resolve through the shipped config, with no live config.local.sh (an empty HOME). An empty
# extraction is a failure, never a pass.
sel_aliases="$(grep -o -- '--select [A-Za-z0-9._-]*' "$REPO/scripts/install-free-agents.sh" | awk '{print $2}' | sort -u)"
if [ -z "$sel_aliases" ]; then
  bad "no --select aliases found in the installer (extraction broke)"
else
  FRESH="$SB/fresh-home"; mkdir -p "$FRESH"
  for a in $sel_aliases; do
    if env -u LA_CONFIG_DIR -u LA_LIVE_CONFIG_DIR -u LA_USER_STATE_DIR HOME="$FRESH" \
        bash -c '. "$1/config/config-lib.sh" && la_load_config >/dev/null 2>&1 && la_lookup "$2"' _ "$REPO" "$a" </dev/null; then
      ok "a fresh install resolves the downloaded alias '$a' from the shipped config"
    else
      bad "a fresh install cannot resolve '$a' (the installer downloads an alias the shipped config does not register)"
    fi
  done
fi

# --- Phase 4: the offer DECLINED (default n) -> no backend chain at all ---
SHIM4="$SB/bin4"; mkdir -p "$SHIM4"
cp "$SHIM3/claude" "$SHIM4/claude"; cp "$SHIM3/uname" "$SHIM4/uname"; cp "$SHIM3/nvidia-smi" "$SHIM4/nvidia-smi"
printf '#!/bin/bash\necho "BACKEND $*" >> "%s/backend4.log"\nexit 0\n' "$SB" > "$SHIM4/install-backend.sh" 2>/dev/null
out4="$(env HOME="$SB/home2" PATH="$SHIM4:/usr/bin:/bin" CLAUDE_LOG="$SB/claude4.log" \
  BACKEND_LOG="$SB/backend4.log" FA_TEST_REPO="$REPO" FA_INSTALLER_REPLY=n \
  bash "$REPO/scripts/install-free-agents.sh" --no-wrappers 2>&1)"; rc4=$?
if ! grep -q "BACKEND --backend" "$SB/backend4.log" 2>/dev/null; then
  ok "a declined CUDA offer chains nothing (the heavy build never runs)"
else
  bad "the backend chain ran despite the decline"
fi

# --- Phase 5 (WSL2 dogfood 2026-12-29): Linux, no brew/pipx, every prompt DECLINED ->
# the essentials still install (runtime chain, PATH line); no macOS-only hint anywhere ---
H5="$SB/home5"; mkdir -p "$H5"; : > "$H5/.bashrc"
run5() { env HOME="$H5" SHELL=/bin/bash PATH="$SHIM3:/usr/bin:/bin" CLAUDE_LOG="$SB/claude5.log" \
  BACKEND_LOG="$SB/backend5.log" RUNTIME_LOG="$SB/runtime5.log" FA_TEST_REPO="$REPO" \
  FA_INSTALLER_REPLY=n "$@" /bin/bash "$REPO/scripts/install-free-agents.sh" --no-wrappers 2>&1; }
out5="$(run5)"; rc5=$?
if grep -q "^RUNTIME ensure --yes$" "$SB/runtime5.log" 2>/dev/null; then
  ok "the runtime chain (fa-runtime.sh ensure --yes) runs even when every prompt is declined"
else
  bad "the runtime chain did not run unasked: $(cat "$SB/runtime5.log" 2>/dev/null)"
fi
if grep -qi "brew" <<<"$out5"; then
  bad "a Homebrew hint printed on Linux: $(grep -i brew <<<"$out5" | head -1)"
else
  ok "no Homebrew hint on Linux"
fi
if [ "$rc5" -eq 0 ] && grep -q "▶ Done" <<<"$out5"; then
  ok "a clean run ends Done with rc 0"
else
  bad "clean run did not end Done/rc0 (rc=$rc5): $(tail -3 <<<"$out5" | tr '\n' ' ')"
fi
if grep -q "not on your PATH in this terminal" <<<"$out5" && grep -q 'export PATH="'"$H5"'/.local/bin:$PATH"' <<<"$out5"; then
  ok "the run says THIS terminal still lacks ~/.local/bin and prints the export line"
else
  bad "no current-terminal PATH hint: $(grep -i path <<<"$out5" | tail -2 | tr '\n' ' ')"
fi
run5 >/dev/null
n5="$(grep -c "free-agents PATH: $H5/.local/bin" "$H5/.bashrc")"
if [ "$n5" = 1 ] && grep -q 'export PATH="'"$H5"'/.local/bin:$PATH"' "$H5/.bashrc"; then
  ok "~/.bashrc gets the ~/.local/bin PATH line exactly once over two runs"
else
  bad "PATH line count in ~/.bashrc is $n5: $(cat "$H5/.bashrc")"
fi
if bash -c ". '$H5/.bashrc'; case \":\$PATH:\" in *':$H5/.local/bin:'*) exit 0;; esac; exit 1"; then
  ok "sourcing the rc line really puts ~/.local/bin on PATH"
else
  bad "the rc line does not put ~/.local/bin on PATH"
fi

# --- Phase 6: a failed essential -> INCOMPLETE banner, exact re-run command, rc 1, no Done ---
out6="$(run5 RUNTIME_RC=1)"; rc6=$?
if [ "$rc6" -eq 1 ] && grep -q "INCOMPLETE" <<<"$out6" && ! grep -q "▶ Done" <<<"$out6"; then
  ok "a failed runtime step ends INCOMPLETE with rc 1 (never Done)"
else
  bad "failure not reported honestly (rc=$rc6): $(tail -4 <<<"$out6" | tr '\n' ' ')"
fi
if grep -q "re-run: .*/bin/fa-runtime.sh ensure --yes" <<<"$out6"; then
  ok "the summary names the exact re-run command"
else
  bad "no re-run command in the summary"
fi

# --- Phase 7: claude absent + every prompt DECLINED -> Claude Code still installs (essential) ---
out7="$(env HOME="$SB/home7" CURL_LOG="$SB/curl7.log" CLAUDE_LOG="$SB/claude7.log" PATH="$SHIM:$SB/home7/.local/bin:/usr/bin:/bin" \
  RUNTIME_LOG="$SB/runtime7.log" FA_INSTALLER_REPLY=n FA_TEST_REPO="$REPO" \
  bash "$REPO/scripts/install-free-agents.sh" --no-wrappers 2>&1)"; rc7=$?
if grep -q "claude.ai/install.sh" "$SB/curl7.log" 2>/dev/null && [ "$rc7" -eq 0 ]; then
  ok "Claude Code installs without asking (a 'no' cannot opt out of an essential)"
else
  bad "Claude Code was not installed under REPLY=n (rc=$rc7): $(tail -2 <<<"$out7" | tr '\n' ' ')"
fi

# --- Phase 8: --local on a cpu-only Linux box -> no backend chain, an honest message ---
out8="$(env HOME="$H5" SHELL=/bin/bash PATH="$SHIM3:/usr/bin:/bin" CLAUDE_LOG="$SB/claude8.log" \
  BACKEND_LOG="$SB/backend8.log" RUNTIME_LOG="$SB/runtime8.log" FA_TEST_HW=cpu-only FA_INSTALLER_REPLY=y \
  FA_TEST_REPO="$REPO" /bin/bash "$REPO/scripts/install-free-agents.sh" --local --no-wrappers 2>&1)"
if ! grep -q "^BACKEND" "$SB/backend8.log" 2>/dev/null && grep -q "no local backend for this machine" <<<"$out8"; then
  ok "cpu-only Linux gets no MLX backend install, and says why"
else
  bad "cpu-only box: $(cat "$SB/backend8.log" 2>/dev/null) / $(grep -i backend <<<"$out8" | head -2 | tr '\n' ' ')"
fi

# --- Phase 9: install-backend.sh on (faked) Linux never warns about Homebrew ---
SHIM9="$SB/bin9"; mkdir -p "$SHIM9"
printf '#!/bin/sh\ncase "$1" in -m) echo x86_64;; -r) echo 6.6.0;; *) echo Linux;; esac\n' > "$SHIM9/uname"; chmod +x "$SHIM9/uname"
out9="$(env HOME="$SB/home9" PATH="$SHIM9:/usr/bin:/bin" /bin/bash "$REPO/install/install-backend.sh" --backend litellm --dry-run 2>&1)"
if grep -q "Hardware:" <<<"$out9" && ! grep -q "Homebrew" <<<"$out9"; then
  ok "install-backend.sh on Linux prints no Homebrew warning"
else
  bad "install-backend.sh on Linux: $(grep -E 'Homebrew|Hardware' <<<"$out9" | head -2 | tr '\n' ' ')"
fi

# --- Phase 10 (QC 2026-12-29): claude already in ~/.local/bin but that dir not on PATH yet
# (a re-run in the same WSL terminal) -> reuse it, never re-download Claude Code ---
H10="$SB/home10"; mkdir -p "$H10/.local/bin"; cp "$SHIM3/claude" "$H10/.local/bin/claude"
env HOME="$H10" SHELL=/bin/bash PATH="$SHIM:/usr/bin:/bin" CURL_LOG="$SB/curl10.log" CLAUDE_LOG="$SB/claude10.log" \
  RUNTIME_LOG="$SB/runtime10.log" FA_INSTALLER_REPLY=n FA_TEST_REPO="$REPO" \
  /bin/bash "$REPO/scripts/install-free-agents.sh" --no-wrappers >/dev/null 2>&1
if ! grep -q "claude.ai/install.sh" "$SB/curl10.log" 2>/dev/null; then
  ok "an existing ~/.local/bin/claude off PATH is reused, not re-downloaded"
else
  bad "Claude Code was re-downloaded although ~/.local/bin/claude exists"
fi

echo "$PASS passed, $FAIL failed"
[ "$FAIL" -eq 0 ]