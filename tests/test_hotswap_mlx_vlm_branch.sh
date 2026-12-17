#!/usr/bin/env bash
# test_hotswap_mlx_vlm_branch.sh — the SERVE=mlx_vlm branch (plan 2026-12-14 M1-alt, serve step).
# The branch launches the promoted LANE venv's console script (LA_MLX_VLM_VENV, set by
# `manage-backend.py --backend mlx-vlm promote <version>`) with Atomic's proven serving profile,
# memguard's KV precision applied through the llama backend flags (mlx-vlm IS llama.cpp under the
# hood), and the shared readiness tail. An unpromoted machine refuses with the promote remedy —
# never a silent fallback to another engine.
set -uo pipefail
cd "$(dirname "${BASH_SOURCE[0]}")/.." || exit 1
HOTSWAP="bin/local-llm-hotswap.sh"

pass=0 fail=0
ok()  { printf '  ✓ %s\n' "$1"; pass=$((pass+1)); }
bad() { printf '  ✗ %s\n' "$1"; fail=$((fail+1)); }

echo "hotswap mlx_vlm branch (M1-alt serve step):"

# 1. The branch exists and is dispatched before any launch.
branch_line=$(grep -n 'if \[ "\$SERVE" = "mlx_vlm" \]' "$HOTSWAP" | head -1 | cut -d: -f1)
if [ -n "$branch_line" ]; then
  ok "the SERVE=mlx_vlm branch exists (line $branch_line)"
else
  bad "no SERVE=mlx_vlm branch — the pin vocabulary leads nowhere"
fi

# 2. It sits AFTER serve resolution and BEFORE any other launch (the dispatch chain's order).
serve_line=$(grep -n 'SERVE="\$LA_CUR_SERVE"\|SERVE="\$BACKEND"' "$HOTSWAP" | head -1 | cut -d: -f1)
if [ -n "$branch_line" ] && [ -n "$serve_line" ] && [ "$branch_line" -gt "$serve_line" ]; then
  ok "the branch dispatches after serve resolution (serve $serve_line < branch $branch_line)"
else
  bad "the branch is before serve resolution (serve=${serve_line:-none})"
fi
# the branch's own extent: branch start to its closing fi (so windows never read a NEIGHBOUR's
# text — the GGUF refusal below even names the llama flags as a remedy for a different lane)
branch_end=$(awk -v a="$branch_line" 'NR>=a && /^fi$/ {print NR; exit}' "$HOTSWAP")
[ -z "$branch_line" ] && branch_end=$branch_line
if [ -n "$branch_end" ] && grep -q 'exit 0' <(sed -n "${branch_line},${branch_end}p" "$HOTSWAP"); then
  ok "the branch terminates its own dispatch (exit 0, never falls through)"
else
  bad "the branch does not terminate its own dispatch"
fi

# 3. The lane-venv gate: an empty/unset LA_MLX_VLM_VENV refuses WITH THE REMEDY, never a
#    fallback to another engine (the whole point of a pin).
if [ -n "$branch_line" ]; then
  block=$(sed -n "${branch_line},$((branch_line+14))p" "$HOTSWAP")
  if grep -q 'LA_MLX_VLM_VENV' <<< "$block"; then
    ok "the branch reads the promoted LA_MLX_VLM_VENV pin"
  else
    bad "the branch never reads LA_MLX_VLM_VENV"
  fi
  if grep -q 'mlx-vlm promote' <<< "$block"; then
    ok "an unpromoted lane refuses naming the promote remedy"
  else
    bad "the refusal does not name the promote remedy (a user cannot act on it)"
  fi
  # POSITION-BOUND: the exit must follow THIS refusal's remedy line (a generic grep would
  # happily match the next refusal's exit — the drill that found it)
  promote_line=$(grep -n 'mlx-vlm promote <version>' "$HOTSWAP" | head -1 | cut -d: -f1)
  if [ -n "$promote_line" ] && grep -q 'exit 1' <<< "$(sed -n "$((promote_line+1))p" "$HOTSWAP")"; then
    ok "this refusal exits non-zero (no silent fallback)"
  else
    bad "the unpromoted-lane refusal does not exit non-zero on its own line"
  fi
fi

# 4. The launch: the venv's console script with UPSTREAM'S OWN flags — verified against
#    mlx-vlm 0.8.x's parser (cli.py): --model-dir/--host/--port. NOT llama.cpp: no -m/-c,
#    no Atomic serving profile, no memguard llama kv-flags (the T5 preset is llama-only).
if [ -n "$branch_line" ]; then
  cmd_block=$(sed -n "${branch_line},${branch_end}p" "$HOTSWAP")
  for part in '\$LA_MLX_VLM_VENV/bin/mlx_vlm.server' '\-\-model-dir "\$MODEL_DIR"' \
              '--host 127.0.0.1' '--port "\$TARGET_PORT"'; do
    if grep -q -- "$part" <<< "$cmd_block"; then
      ok "the launch carries $part"
    else
      bad "the launch lacks $part"
    fi
  done
  # the llama-only machinery must NOT appear (its presence would be a flag-parse death)
  for absent in '\-kvu' 'flash-attn' 'kv-flags --backend llama'; do
    if grep -q -- "$absent" <<< "$cmd_block"; then
      bad "the launch carries llama-only $absent (upstream mlx-vlm has no such flag)"
    else
      ok "no llama-only $absent (upstream mlx-vlm's own flags)"
    fi
  done
  # and it ends on the shared readiness tail, not its own wait loop
  tail_block="$cmd_block"
  if grep -q 'wait_ready "\$TARGET_PORT"' <<< "$tail_block" && grep -q '_succeed' <<< "$tail_block"; then
    ok "the branch ends on the shared readiness/success tail"
  else
    bad "the branch does not reach the shared readiness tail"
  fi
fi

# 5. The engine's real home: the META registration side — a model may resolve to mlx_vlm only by
#    an explicit pin (serve=mlx_vlm is in the vocabulary), never by generic substitution.
if grep -q 'mlx_vlm' config/config-lib.sh && grep -qE 'LA_SERVE_BACKENDS=.*mlx_vlm' config/config-lib.sh; then
  ok "config-lib vocabulary lists mlx_vlm (the dispatch's other half)"
else
  bad "config-lib vocabulary omits mlx_vlm (the branch is unreachable by a registration)"
fi

printf 'hotswap mlx_vlm branch: %d passed, %d failed\n' "$pass" "$fail"
[ "$fail" -eq 0 ]