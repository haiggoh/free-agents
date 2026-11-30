#!/usr/bin/env bash
# test_settings_tempfiles.sh — launchers must get a FRESH settings temp file on every launch,
# and the remote settings generator must be executable (both gate the theme overlay).
#
# 0.34.3 regressions: BSD mktemp only randomises TRAILING Xs, so "name.XXXXXX.json" created
# one literal file and every later launch failed "File exists" — the theme silently vanished.
# And generate-remote-settings.py lost +x in 41d4698, so the `[ -x ]` gate skipped the remote
# theme entirely. Usage: bash tests/test_settings_tempfiles.sh
set -uo pipefail
ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
pass=0; fail=0
ok()  { pass=$((pass+1)); echo "  PASS: $1"; }
bad() { fail=$((fail+1)); echo "  FAIL: $1"; }

# 1. No launcher keeps a template whose Xs are not at the end.
hits=$(grep -n 'mktemp[^|]*XXXXXX\.[a-z]' "$ROOT"/bin/*.sh 2>/dev/null || true)
if [ -z "$hits" ]; then ok "no mid-name mktemp templates in bin/*.sh"; else bad "mid-name mktemp template: $hits"; fi

# 2. The helper makes distinct .json files, twice in a row, mode 600.
T="$(mktemp -d)"; trap 'rm -rf "$T"' EXIT
eval "$(sed -n '/^la_mktemp_json() {/,/^}/p' "$ROOT/bin/remote-session.sh")"
a="$(la_mktemp_json "$T/s")"; b="$(la_mktemp_json "$T/s")"
if [ -n "$a" ] && [ -n "$b" ] && [ "$a" != "$b" ]; then ok "two calls give two files"; else bad "la_mktemp_json not unique ($a / $b)"; fi
case "$a" in *.json) ok "ends in .json";; *) bad "no .json suffix: $a";; esac
if [ "$(stat -f %Lp "$a" 2>/dev/null || stat -c %a "$a")" = "600" ]; then ok "mode 600"; else bad "mode not 600"; fi

# 2b. Each launcher defines the helper itself (inlined).
for l in launch-claude-agent.sh launch-claude-agent-rapid-auto.sh remote-session.sh; do
    if grep -q "^la_mktemp_json() {" "$ROOT/bin/$l"; then ok "$l defines la_mktemp_json"; else bad "$l lacks la_mktemp_json"; fi
done

# 3. Every generator a launcher gates on `[ -x ]` is executable in the tree.
for g in generate-remote-settings.py generate-local-settings.py merge-settings.py; do
    if [ -x "$ROOT/bin/$g" ]; then ok "$g is executable"; else bad "$g is NOT executable (launcher -x gate skips it)"; fi
done

echo "=== Summary ==="; echo "Pass: $pass  Fail: $fail"
[ "$fail" -eq 0 ]
