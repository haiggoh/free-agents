#!/usr/bin/env bash
# tests/test_launcher_passthrough.sh — launch-claude-agent.sh forwards args after `--` to claude
# (headless trials: `launch-claude-agent.sh <alias> [effort] -- -p "<prompt>" --output-format json`).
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
printf '%s\n' "$out" | grep -qF 'Claude passthru: -p fix the tests --output-format json'; check $? "args after -- are shown verbatim"
printf '%s\n' "$out" | grep -qE 'Effort +: high'; check $? "effort before -- still applies"

out=$(run pt-model -- -p hi); r=$?
check $r "passthrough without an effort exits 0"
printf '%s\n' "$out" | grep -qE 'Effort +: --'; [ $? -ne 0 ]; check $? "-- is never taken as the effort"
printf '%s\n' "$out" | grep -qF 'Claude passthru: -p hi'; check $? "passthrough without effort is forwarded"

out=$(run pt-model high)
printf '%s\n' "$out" | grep -qF 'Claude passthru: (none)'; check $? "no -- means no passthrough"

echo "$PASS passed, $FAIL failed"
[ "$FAIL" -eq 0 ]
