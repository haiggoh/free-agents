#!/usr/bin/env bash
# test_hotswap_prism_branch.sh — the SERVE=prism branch (plan 2026-12-14 M3, serve wiring).
#
# The PrismML engine is a llama.cpp fork: the branch serves the GGUF model with Atomic's
# proven serving profile (--flash-attn auto --cont-batching --parallel 2 -kvu, the T5 preset)
# and memguard's llama KV-precision flags, ending on the shared readiness tail. The binary
# comes from the promoted manager install (LA_PRISM_SERVER override, else the newest
# ~/.local/prism/b<N>, via la_prism_server); no binary refuses naming the install remedy, never a silent fallback.
set -uo pipefail
cd "$(dirname "${BASH_SOURCE[0]}")/.." || exit 1
HOTSWAP="bin/local-llm-hotswap.sh"

pass=0 fail=0
ok()  { printf '  ✓ %s\n' "$1"; pass=$((pass+1)); }
bad() { printf '  ✗ %s\n' "$1"; fail=$((fail+1)); }

echo "hotswap prism branch (M3 serve wiring):"

branch_line=$(grep -n 'if \[ "\$SERVE" = "prism" \]' "$HOTSWAP" | head -1 | cut -d: -f1)
if [ -n "$branch_line" ]; then
  ok "the SERVE=prism branch exists (line $branch_line)"
else
  bad "no SERVE=prism branch — the pin vocabulary leads nowhere"
fi

# the branch sits in the dispatch chain (after serve resolution)
serve_line=$(grep -n 'SERVE="\$LA_CUR_SERVE"\|SERVE="\$BACKEND"' "$HOTSWAP" | head -1 | cut -d: -f1)
if [ -n "$branch_line" ] && [ -n "$serve_line" ] && [ "$branch_line" -gt "$serve_line" ]; then
  ok "the branch dispatches after serve resolution (serve $serve_line < branch $branch_line)"
else
  bad "the branch is before serve resolution (serve=${serve_line:-none})"
fi

if [ -n "$branch_line" ]; then
  # the branch's own extent: start to its closing fi
  branch_end=$(awk -v a="$branch_line" 'NR>=a && /^fi$/ {print NR; exit}' "$HOTSWAP")
  [ -z "$branch_line" ] && branch_end=$branch_line
  cmd_block=$(sed -n "${branch_line},${branch_end}p" "$HOTSWAP")

  # 1. the binary resolution: the override, then the promoted install root, else the remedy
  if grep -q 'LA_PRISM_SERVER' <<< "$cmd_block"; then
    ok "the binary resolves through LA_PRISM_SERVER (documented override)"
  else
    bad "no LA_PRISM_SERVER override"
  fi
  # the install-root walk itself is exercised against real dirs by test_prism_server_resolve.sh
  if grep -q 'PRISM_SERVER="$(la_prism_server)"' <<< "$cmd_block"; then
    ok "the binary resolves through la_prism_server (the tested resolver)"
  else
    bad "the branch does not resolve the binary through la_prism_server"
  fi
  if grep -q 'mlx-vlm\|prism install\|--backend prism install' <<< "$cmd_block"; then
    ok "a missing binary refuses naming an install remedy"
  else
    bad "the refusal names no install remedy (a user cannot act on it)"
  fi
  promote_line=$(grep -n 'prism install' "$HOTSWAP" | head -1 | cut -d: -f1)
  # the exit follows the remedy's echo block (three lines), not the remedy itself
  if [ -n "$promote_line" ] && grep -q 'exit 1' <<< "$(sed -n "$((promote_line+1)),$((promote_line+3))p" "$HOTSWAP")"; then
    ok "the refusal exits non-zero (no silent fallback)"
  else
    bad "the missing-binary refusal does not exit non-zero on its own line"
  fi

  # 2. the command: the Atomic serving profile (the prism engine IS llama.cpp) + memguard
  for part in '\-m "\$MODEL_DIR"' '\-\-host 127.0.0.1' '\-\-port "\$TARGET_PORT"' \
              '\-kvu' '\-\-flash-attn auto' '\-\-cont-batching' '\-\-parallel 2'; do
    if grep -q -- "$part" <<< "$cmd_block"; then
      ok "the launch carries $part"
    else
      bad "the launch lacks $part"
    fi
  done
  if grep -q 'la-memguard-window.py.*kv-flags --backend llama' <<< "$cmd_block"; then
    ok "memguard's llama KV-precision flags apply (the engine is llama.cpp)"
  else
    bad "memguard kv-flags reuse missing (the memguard half of the launch chain)"
  fi

  # 3. the holder meta + the shared readiness tail
  if grep -q 'server_${TARGET_PORT}.meta' <<< "$cmd_block" && grep -q 'backend=prism' <<< "$cmd_block"; then
    ok "the branch writes the holder meta (reuse + reclamation work)"
  else
    bad "no holder meta — every invocation spawns a redundant process"
  fi
  if grep -q 'wait_ready "\$TARGET_PORT"' <<< "$cmd_block" && grep -q '_succeed' <<< "$cmd_block"; then
    ok "the branch ends on the shared readiness/success tail"
  else
    bad "the branch does not reach the shared readiness tail"
  fi
fi

# 4. the vocabulary lists prism (the dispatch's other half — wired earlier in this unit)
if grep -qE 'LA_SERVE_BACKENDS=.*prism' config/config-lib.sh; then
  ok "config-lib vocabulary lists prism"
else
  bad "config-lib vocabulary omits prism (the branch is unreachable by a registration)"
fi

printf 'hotswap prism branch: %d passed, %d failed\n' "$pass" "$fail"
[ "$fail" -eq 0 ]