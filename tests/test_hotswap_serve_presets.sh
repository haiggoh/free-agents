#!/usr/bin/env bash
# test_hotswap_serve_presets.sh — the llama-server launches carry Atomic Chat's proven serving
# profile as the DEFAULT (plan 2026-12-14 T5; flag-diff verified 2026-12-14: every flag exists in
# both the ggml-org b-builds Atomic serves and brew's binary — upstream features, safe to serve
# with). free-agents' own smarter parts keep governing: the dynamic -ngl heuristic stays (Atomic's
# fixed -1 OOMs the <=8GB tier) and memguard's KV flags are appended AFTER the preset so machine
# RAM protection wins any conflict. LA_LLAMA_PRESET_FLAGS replaces the default wholesale.
set -uo pipefail
cd "$(dirname "${BASH_SOURCE[0]}")/.." || exit 1
HOTSWAP="bin/local-llm-hotswap.sh"

pass=0 fail=0
ok()  { printf '  ✓ %s\n' "$1"; pass=$((pass+1)); }
bad() { printf '  ✗ %s\n' "$1"; fail=$((fail+1)); }

echo "hotswap serve presets (T5):"

# 1. The default preset array exists and carries Atomic's proven flags.
preset_line=$(grep -n '^ATOMIC_LLAMA_PRESET=' "$HOTSWAP" | head -1 | cut -d: -f1)
if [ -n "$preset_line" ]; then
  ok "the default preset array is defined (line $preset_line)"
else
  bad "no ATOMIC_LLAMA_PRESET definition found"
fi
preset_block=""
[ -n "$preset_line" ] && preset_block=$(sed -n "${preset_line},$((preset_line+2))p" "$HOTSWAP")
for flag in '--flash-attn auto' '--cont-batching' '--parallel 2' '-kvu' '--n-predict'; do
  if grep -q -- "$flag" <<< "$preset_block"; then
    ok "preset carries $flag"
  else
    bad "preset lacks $flag"
  fi
done

# 2. The preset must NOT pin -ngl: Tier B computes it dynamically (Atomic's fixed -1 OOMs
#    the small-VRAM tier this script exists for).
if grep -q -- '-ngl' <<< "$preset_block"; then
  bad "preset pins -ngl (would override the dynamic tier heuristic)"
else
  ok "preset leaves -ngl to the tier heuristic"
fi

# 3. --reasoning-budget stays OUT of the default: the plan's evidence proves the flag's
#    PRESENCE, not its value semantics per model template. Opt-in only.
if grep -q 'reasoning-budget' <<< "$preset_block"; then
  bad "preset defaults --reasoning-budget (value semantics unproven — opt-in only)"
else
  ok "reasoning-budget stays opt-in, not defaulted"
fi

# 4. BOTH llama-server launch sites (CUDA Tier B and Tier C) append the preset.
appends=$(grep -c 'LLAMA_CMD+=("${ATOMIC_LLAMA_PRESET\[@\]}")' "$HOTSWAP")
if [ "$appends" -ge 2 ]; then
  ok "both llama-server launch sites append the preset ($appends sites)"
else
  bad "preset appended at only $appends site(s) — a tier serves without it"
fi

# 5. POSITION: at every append site the preset runs BEFORE the memguard kv-flags append,
#    so machine RAM protection wins any flag conflict.
while IFS= read -r app_line; do
  mg_line=$(awk -v a="$app_line" 'NR>a && /MG_KV_FLAGS/ && /LLAMA_CMD\+=/ {print NR; exit}' "$HOTSWAP")
  if [ -n "$mg_line" ] && [ "$mg_line" -gt "$app_line" ]; then
    ok "preset (line $app_line) precedes its memguard append (line $mg_line)"
  else
    bad "preset at line $app_line is not before its memguard append (found: ${mg_line:-none})"
  fi
done < <(grep -n 'LLAMA_CMD+=("${ATOMIC_LLAMA_PRESET\[@\]}")' "$HOTSWAP" | cut -d: -f1)

# 6. The documented override switch exists.
if grep -q 'LA_LLAMA_PRESET_FLAGS' "$HOTSWAP"; then
  ok "LA_LLAMA_PRESET_FLAGS override is honoured"
else
  bad "no LA_LLAMA_PRESET_FLAGS override"
fi

# 7. --mlock is PROBED, never hardcoded: llama.cpp 1.2.x consolidated it into --load-mode mlock
#    and brew build 13368 REJECTS bare --mlock at arg parse ("error: invalid argument: --mlock",
#    found by the real-binary smoke) — the Tier-B launch could not start at all on current brew.
if grep -qE '^[[:space:]]*--mlock[[:space:]]*$' "$HOTSWAP"; then
  bad "a launch array still hardcodes --mlock (rejected by llama.cpp >= 1.2.0)"
else
  ok "no launch array hardcodes --mlock"
fi
probes=$(grep -c "grep -q -- '--load-mode'" "$HOTSWAP")
if [ "$probes" -ge 1 ]; then
  ok "the load-mode/mlock probe exists ($probes)"
else
  bad "no --load-mode/--mlock probe"
fi

printf 'hotswap serve presets: %d passed, %d failed\n' "$pass" "$fail"
[ "$fail" -eq 0 ]
