#!/usr/bin/env bash
# la-telemetry-remote-tokrate.sh - free-agents remote API token rate telemetry.
# Prints the live output-token rate of a free-API (remote) session for the status line, read from
# that session's debug log. Usage: la-telemetry-remote-tokrate.sh [--help]
# Environment: LA_TELEMETRY_REMOTE_LOG (debug log), LA_TELEMETRY_SESSION_ID, LA_TELEMETRY_MAX_AGE_S (staleness).
set -uo pipefail

case "${1:-}" in
  -h|--help)
    sed -n '2,/^set -uo pipefail/{ /^set -uo pipefail/d; s/^# \{0,1\}//; p; }' "$0"
    exit 0 ;;
  "") : ;;
  *)
    printf 'la-telemetry-remote-tokrate.sh: unrecognised argument: %s\n' "$1" >&2
    exit 2 ;;
esac

# GATE ON THE ENDPOINT - only for free_api sessions: loopback URL on a proxy-band port.
# 0.67.0: the band's ONE definition is config/remote-agents.sh, sourced via this script's
# own symlink-resolved dir (no hard-coded checkout path).
_s="${BASH_SOURCE[0]}"; while [ -h "$_s" ]; do _d="$(cd -P "$(dirname "$_s")" && pwd)"; _s="$(readlink "$_s")"; case "$_s" in /*) ;; *) _s="$_d/$_s";; esac; done
_TELE_DIR="$(cd -P "$(dirname "$_s")" && pwd)"; unset _s _d
[ -f "$_TELE_DIR/../config/remote-agents.sh" ] && . "$_TELE_DIR/../config/remote-agents.sh"
command -v la_in_proxy_band >/dev/null 2>&1 || la_in_proxy_band() {
  local p="${1:-}" lo hi
  case "$p" in ''|*[!0-9]*) return 2 ;; esac
  lo="${LA_REMOTE_PROXY_PORT_MIN:-4141}"; hi="${LA_REMOTE_PROXY_PORT_MAX:-4190}"
  case "$lo" in ''|*[!0-9]*) lo=4141 ;; esac
  case "$hi" in ''|*[!0-9]*) hi=4190 ;; esac
  (( p >= lo && p <= hi ))
}
_url_in_proxy_band() {
  local url="$1" rest host port
  case "$url" in http://*|https://*) rest="${url#*://}" ;; *) return 1 ;; esac
  rest="${rest%%/*}"; rest="${rest%%\?*}"
  host="${rest%%:*}"; port="${rest##*:}"
  [ "$host" = "localhost" ] || [ "$host" = "127.0.0.1" ] || return 1
  case "$port" in ''|*[!0-9]*) return 1 ;; esac
  la_in_proxy_band "$port"
}
_url_in_proxy_band "${ANTHROPIC_BASE_URL:-}" || exit 0

LOG_FILE="${LA_TELEMETRY_REMOTE_LOG:-}"
if [ -z "$LOG_FILE" ]; then
    SESSION_ID="${LA_TELEMETRY_SESSION_ID:-${CLAUDE_CODE_SESSION_ID:-}}"
    if [ -n "$SESSION_ID" ]; then
        LOG_FILE="$HOME/.claude/logs/remote-streaming-$SESSION_ID.log"
    else
        LOG_FILE=$(find "$HOME/.claude/logs" -maxdepth 1 -type f -name 'remote-streaming-*.log' -exec ls -1t {} + 2>/dev/null | head -1)
    fi
fi
[ -n "$LOG_FILE" ] && [ -f "$LOG_FILE" ] || exit 0

MAX_AGE="${LA_TELEMETRY_MAX_AGE_S:-30}"
now=$(date +%s)

best_rate=""
best_ts=0

while IFS= read -r line; do
    [ -n "$line" ] || continue
    read -r ts rate _ <<EOF
$line
EOF
    [ -n "$ts" ] && [ -n "$rate" ] || continue
    # ts can have decimal point for milliseconds (e.g., 1790024317.039)
    case "$ts" in ''|*[!0-9.]*) continue ;; esac
    case "$rate" in ''|*[!0-9.]*) continue ;; esac
    # Compare using integer seconds (truncate decimal)
    ts_int="${ts%%.*}"
    if [ "$ts_int" -gt "$best_ts" ]; then
        best_ts="$ts_int"
        best_rate="$rate"
    fi
done < "$LOG_FILE"

[ -n "$best_rate" ] || exit 0

age=$((now - best_ts))
fresh=false
level="stale"
if [ "$age" -lt "$MAX_AGE" ]; then
    fresh=true
    level="ok"
fi

text="~${best_rate} tok/s"
if [ "$fresh" = "false" ]; then
    text="${text} (stale ${age}s)"
fi

printf '{"text":"%s","rate":%s,"fresh":%s,"age_s":%d,"level":"%s"}\n' \
    "$text" "$best_rate" "$fresh" "$age" "$level"
