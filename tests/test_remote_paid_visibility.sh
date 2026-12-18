#!/usr/bin/env bash
# tests/test_remote_paid_visibility.sh — 0.69.0: rows of a PAID provider are hidden and labelled.
#
# Usage: bash tests/test_remote_paid_visibility.sh [--help]
#
# Runs the real bin/remote-session.sh (read-only modes --inventory / --list) against the shipped
# roster + registry, with LA_API_KEYS_DIR pointed at an empty temp dir so no real key is read.
# COVERED: --inventory column 4 is the EFFECTIVE tier (paid for a paid provider, paid_only kept,
# free rows unchanged); --list hides paid + paid_only rows by default and says so in a trailer;
# --list --show-paid-only shows them with the label "💳 paid — fails without credits".
set -uo pipefail
case "${1:-}" in -h|--help) sed -n 2,10p "$0" | sed 's/^# \{0,1\}//'; exit 0 ;; "") ;; *) echo "usage: $0 [--help]" >&2; exit 2 ;; esac

HERE="$(cd -P "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
RS="$HERE/../bin/remote-session.sh"
PASS=0; FAIL=0
check() { if [ "$1" -eq 0 ]; then PASS=$((PASS+1)); printf '  PASS: %s\n' "$2"; else FAIL=$((FAIL+1)); printf '  FAIL: %s\n' "$2"; fi; }
LABEL="💳 paid — fails without credits"

KD="$(mktemp -d "${TMPDIR:-/tmp}/la-paid-keys.XXXXXX")"; chmod 700 "$KD"
trap 'rm -rf "$KD"' EXIT
export LA_API_KEYS_DIR="$KD"

inv="$("$RS" --inventory 2>&1)"; rc=$?
check "$rc" "--inventory exits 0"
tier_of() { printf '%s\n' "$inv" | awk -F'\t' -v a="$1" '$1==a {print $4; exit}'; }
[ "$(tier_of llm7)" = paid ];                     check $? "llm7 (paid provider) inventory tier = paid"
[ "$(tier_of cerebras-oss120)" = paid ];          check $? "cerebras row (was trial) inventory tier = paid"
[ "$(tier_of mistral-large-4)" = paid ];          check $? "mistral row (provider paid since 0.70.0) inventory tier = paid"
[ "$(tier_of nvidia-mistral-large4)" = unknown ]; check $? "a row on a FREE provider keeps its own tier (Le Chonk on NVIDIA is not caught by the mistral name)"
[ "$(tier_of nvidia-mistral-large4)" = unknown ]; check $? "free provider row unchanged (unknown)"
[ "$(tier_of zai-glm-4.5-flash)" = renewing_free ]; check $? "zai free flash row is renewing_free"

def="$("$RS" --list 2>&1)"
! printf '%s\n' "$def" | grep -q 'LLM7 (choose model)';  check $? "--list hides the paid llm7 row by default"
! printf '%s\n' "$def" | grep -q 'Mistral Large 4  ';     check $? "--list still hides the paid_only row by default"
# 2026-12-18: Le Chonk (nvidia-mistral-large4) is RETIRED (NVIDIA 410 EOL 2026-12-15) and
# hidden via broken-nvidia-models.json — a retired row no longer rides the default list;
# --show-broken reveals it. The free/no-paid-label check below runs against that reveal.
! printf '%s\n' "$def" | grep -q 'Mistral Large 4 (Le Chonk)'; check $? "--list hides the retired Le Chonk row by default (broken-nvidia-models.json)"
printf '%s\n' "$def" | grep -q 'paid models hidden — pass --show-paid-only'; check $? "--list trailer says paid rows are hidden"

all="$("$RS" --list --show-paid-only 2>&1)"
row="$(printf '%s\n' "$all" | grep 'LLM7 (choose model)')"
[ -n "$row" ];                                    check $? "--show-paid-only shows the llm7 row"
case "$row" in *"$LABEL"*) check 0 "llm7 row carries the paid label" ;; *) check 1 "llm7 row carries the paid label" ;; esac
row="$(printf '%s\n' "$all" | grep 'mistral-large-4 ')"
case "$row" in *"$LABEL"*) check 0 "paid_only row carries the paid label" ;; *) check 1 "paid_only row carries the paid label" ;; esac
row=""
broken="$("$RS" --list --show-broken 2>&1)"
row="$(printf '%s\n' "$broken" | grep 'Mistral Large 4 (Le Chonk)')"
[ -n "$row" ];                                  check $? "--show-broken reveals the retired Le Chonk row"
case "$row" in *"$LABEL"*) check 1 "broken free row carries NO paid label" ;; *) check 0 "broken free row carries NO paid label" ;; esac

# The paid set comes from the generated roster (LA_PAID_PROVIDERS), so remote-session.sh needs no
# registry module at runtime: sandboxes that copy only a few bin/ files must keep working.
inv2="$(LA_REMOTE_REGISTRY_JSON=/nonexistent/registry.json "$RS" --inventory 2>&1)"; rc=$?
[ "$rc" -eq 0 ];                                  check $? "--inventory does not depend on the registry JSON (rc=$rc)"
[ "$(printf '%s\n' "$inv2" | awk -F'\t' '$1=="llm7" {print $4}')" = paid ]; check $? "...and still reports llm7 as paid"
SH="$KD/shim"; mkdir -p "$SH"; REALPY="$(command -v python3)"
printf '#!/bin/sh\ncase "$*" in *remote_provider_registry*) echo x >> "%s/reg-calls" ;; esac\nexec "%s" "$@"\n' "$KD" "$REALPY" > "$SH/python3"
chmod +x "$SH/python3"
PATH="$SH:$PATH" "$RS" --inventory >/dev/null 2>&1
n=$(wc -l < "$KD/reg-calls" 2>/dev/null | tr -d ' '); n=${n:-0}
[ "$n" -eq 0 ];                                   check $? "--inventory never spawns the registry module (spawned $n times)"

printf '\n%d passed, %d failed\n' "$PASS" "$FAIL"
[ "$FAIL" -eq 0 ]
