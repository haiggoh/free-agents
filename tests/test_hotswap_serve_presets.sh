#!/usr/bin/env bash
# test_hotswap_serve_presets.sh — the llama-server launches serve Atomic Chat's proven profile
# as the DEFAULT (plan 2026-12-14 T5), filtered to the launched binary's own --help vocabulary,
# with free-agents' smarter parts governing: the dynamic -ngl heuristic stays (Atomic's fixed -1
# OOMs the <=8GB tier), memguard's KV flags append after the preset so machine RAM protection
# wins, --reasoning-budget and --n-predict stay opt-in (presence-only evidence; n_predict's -1
# default already tracks -c), and LA_LLAMA_PRESET_FLAGS replaces the default wholesale.
# The probe is exercised as a FUNCTION against stub binaries (review 0.86.4: a help-text grep
# alone shipped an empty-array abort under bash 3.2 + set -u, and a vacuous override check).
set -uo pipefail
cd "$(dirname "${BASH_SOURCE[0]}")/.." || exit 1
HOTSWAP="bin/local-llm-hotswap.sh"

pass=0 fail=0
ok()  { printf '  ✓ %s\n' "$1"; pass=$((pass+1)); }
bad() { printf '  ✗ %s\n' "$1"; fail=$((fail+1)); }

echo "hotswap serve presets (T5):"

# 1. The default preset array exists and carries the intended flags (derived extent, not a
#    fixed 3-line window: the definition may reformat — review 0.86.4 finding d3).
preset_src=$(awk '/^ATOMIC_LLAMA_PRESET_DEFAULT=/,/^la_llama_serve_flags\(\) \{/' "$HOTSWAP" | sed '$d')
if [ -n "$preset_src" ]; then
  ok "the default preset array is defined"
else
  bad "no ATOMIC_LLAMA_PRESET_DEFAULT definition found"
fi
for flag in '--flash-attn auto' '--cont-batching' '--parallel 2' '-kvu'; do
  if grep -q -- "$flag" <<< "$preset_src"; then
    ok "preset carries $flag"
  else
    bad "preset lacks $flag"
  fi
done
for absent in '-ngl' 'reasoning-budget' 'n-predict'; do
  if grep -q -- "$absent" <<< "$preset_src"; then
    bad "preset defaults $absent (must stay out — see the comment block)"
  else
    ok "$absent stays out of the default"
  fi
done

# 2. BOTH llama-server launch sites route through the probe function, and each call is bound to
#    its launch: a LLAMA_CMD=( assembly before it and the nohup launch after it (review 0.86.4
#    finding d2: a bare count>=2 could not tell a duplicated line from a served tier).
calls=$(grep -c 'la_llama_serve_flags "$LLAMA_SERVER"' "$HOTSWAP")
if [ "$calls" -eq 2 ]; then
  ok "exactly 2 launch sites route through the probe (Tier B and Tier C)"
else
  bad "expected 2 probe call sites, found $calls"
fi
while IFS= read -r call_line; do
  cmd_line=$(awk -v a="$call_line" 'NR>a && /LLAMA_CMD=\(/ {print NR; exit}' "$HOTSWAP")
  nohup_line=$(awk -v a="$call_line" 'NR>a && /nohup "\$\{LLAMA_CMD\[@\]\}"/ {print NR; exit}' "$HOTSWAP")
  if [ -n "$cmd_line" ] && [ -n "$nohup_line" ] && [ "$call_line" -lt "$cmd_line" ] && [ "$cmd_line" -lt "$nohup_line" ]; then
    ok "probe at line $call_line feeds its launch (probe $call_line < cmd $cmd_line < nohup $nohup_line)"
  else
    bad "probe at line $call_line is not bound to a llama-server launch (cmd=${cmd_line:-none} nohup=${nohup_line:-none})"
  fi
done < <(grep -n 'la_llama_serve_flags "\$LLAMA_SERVER"' "$HOTSWAP" | cut -d: -f1)

# 3. Empty-array safety is the REAL bash-3.2 idiom, proven by EXECUTION (review 0.86.4 finding
#    a1: "${ARR[@]}" with ARR=() aborts under set -u on bash 3.2 — the machine's system bash).
safe_idioms=$(grep -cF '"${LLAMA_SERVE_FLAGS[@]+${LLAMA_SERVE_FLAGS[@]}}"' "$HOTSWAP")
if [ "$safe_idioms" -eq 2 ]; then
  ok "both assemblies use the set -u-safe empty expansion"
else
  bad "expected 2 safe expansions, found $safe_idioms"
fi
if /bin/bash -uc 'A=(); X=(b "${A[@]}")' 2>/dev/null; then
  bad "this bash accepts the bare empty expansion — the execution proof is vacuous here"
else
  ok "bare empty expansion really aborts under this bash (the bug class is reproducible)"
fi
if /bin/bash -uc 'A=(); X=(b ${A[@]+"${A[@]}"}); [ ${#X[@]} -eq 1 ]' 2>/dev/null; then
  ok "the shipped idiom really survives set -u on this bash"
else
  bad "the shipped idiom fails on this bash — wrong form shipped"
fi

# 4. The override is honoured AT BOTH SITES, anchored on the read that consumes it (review
#    0.86.4 finding d1: the old check matched the COMMENT naming the variable — vacuous).
override_reads=$(grep -c 'read -r -a LLAMA_SERVE_FLAGS <<< "\$LA_LLAMA_PRESET_FLAGS"' "$HOTSWAP")
if [ "$override_reads" -eq 2 ]; then
  ok "both launch sites consume LA_LLAMA_PRESET_FLAGS"
else
  bad "expected 2 override reads, found $override_reads"
fi
if grep -q 'never silently filtered' "$HOTSWAP"; then
  ok "the override pass-through contract is documented"
else
  bad "the override pass-through contract is not documented"
fi

# 5. THE PROBE'S DECISION TABLE, executed against stub binaries (review 0.86.4 finding d4).
func_src=$(awk '/^la_llama_serve_flags\(\) \{/,/^\}/' "$HOTSWAP")
if [ -z "$func_src" ]; then
  bad "la_llama_serve_flags not found — the table below cannot run"
fi
WORK="$(mktemp -d)"
_cleanup() { rm -rf "$WORK"; }
trap _cleanup EXIT

mkstub() { # $1 = name, stdin = help text
  printf '#!/bin/sh\ncat <<'"'"'FAEOF'"'"'\n%s\nFAEOF\n' "$(cat)" > "$WORK/$1"
  chmod +x "$WORK/$1"
}
HELP_12X='  -fa,   --flash-attn [on|off|auto]   set Flash Attention use (default: auto)
  --cont-batching                      process consecutive batches together
  -np,   --parallel N                  number of server slots
  -kvu,  --kv-unified, -no-kvu         use a single unified KV buffer
  --load-mode MODE                     mmap / mlock / mmap+mlock: mlock keeps the model in RAM'
HELP_B13171='  -fa,   --flash-attn [on|off|auto]   set Flash Attention use (default: auto)
  --cont-batching                      process consecutive batches together
  -np,   --parallel N                  number of server slots
  -kvu,  --kv-unified, -no-kvu         use a single unified KV buffer
  --mlock                              force system to keep model in RAM'
HELP_NOMLOCK='  -fa,   --flash-attn [on|off|auto]   set Flash Attention use (default: auto)
  --cont-batching                      process consecutive batches together
  -np,   --parallel N                  number of server slots
  -kvu,  --kv-unified, -no-kvu         use a single unified KV buffer'
HELP_NOKVU='  -fa,   --flash-attn [on|off|auto]   set Flash Attention use (default: auto)
  --cont-batching                      process consecutive batches together
  -np,   --parallel N                  number of server slots
  --mlock                              force system to keep model in RAM'
printf '%s\n' "$HELP_12X"     | mkstub stub-12x
printf '%s\n' "$HELP_B13171"  | mkstub stub-b13171
printf '%s\n' "$HELP_NOMLOCK" | mkstub stub-nomlock
printf '%s\n' "$HELP_NOKVU"   | mkstub stub-nokvu

flags_of() { # $1 = stub name; echoes the function's stdout; stderr to $WORK/err
  /bin/bash -c "$preset_src"$'\n'"$func_src"$'\n'"line=\"\$(la_llama_serve_flags \"\$1\" \"\${ATOMIC_LLAMA_PRESET_DEFAULT[@]}\")\"; printf '%s' \"\$line\"" \
    table "$WORK/$1" 2> "$WORK/err"
}
t() { # $1 = expected, $2 = stub, $3 = label
  got=$(flags_of "$2")
  if [ "$got" = "$1" ]; then
    ok "$3"
  else
    bad "$3: expected [$1], got [$got]"
  fi
}
t "--flash-attn auto --cont-batching --parallel 2 -kvu --load-mode mlock" stub-12x \
  "1.2.x-style help yields the load-mode mlock pair"
t "--flash-attn auto --cont-batching --parallel 2 -kvu --mlock" stub-b13171 \
  "b13171-style help yields bare --mlock"
t "--flash-attn auto --cont-batching --parallel 2 -kvu" stub-nomlock \
  "neither mlock form yields the preset only"
flags_of stub-nomlock > /dev/null
if grep -q 'WITHOUT memory locking' "$WORK/err"; then
  ok "a no-mlock build is warned about, never silently unlocked"
else
  bad "no warning for a build with neither mlock form"
fi
t "--flash-attn auto --cont-batching --parallel 2 --mlock" stub-nokvu \
  "a build without -kvu serves the preset minus -kvu (with its own mlock form)"
flags_of stub-nokvu > /dev/null
if grep -q 'does not advertise -kvu' "$WORK/err"; then
  ok "a dropped preset flag is warned about (the b13171-drift shape)"
else
  bad "no warning when a preset flag is absent from the binary"
fi

# 6. No launch array hardcodes mlock/load-mode flags — the probe owns that vocabulary.
if grep -qE '^[[:space:]]*(--mlock|--load-mode)[[:space:]]*$' "$HOTSWAP"; then
  bad "a launch array still hardcodes an mlock/load-mode flag"
else
  ok "no launch array hardcodes mlock vocabulary"
fi

# 7. The user-facing refusal path documents the profile and the override (docs stay in sync).
if grep -q 'LA_LLAMA_PRESET_FLAGS' "$HOTSWAP" && grep -q 'Atomic serving profile' "$HOTSWAP"; then
  ok "the serve=llama_cpp refusal mentions the profile and the override"
else
  bad "the serve=llama_cpp refusal was not updated with the profile/override"
fi

printf 'hotswap serve presets: %d passed, %d failed\n' "$pass" "$fail"
[ "$fail" -eq 0 ]
