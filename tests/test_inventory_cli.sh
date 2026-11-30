#!/usr/bin/env bash
# Framework-free tests for bin/local-inference-readonly-inventory.zsh argument handling.
#
# Never runs a real inventory: every case is --help, --dry-run, or an argument error, each
# executed in a fresh temp dir with HOME pointed at it, and each asserts that NOTHING was
# created — the original defect was `--help` silently creating a ./--help/ report directory.

set -uo pipefail

HERE="$(cd -P "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO="$(cd "$HERE/.." && pwd)"
SCRIPT="$REPO/bin/local-inference-readonly-inventory.zsh"

PASS=0
FAIL=0

check() {
    local status="$1"
    local label="$2"

    if [ "$status" -eq 0 ]; then
        PASS=$((PASS + 1))
        printf 'PASS  %s\n' "$label"
    else
        FAIL=$((FAIL + 1))
        printf 'FAIL  %s\n' "$label"
    fi
}

# run_case <args...> — runs the script in a fresh temp cwd + HOME; sets OUT, ERR, RC, LEFT.
run_case() {
    local tmp
    tmp="$(mktemp -d)"
    OUT="$(cd "$tmp" && HOME="$tmp" zsh "$SCRIPT" "$@" 2>"$tmp/.stderr")"
    RC=$?
    ERR="$(cat "$tmp/.stderr")"
    rm -f "$tmp/.stderr"
    LEFT="$(cd "$tmp" && find . -mindepth 1 | sort)"
    rm -rf "$tmp"
}

run_case --help
check $(( RC != 0 )) "--help exits 0"
if printf '%s' "$OUT" | grep -q -- '--dry-run'; then check 0 "--help documents --dry-run"; else check 1 "--help documents --dry-run"; fi
if printf '%s' "$OUT" | grep -q 'HF_HOME'; then check 0 "--help documents environment variables"; else check 1 "--help documents environment variables"; fi
if [ -z "$LEFT" ]; then check 0 "--help creates nothing (was: ./--help/ report dir)"; else check 1 "--help creates nothing (was: ./--help/ report dir)"; fi

run_case -h
check $(( RC != 0 )) "-h exits 0"

run_case --dry-run
check $(( RC != 0 )) "--dry-run exits 0"
printf '%s' "$OUT" | grep -q 'Would create report directory: .*/.claude/reports/local-inference-inventory-'
check $? "--dry-run reports the default directory under HOME"
if printf '%s' "$OUT" | grep -q -- '- MODEL AND CACHE ROOTS'; then check 0 "--dry-run lists sections"; else check 1 "--dry-run lists sections"; fi
if [ -z "$LEFT" ]; then check 0 "--dry-run creates nothing"; else check 1 "--dry-run creates nothing"; fi

run_case --dry-run ./custom-report
printf '%s' "$OUT" | grep -q 'Would create report directory: ./custom-report'
check $? "--dry-run honours an explicit REPORT_DIR"
if [ -z "$LEFT" ]; then check 0 "--dry-run with REPORT_DIR creates nothing"; else check 1 "--dry-run with REPORT_DIR creates nothing"; fi

run_case --bogus
check $(( RC != 2 )) "unknown option exits 2"
if printf '%s' "$ERR" | grep -q 'unknown option: --bogus'; then check 0 "unknown option is named on stderr"; else check 1 "unknown option is named on stderr"; fi
if [ -z "$LEFT" ]; then check 0 "unknown option creates nothing"; else check 1 "unknown option creates nothing"; fi

run_case one two
check $(( RC != 2 )) "two positional arguments exit 2"

run_case --dry-run -- -dash-dir
printf '%s' "$OUT" | grep -q 'Would create report directory: -dash-dir'
check $? "-- allows a REPORT_DIR starting with a dash"

# The repo root must come from the script's own location, never a hardcoded checkout path:
# a copy of the script at a temp path must report that temp path, reached through a symlink.
copy="$(mktemp -d)/moved-checkout"
mkdir -p "$copy/bin" && cp "$SCRIPT" "$copy/bin/"
ln -s "$copy/bin/local-inference-readonly-inventory.zsh" "$copy/link.zsh"
copy="$(cd -P "$copy" && pwd)"
SCRIPT="$copy/link.zsh" run_case --dry-run
printf '%s' "$OUT" | grep -qx "Repository root: $copy"
check $? "--dry-run resolves the repo root from the script's real location"
rm -rf "$(dirname "$copy")"

printf '\n%d passed, %d failed\n' "$PASS" "$FAIL"
[ "$FAIL" -eq 0 ]
