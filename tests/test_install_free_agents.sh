#!/usr/bin/env bash
# tests/test_install_free_agents.sh — the one-line installer's interactive prereq gates
# (0.98.0): with claude absent, the installer must ASK and then install it via the OFFICIAL
# native installer (claude.ai/install.sh — claude.com/download has no Linux answer and
# `apt-get install claude` does not exist), land it on PATH, and finish the whole flow.
#
# Runs the REAL installer end to end under --yes with a shimmed HOME: `curl` serves a stub
# Claude installer (the real one refuses sudo and installs to ~/.local/bin — same shape),
# and the stub `claude` the flow produces answers every later plugin call. No network.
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
SHIM="$SB/bin"; mkdir -p "$SHIM" "$SB/home"

# fake curl: the official Claude installer URL serves a stub installer that lands a stub
# `claude` in the (sandboxed) HOME's .local/bin — the real one's documented shape.
cat > "$SHIM/curl" <<'STUB'
#!/usr/bin/env bash
echo "curl $*" >> "${CURL_LOG:?}"
case "$*" in
  *claude.ai/install.sh*)
    printf '%s\n' '# stub claude installer (the real one: home-dir install, no sudo)' \
      'mkdir -p "$HOME/.local/bin"' \
      'cat > "$HOME/.local/bin/claude" <<'"'"'CLAUDE_STUB'"'"'' \
      '#!/bin/bash' \
      'echo "claude $*" >> "${CLAUDE_LOG:?}"' \
      'case "$1" in --version) echo "1.0.0 fake"; exit 0 ;; esac' \
      'case "$*" in' \
      '  *"plugin update"*) exit 1 ;;' \
      '  *"marketplace add"*) exit 0 ;;' \
      '  *"plugin install"*)' \
      '    d="${CLAUDE_CONFIG_DIR:-$HOME/.claude}/plugins/cache/haiggoh/free-agents/1.0.0/.claude-plugin"' \
      '    mkdir -p "$d"' \
      '    printf '"'"'{"name":"free-agents","version":"1.0.0"}\n'"'"' > "$d/plugin.json"' \
      '    ;;' \
      'esac' \
      'exit 0' \
      'CLAUDE_STUB' \
      'chmod +x "$HOME/.local/bin/claude"'
    exit 0 ;;
esac
exit 0
STUB
chmod +x "$SHIM/curl"

out="$(env HOME="$SB/home" CURL_LOG="$SB/curl.log" CLAUDE_LOG="$SB/claude.log" PATH="$SHIM:/usr/bin:/bin" \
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

echo "$PASS passed, $FAIL failed"
[ "$FAIL" -eq 0 ]
