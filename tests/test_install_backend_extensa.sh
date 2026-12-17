#!/usr/bin/env bash
# tests/test_install_backend_extensa.sh — 0.87.0 QC: install-backend.sh's cuda-extensa arm is
# EXECUTED end-to-end (dry-run), not merely declared in --help. Drives the shipped entry point
# the way a WSL2 user would, so an installer-arm typo or a broken --extensa-version parse dies
# here instead of on the user's machine (QC reviewer premortem case (c); the previous route test
# exercised manage-cuda-backend.py directly with vllm-cuda and never this path).
#
# Usage: bash tests/test_install_backend_extensa.sh
set -uo pipefail

HERE="$(cd -P "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO="$(cd "$HERE/.." && pwd)"

PASS=0; FAIL=0
ok() { PASS=$((PASS+1)); printf '  PASS: %s\n' "$1"; }
bad() { FAIL=$((FAIL+1)); printf '  FAIL: %s\n' "$1"; }

out="$(bash "$REPO/install/install-backend.sh" --backend cuda-extensa --extensa-version 0.7.0 --dry-run 2>&1)"; rc=$?
if [ "$rc" -eq 0 ] && grep -q 'cuda-extensa' <<<"$out" && grep -q '0\.7\.0' <<<"$out"; then
  ok "installer route: --backend cuda-extensa --extensa-version 0.7.0 --dry-run plans (rc 0)"
else
  bad "installer dry-run failed (rc=$rc): $(tail -4 <<<"$out" | tr '\n' ' ')"
fi

echo "$PASS passed, $FAIL failed"
[ "$FAIL" -eq 0 ]
