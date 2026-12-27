#!/usr/bin/env bash
# fa-which-model.sh <port> [--json] — what model did the session proxy ACTUALLY serve?
#
# Asks a running LiteLLM session proxy at 127.0.0.1:<port>/v1/messages with a throwaway
# probe (max_tokens: 1) and reads .model from the JSON — LiteLLM names the ACTUAL
# upstream (e.g. nvidia_nim/stepfun-ai/step-5-preview), not the requested spoof id.
# (Waypoint nvidia-mistral-large4-is-eol Action 2, measured 2026-12-18: sessions launched as
# Mistral Large 4 were silently served GLM 5.3 Flash / Step 5 Preview, identity unstable
# between turns. The fallback chain in config only predicts; the response proves.)
#
# Exit codes: 0 served / 2 usage or unreadable proxy yaml / 3 upstream 5xx or curl failure
#             / 4 unparsable or model-less response.
# The proxy master key is read into KEY and never echoed to stdout or stderr.
{ set +x; } 2>/dev/null  # an inherited xtrace (SHELLOPTS, bash -x) would trace KEY to stderr
set -euo pipefail

print_help() {
    cat <<'EOF'
Usage: fa-which-model.sh <port> [--json]
  What model a session proxy ACTUALLY served on a throwaway /v1/messages round trip.

Arguments:
  <port>  proxy listen port (names the proxy-<port>.yaml rundir file)
  --json  emit {"served","http","requested"} instead of a one-line human summary
  -h, --help  this text (sends no request)

Environment:
  LA_REMOTE_RUNDIR  rundir root holding proxy-<port>.yaml
                    (default: ${TMPDIR:-/tmp}/local-agents-remote, as bin/remote-session.sh:116)
  LA_FA_TIMEOUT     curl --max-time seconds for the probe (default 120; a busy lane's
                    door charge plus 429 cooling can legitimately exceed one minute)
EOF
}

usage() {  # usage [rc] — default rc 2 to stderr; usage 0 prints to stdout
    local rc="${1:-2}"
    if [ "$rc" -eq 0 ]; then print_help; else print_help >&2; fi
    exit "$rc"
}

port=""
json_only=false
for arg in "$@"; do
    case "$arg" in
        -h|--help) usage 0 ;;
        --json) json_only=true ;;
        -*) echo "fa-which-model: unknown flag: $arg" >&2; usage ;;
        *) if [ -n "$port" ]; then
               echo "fa-which-model: unexpected extra argument: $arg" >&2; usage
           fi
           port="$arg" ;;
    esac
done
[ -n "$port" ] || usage
case "$port" in
    ''|*[!0-9]*) echo "fa-which-model: port must be numeric, got '$port'" >&2; exit 2 ;;
esac

rundir="${LA_REMOTE_RUNDIR:-${TMPDIR:-/tmp}/local-agents-remote}"
proxy_yaml="$rundir/proxy-$port.yaml"
if [ ! -r "$proxy_yaml" ]; then
    echo "fa-which-model: unreadable proxy config $proxy_yaml" >&2
    exit 2
fi

# master key stays in the shell variable only — never printed (pipefail-safe on miss)
KEY=$( { grep -m1 "master_key:" "$proxy_yaml" || true; } | sed -E 's/.*master_key:[[:space:]]*//')
if [ -z "$KEY" ]; then
    echo "fa-which-model: no master_key: found in $proxy_yaml" >&2
    exit 2
fi

body='{"model":"claude-opus-5-5","max_tokens":1,"messages":[{"role":"user","content":"probe"}]}'
timeout="${LA_FA_TIMEOUT-120}"  # only UNSET defaults; a set-but-empty override is rejected below
case "$timeout" in
    ''|*[!0-9]*) echo "fa-which-model: LA_FA_TIMEOUT must be numeric, got '$timeout'" >&2; exit 2 ;;
esac
# one round trip; -w appends "\n<http_code>" after the body. The key goes to curl via
# --config - (stdin), never as -H argv — argv is ps-readable for the whole probe.
raw=$(printf 'header = "x-api-key: %s"\n' "$KEY" | curl -sS --config - \
    --max-time "$timeout" -X POST "http://127.0.0.1:$port/v1/messages" \
    -H "anthropic-version: 2023-06-01" \
    -H "content-type: application/json" \
    --data "$body" -w '\n%{http_code}' 2>/dev/null) || {
    rc=$?
    case "$rc" in
        28) echo "fa-which-model: timed out after ${timeout}s - proxy busy or slow lane (door charge / 429 cooling); retry with a higher LA_FA_TIMEOUT" >&2 ;;
        7)  echo "fa-which-model: nothing listening on 127.0.0.1:$port (proxy down?)" >&2 ;;
        *)  echo "fa-which-model: curl failed (rc $rc) reaching 127.0.0.1:$port" >&2 ;;
    esac
    exit 3
}
code="${raw##*$'\n'}"
resp="${raw%$'\n'*}"
case "$code" in
    5*) echo "fa-which-model: proxy returned HTTP $code" >&2; exit 3 ;;
    2*) : ;;
    *) echo "fa-which-model: proxy returned HTTP $code" >&2; exit 3 ;;
esac

model=$(printf '%s' "$resp" | python3 -c '
import json, sys
try:
    d = json.load(sys.stdin)
except Exception:
    sys.exit(4)
m = d.get("model") if isinstance(d, dict) else None
if not m:
    sys.exit(4)
print(m)
') || { echo "fa-which-model: unparsable or model-less proxy response" >&2; exit 4; }

if $json_only; then
    printf '{"served": "%s", "http": %s, "requested": "claude-opus-5-5"}\n' "$model" "$code"
else
    echo "served model: $model  (port $port)"
fi
