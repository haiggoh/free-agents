#!/usr/bin/env bash
# tests/test_launcher_passthrough.sh — launch-claude-agent.sh forwards trailing args to claude.
# Main's semantics (the merged implementation): alias, then an OPTIONAL exact effort word, then
# an optional leading `--` (dropped), then everything else verbatim through the shared
# fa_claude_flags_check gate. The dry-run shows them as `  claude flags :` (%q-escaped).
# Headless trials: `launch-claude-agent.sh <alias> [effort] -- -p "<prompt>" --output-format json`.
set -uo pipefail
HERE="$(cd -P "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO="$(cd -P "$HERE/.." && pwd)"
PASS=0; FAIL=0
check() { if [ "$1" -eq 0 ]; then PASS=$((PASS+1)); printf 'PASS  %s\n' "$2"; else FAIL=$((FAIL+1)); printf 'FAIL  %s\n' "$2"; fi; }
. "$REPO/tests/lib/sandbox.sh"
SB="$(mktemp -d "${TMPDIR:-/tmp}/la-passthru-test.XXXXXX")"; SB="$(cd -P "$SB" && pwd -P)"
trap 'rm -rf "$SB"' EXIT INT TERM HUP
la_test_sandbox "$SB" local-agent-system-prompt.txt shared-agent-shipping-rules.txt || { echo "sandbox build failed"; exit 1; }
mkdir -p "$SB/home/.models/pt-model"
echo '{"text_config": {"max_position_embeddings": 262144}, "architectures": ["Qwen3ForCausalLM"]}' > "$SB/home/.models/pt-model/config.json"
cat > "$SB/config/config.local.sh" <<EOF
LA_MODELS_DIR="$SB/home/.models"
la_register pt-model pt-model rapid qwen3_coder_xml "" false "" medium "operator" "" "" ""
EOF
run() { LA_DRY_RUN_SKIP_PREFLIGHT=1 "$SB/bin/launch-claude-agent.sh" --dry-run-skip-preflight "$@" 2>&1; }

out=$(run pt-model high -- -p "fix the tests" --output-format json); r=$?
check $r "dry-run with passthrough exits 0"
# %q escapes the space in the prompt argument; herestring, not a pipe — grep -q under
# pipefail races against the writer (SC2337)
grep -qF 'claude flags : -p fix\ the\ tests --output-format json' <<<"$out"; check $? "args after -- are shown verbatim"
grep -qE 'Effort +: high' <<<"$out"; check $? "effort before -- still applies"

out=$(run pt-model -- -p hi); r=$?
check $r "passthrough without an effort exits 0"
if grep -qE 'Effort +: --' <<<"$out"; then
    check 1 "-- is never taken as the effort"
else
    check 0 "-- is never taken as the effort"
fi
grep -qF 'claude flags : -p hi' <<<"$out"; check $? "passthrough without effort is forwarded"

# main's semantics: trailing args pass through WITHOUT a leading -- too (it is optional)
out=$(run pt-model high -p hi); r=$?
check $r "passthrough without the leading -- exits 0"
grep -qF 'claude flags : -p hi' <<<"$out"; check $? "args after the effort word are forwarded verbatim"

out=$(run pt-model high)
grep -qF 'claude flags : (none)' <<<"$out"; check $? "no trailing args means no passthrough"

echo "$PASS passed, $FAIL failed"
[ "$FAIL" -eq 0 ]
