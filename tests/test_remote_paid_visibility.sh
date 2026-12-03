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
[ "$(tier_of mistral-large-4)" = paid_only ];     check $? "paid_only row on a free provider keeps paid_only"
[ "$(tier_of nvidia-mistral-large4)" = unknown ]; check $? "free provider row unchanged (unknown)"
[ "$(tier_of zai-glm-4.5-flash)" = renewing_free ]; check $? "zai free flash row is renewing_free"

def="$("$RS" --list 2>&1)"
! printf '%s\n' "$def" | grep -q 'LLM7 (choose model)';  check $? "--list hides the paid llm7 row by default"
! printf '%s\n' "$def" | grep -q 'Mistral Large 4  ';     check $? "--list still hides the paid_only row by default"
printf '%s\n' "$def" | grep -q 'Mistral Large 4 (Le Chonk)'; check $? "--list keeps free rows"
printf '%s\n' "$def" | grep -q 'paid models hidden — pass --show-paid-only'; check $? "--list trailer says paid rows are hidden"

all="$("$RS" --list --show-paid-only 2>&1)"
row="$(printf '%s\n' "$all" | grep 'LLM7 (choose model)')"
[ -n "$row" ];                                    check $? "--show-paid-only shows the llm7 row"
case "$row" in *"$LABEL"*) check 0 "llm7 row carries the paid label" ;; *) check 1 "llm7 row carries the paid label" ;; esac
row="$(printf '%s\n' "$all" | grep 'mistral-large-4 ')"
case "$row" in *"$LABEL"*) check 0 "paid_only row carries the paid label" ;; *) check 1 "paid_only row carries the paid label" ;; esac
row="$(printf '%s\n' "$all" | grep 'Mistral Large 4 (Le Chonk)')"
case "$row" in *"$LABEL"*) check 1 "free row carries NO paid label" ;; *) check 0 "free row carries NO paid label" ;; esac

LA_REMOTE_REGISTRY_JSON=/nonexistent/registry.json "$RS" --inventory >/dev/null 2>&1
[ $? -ne 0 ];                                     check $? "an unreadable registry aborts --inventory (never lists paid rows as free)"
out="$(LA_REMOTE_REGISTRY_JSON=/nonexistent/registry.json "$RS" --list 2>&1)"; rc=$?
[ "$rc" -ne 0 ];                                  check $? "an unreadable registry aborts --list too (rc=$rc)"
case "$out" in *"LLM7 (choose model)"*) check 1 "the aborted --list printed no rows" ;; *) check 0 "the aborted --list printed no rows" ;; esac
SH="$KD/shim"; mkdir -p "$SH"; REALPY="$(command -v python3)"
printf '#!/bin/sh\ncase "$*" in *"--tier paid"*) echo x >> "%s/paid-calls" ;; esac\nexec "%s" "$@"\n' "$KD" "$REALPY" > "$SH/python3"
chmod +x "$SH/python3"
PATH="$SH:$PATH" "$RS" --inventory >/dev/null 2>&1
n=$(wc -l < "$KD/paid-calls" 2>/dev/null | tr -d ' '); n=${n:-0}
[ "$n" -eq 1 ];                                   check $? "--inventory asks the registry for the paid set exactly once (asked $n times)"

printf '\n%d passed, %d failed\n' "$PASS" "$FAIL"
[ "$FAIL" -eq 0 ]
