#!/usr/bin/env bash
# test_prism_server_resolve.sh — la_prism_server (config/config-lib.sh): which PrismML
# llama-server the serve=prism hotswap branch launches. Runs the resolver against real
# directories in a temp HOME (review of e22b026: a lexical `ls | tail` picked the OLDER of
# b9999/b12368, and only <build>/bin/llama-server was found while the prism manager also
# accepts a flat <build>/llama-server).
#   --help   print this header and exit
case "${1:-}" in -h|--help) sed -n '2,7p' "$0"; exit 0 ;; "") ;; *) echo "usage: $0 [--help]" >&2; exit 2 ;; esac
set -uo pipefail
cd "$(dirname "${BASH_SOURCE[0]}")/.." || exit 1
REPO="$PWD"
pass=0 fail=0
ok()  { printf '  ✓ %s\n' "$1"; pass=$((pass+1)); }
bad() { printf '  ✗ %s\n' "$1"; fail=$((fail+1)); }

T="$(mktemp -d)"; trap 'rm -rf "$T"' EXIT
mkbin() { mkdir -p "$(dirname "$1")"; printf '#!/bin/sh\n' > "$1"; chmod +x "$1"; }
# resolve with HOME=$1 (and an optional LA_PRISM_SERVER=$2); prints "<rc> <path>"
resolve() {
  HOME="$1" LA_PRISM_SERVER="${2:-}" bash -c '. "$0/config/config-lib.sh" >/dev/null 2>&1; out="$(la_prism_server)"; printf "%s %s" "$?" "$out"' "$REPO"
}

echo "la_prism_server (serve=prism binary resolution):"

h="$T/two"; mkbin "$h/.local/prism/b9999/bin/llama-server"; mkbin "$h/.local/prism/b12368/bin/llama-server"
r="$(resolve "$h")"
[ "$r" = "0 $h/.local/prism/b12368/bin/llama-server" ] && ok "newest build by NUMBER wins (b12368 over b9999)" || bad "newest build: got '$r'"

h="$T/flat"; mkbin "$h/.local/prism/b12368/llama-server"
r="$(resolve "$h")"
[ "$r" = "0 $h/.local/prism/b12368/llama-server" ] && ok "a flat <build>/llama-server install resolves (the manager accepts it)" || bad "flat layout: got '$r'"

h="$T/ovr"; mkbin "$T/custom/bin/llama-server"; mkbin "$h/.local/prism/b12368/bin/llama-server"
r="$(resolve "$h" "$T/custom/bin")"
[ "$r" = "0 $T/custom/bin/llama-server" ] && ok "LA_PRISM_SERVER overrides the install root" || bad "override: got '$r'"

h="$T/none"; mkdir -p "$h"
r="$(resolve "$h")"
# the EXACT contract: rc 1, empty path — a 127 (a broken source) must not pass vacuously
if [ "$r" = "1 " ]; then
  ok "nothing installed -> refused rc 1 with no path (the exact contract)"
else
  bad "none installed: got '$r' (expected '1 ' — a 127/other rc means the resolver itself broke)"
fi

printf 'la_prism_server: %d passed, %d failed\n' "$pass" "$fail"
[ "$fail" -eq 0 ]
