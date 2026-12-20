#!/usr/bin/env bash
# la-session-identity.sh — resolve and emit a deterministic session identity object.
#
# This is the single source of truth for session identity (local vs cloud vs free API,
# actual model, backend, provider, etc.). All launchers, hooks, statusline, and transcript
# markers MUST consume this resolver rather than deriving identity independently.
#
# Contract:
#   - Invoked with optional arguments for dry-run/inspection
#   - Prints ONE JSON object on stdout; exits 0 on success
#   - Exits 1 on unresolvable identity (with error on stderr)
#   - Deterministic: same inputs always produce same output
#
# Environment inputs (set by launchers before invocation):
#   ANTHROPIC_BASE_URL   — the endpoint the session will use (authoritative)
#   MODEL_ALIAS          — the registered alias (e.g. qwen38-27b-4bit)
#   MODEL_SPOOF          — the compatibility model ID (e.g. claude-opus-5)
#   BACKEND              — resolved backend (rapid|vllm|mlx_lm|omlx|llama_cpp)
#   BACKEND_DECLARED     — declared backend from config (may be generic "mlx")
#   LA_CUR_DIR           — model directory on disk
#   LA_CUR_THINK         — thinking mode (true|false)
#   LA_CUR_EFFORT        — effort level
#   LA_CUR_SERVE         — same as BACKEND
#   LA_CUR_SPOOF         — same as MODEL_SPOOF
#   LA_CUR_TOOLP         — tool call parser
#   LA_CUR_REASONP       — reasoning parser
#   LA_CUR_ROLES         — comma-separated roles
#   LA_CUR_REPO          — HF repo ID
#   LA_CUR_SIZE          — size in GB
#   LA_CUR_RAPID_SPEC_CONFIG — Rapid speculative config JSON
#   LA_SESSION_LAUNCHER  — which launcher initiated the session
#   LA_AUTO_MODE         — auto mode state (0|1)
#   LA_BLIND_AUTO        — blind trust auto mode (0|1)
#   LA_SESSION_ID        — stable session ID (optional, for transition tracking)
#   LA_PREV_SESSION_KIND — previous session kind for transition detection (optional)
#
# Output fields (schema version 1):
#   schema_version         — integer, increment on breaking changes
#   session_kind         — "local" | "free_api" | "cloud" | "unknown"
#   session_emoji        — display emoji for the session kind
#   compatibility_model_id   — the Claude-shaped ID the session presents as
#   actual_model_id        — the registered alias (canonical name)
#   actual_model_display   — human-readable model name
#   provider_display       — "Local (Rapid-MLX)" | "Local (vllm-mlx)" | "NVIDIA Nemotron" | "Anthropic" | etc.
#   backend_display        — resolved backend name
#   role_profile           — comma-separated roles or "untagged"
#   effort                 — effort level
#   thinking_mode          — "on" | "off" | "unknown"
#   context_policy         — autocompaction setting or "default"
#   theme_identifier       — "local-color" | "free-api-color" | "cloud-default" | "unknown"

# Load shared emoji constants (single source of truth)
# shellcheck source=../config/emoji.sh
. "$(cd "$(dirname "${BASH_SOURCE[0]}")/../config" && pwd)/emoji.sh"
#   spinner_profile_id     — identifier for spinner vocabulary
#   transcript_marker_version — version of the transcript marker format
#   evidence               — how session_kind was determined
#   unknown_fallback       — true if identity had to fall back to unknown
#   session_id             — stable unique session identifier
#   transition             — null or object with from_kind, to_kind, transition_type, timestamp
#   launcher               — which launcher initiated the session

set -uo pipefail

# --- Argument parsing (BEFORE any work) -----------------------------------
case "${1:-}" in
  -h|--help)
    sed -n '2,/^set -uo pipefail/{ /^set -uo pipefail/d; s/^# \{0,1\}//; p; }' "$0"
    exit 0 ;;
  --dry-run|--inspect) ;;   # the resolver only prints JSON, so a preview IS a normal run
  "") ;;
  *)
    printf 'la-session-identity.sh: unrecognised argument: %s\n' "$1" >&2
    printf "Try 'la-session-identity.sh --help'.\n" >&2
    exit 2 ;;
esac

# unknown_fallback tracks whether model identity could not be fully resolved.
# Initialized early so it can be set during alias resolution.
unknown_fallback=false

# --- Source config-lib for role/alias resolution --------------------------
_s="${BASH_SOURCE[0]}"; while [ -h "$_s" ]; do _d="$(cd -P "$(dirname "$_s")" && pwd)"; _s="$(readlink "$_s")"; case "$_s" in /*) ;; *) _s="$_d/$_s";; esac; done
IDENTITY_DIR="$(cd -P "$(dirname "$_s")" && pwd)"

# 0.67.0: the proxy band's ONE definition lives in config/remote-agents.sh (sourced via
# this script's own symlink-resolved dir — no hard-coded checkout path).
if [ -f "$IDENTITY_DIR/../config/remote-agents.sh" ]; then
  # shellcheck source=/dev/null
  . "$IDENTITY_DIR/../config/remote-agents.sh"
fi
command -v la_in_proxy_band >/dev/null 2>&1 || la_in_proxy_band() {
  local p="${1:-}" lo hi
  case "$p" in ''|*[!0-9]*) return 2 ;; esac
  lo="${LA_REMOTE_PROXY_PORT_MIN:-4141}"; hi="${LA_REMOTE_PROXY_PORT_MAX:-4190}"
  case "$lo" in ''|*[!0-9]*) lo=4141 ;; esac
  case "$hi" in ''|*[!0-9]*) hi=4190 ;; esac
  (( p >= lo && p <= hi ))
}
# _url_in_proxy_band <url> — loopback host + port inside the proxy band (bash 3.2-safe)
_url_in_proxy_band() {
  local url="$1" rest host port
  case "$url" in http://*|https://*) rest="${url#*://}" ;; *) return 1 ;; esac
  rest="${rest%%/*}"; rest="${rest%%\?*}"
  host="${rest%%:*}"; port="${rest##*:}"
  [ "$host" = "localhost" ] || [ "$host" = "127.0.0.1" ] || return 1
  case "$port" in ''|*[!0-9]*) return 1 ;; esac
  la_in_proxy_band "$port"
}
# normalize a loopback proxy-band URL to a synthetic token so the kind case below matches
# the BAND, not a hard-coded port list
_url_kind_token() {
  if _url_in_proxy_band "${1:-}"; then echo "free_api_proxy"; else echo "${1:-}"; fi
}

# config-lib.sh needs bash 4+: it uses `declare -A` and process substitution. macOS ships
# /bin/bash 3.2, and `#!/usr/bin/env bash` picks THAT whenever Homebrew is not on PATH --
# which is exactly what happens when a statusline or hook is spawned with a minimal
# environment. Sourcing it under 3.2 printed a wall of `declare: -A: invalid option` and
# then died on an unbound variable, emitting NO JSON while exiting 0: a silent fail-open
# that made every consumer fall back to the SPOOFED model name.
#
# So re-exec under a real bash 4+ if one is reachable, and if none is, skip the registry
# deliberately instead of crashing -- endpoint-only detection still yields a usable object.
if [ -z "${LA_IDENTITY_REEXECED:-}" ] && [ "${BASH_VERSINFO[0]:-0}" -lt 4 ]; then
  for _cand in /opt/homebrew/bin/bash /usr/local/bin/bash; do
    if [ -x "$_cand" ]; then
      export LA_IDENTITY_REEXECED=1
      exec "$_cand" "$_s" "$@"
    fi
  done
fi

LA_REGISTRY_AVAILABLE=1
if [ "${BASH_VERSINFO[0]:-0}" -lt 4 ]; then
  # No bash 4+ on this machine: say so ONCE on stderr and continue without the registry,
  # rather than sourcing a library that cannot work here.
  printf 'la-session-identity.sh: bash %s cannot load config-lib.sh (needs 4+); using endpoint-only detection\n' "${BASH_VERSINFO[0]:-?}" >&2
  LA_REGISTRY_AVAILABLE=0
  unknown_fallback=true
else
  # shellcheck source=/dev/null
  . "$IDENTITY_DIR/../config/config-lib.sh"
  la_load_config || exit 1
fi

# --- Resolve model alias if provided ---------------------------------------
if [ -n "${MODEL_ALIAS:-}" ] && [ "$LA_REGISTRY_AVAILABLE" = "1" ]; then
  _resolved="$(la_resolve_target "$MODEL_ALIAS" 2>/dev/null || true)"
  if [ -n "$_resolved" ] && [ "$_resolved" != "$MODEL_ALIAS" ]; then
    MODEL_ALIAS="$_resolved"
  fi
  if la_lookup "$MODEL_ALIAS"; then
    # Override with registry values
    MODEL_SPOOF="${LA_CUR_SPOOF%%,*}"
    BACKEND="$LA_CUR_SERVE"
    # Braces are REQUIRED on an associative-array subscript: "$LA_SERVE_DECLARED[$alias]"
    # parses as the SCALAR $LA_SERVE_DECLARED (unset) plus a literal "[alias]", so under
    # `set -u` this line killed the script right after the lookup SUCCEEDED -- no JSON, exit
    # 0, a silent fail-open that made every consumer show the spoofed model name. Default to
    # the resolved backend so a registry without the declared map still emits valid JSON.
    # shellcheck disable=SC2034  # kept: documents the brace trap above; not yet emitted in the JSON
    BACKEND_DECLARED="${LA_SERVE_DECLARED[$MODEL_ALIAS]:-$BACKEND}"
    LA_CUR_THINK="${LA_CUR_THINK:-false}"
    LA_CUR_EFFORT="${LA_CUR_EFFORT:-medium}"
    LA_CUR_ROLES="${LA_CUR_ROLES:-}"
    LA_CUR_REPO="${LA_CUR_REPO:-}"
    LA_CUR_SIZE="${LA_CUR_SIZE:-}"
    LA_CUR_RAPID_SPEC_CONFIG="${LA_CUR_RAPID_SPEC_CONFIG:-}"
  else
    # MODEL_ALIAS provided but not found in registry (e.g., remote alias not in config.example.sh).
    # Log for diagnostics and mark unknown_fallback so downstream consumers know model name is unresolved.
    printf 'la-session-identity.sh: MODEL_ALIAS "%s" not found in registry (config source: %s), falling back to endpoint-only detection\n' "$MODEL_ALIAS" "${LA_CONFIG_SOURCE:-unknown}" >&2
    unknown_fallback=true
  fi
fi

# --- Determine session kind from ENDPOINT (authoritative) ------------------
# NEVER use CLAUDE_IS_LOCAL — it leaks into later cloud sessions.
# ANTHROPIC_BASE_URL is per-process and honest.
session_kind="unknown"
session_emoji="$SESSION_EMOJI_UNKNOWN"
evidence="endpoint=unset"
provider_display="Unknown"
theme_identifier="unknown"
spinner_profile_id="unknown"

case "$(_url_kind_token "${ANTHROPIC_BASE_URL:-}")" in
  http://localhost:800[0-9]|http://localhost:8010|http://127.0.0.1:800[0-9]|http://127.0.0.1:8010)
    session_kind="local"
    session_emoji="$SESSION_EMOJI_LOCAL"
    evidence="endpoint=localhost:8000-8010 (local MLX)"
    theme_identifier="local-color"
    # Determine provider/backing from backend
    case "${BACKEND:-}" in
      rapid) provider_display="Local (Rapid-MLX)"; spinner_profile_id="rapid-local" ;;
      vllm)  provider_display="Local (vllm-mlx)"; spinner_profile_id="vllm-local" ;;
      mlx_lm) provider_display="Local (mlx_lm.server)"; spinner_profile_id="mlx_lm-local" ;;
      llama_cpp) provider_display="Local (llama.cpp)"; spinner_profile_id="llama_cpp-local" ;;
      *) provider_display="Local (unknown backend)"; spinner_profile_id="local-unknown" ;;
    esac
    ;;
  free_api_proxy)
    session_kind="free_api"
    session_emoji="$SESSION_EMOJI_FREE_API"
    evidence="endpoint=${ANTHROPIC_BASE_URL##*/} (free API proxy, band ${LA_REMOTE_PROXY_PORT_MIN:-4141}-${LA_REMOTE_PROXY_PORT_MAX:-4190})"
    # Use LA_REMOTE_PROVIDER if available, otherwise fall back to generic
    if [ -n "${LA_REMOTE_PROVIDER:-}" ]; then
      case "${LA_REMOTE_PROVIDER}" in
        nvidia) provider_display="Free API (NVIDIA)" ;;
        gemini) provider_display="Free API (Google Gemini)" ;;
        groq) provider_display="Free API (Groq)" ;;
        openrouter) provider_display="Free API (OpenRouter)" ;;
        cerebras) provider_display="Free API (Cerebras)" ;;
        cloudflare) provider_display="Free API (Cloudflare Workers AI)" ;;
        mistral) provider_display="Free API (Mistral)" ;;
        zai) provider_display="Free API (Z.ai)" ;;
        siliconflow) provider_display="Free API (SiliconFlow)" ;;
        llm7) provider_display="Free API (LLM7)" ;;
        kilo) provider_display="Free API (Kilo)" ;;
        vercel) provider_display="Free API (Vercel AI)" ;;
        sambanova) provider_display="Free API (SambaNova)" ;;
        modelscope) provider_display="Free API (ModelScope)" ;;
        *) provider_display="Free API (${LA_REMOTE_PROVIDER})" ;;
      esac
    else
      provider_display="Free API (unknown provider)"
    fi
    theme_identifier="free-api-color"
    spinner_profile_id="free-api"
    ;;
  https://api.anthropic.com*|*anthropic.com*|*llmgw*)
    session_kind="cloud"
    session_emoji="$SESSION_EMOJI_CLOUD"
    evidence="endpoint=Anthropic/gateway"
    provider_display="Anthropic (cloud)"
    theme_identifier="cloud-default"
    spinner_profile_id="cloud"
    ;;
  *)
    session_kind="unknown"
    session_emoji="$SESSION_EMOJI_UNKNOWN"
    evidence="endpoint=unrecognized (${ANTHROPIC_BASE_URL:-unset})"
    provider_display="Unknown"
    theme_identifier="unknown"
    spinner_profile_id="unknown"
    ;;
esac

# --- Build actual model display name ---------------------------------------
actual_model_display="${MODEL_ALIAS:-unknown}"
actual_model_id="${MODEL_ALIAS:-unknown}"
if [ -n "${LA_CUR_REPO:-}" ] && [ "${LA_CUR_REPO}" != "" ]; then
  actual_model_display="${actual_model_display} (${LA_CUR_REPO})"
fi
# For free_api sessions, append the actual provider model if available
if [ "$session_kind" = "free_api" ] && [ -n "${LA_REMOTE_MODEL:-}" ]; then
  # Clean up the LiteLLM model prefix (e.g., nvidia_nim/nemotron-3-ultra -> nemotron-3-ultra)
  _remote_model_clean="${LA_REMOTE_MODEL#*/}"
  actual_model_display="${actual_model_display} → ${_remote_model_clean}"
  actual_model_id="${_remote_model_clean}"
fi

# --- Human display name from the registries (0.58.2, user) -----------------
# The banner and the statusline show actual_model_display; it reads the REGISTRY name
# (remote: the roster's display field, e.g. "Mistral Large 4 (Le Chonk)"; local: the
# catalog's name column) instead of "<alias> → <provider id>". The statusline runs this
# resolver on EVERY refresh, so the lookup is awk over the generated files, never python.
# actual_model_id stays the raw id (spinner families and other consumers key on it).
# No registry row → the label built above stays, so an unregistered model is never blank.
_la_registry_display() {   # <session_kind> <alias>
  local cfg="${LA_CONFIG_DIR:-$IDENTITY_DIR/../config}" name="" f
  [ -n "$2" ] || return 0
  case "$1" in
    free_api)
      # Generated roster rows:   "alias|provider|model_id|display|tier|notes|autocompact"
      [ -f "$cfg/remote-agents.sh" ] && name=$(awk -v a="$2" '
        { s = $0; if (sub(/^[ \t]*"/, "", s) == 0) next
          n = split(s, f, "|"); if (n >= 4 && f[1] == a) { print f[4]; exit } }' \
        "$cfg/remote-agents.sh" 2>/dev/null)
      ;;
    local)
      # Catalog rows: alias|"<name> — <description>"|repo|rev|dir|…  — the per-user overlay
      # first, then the shipped catalogs; match the catalog alias (col 1) or the runtime alias
      # (col 5); the display is the name before " — ".
      # 0.58.3: the overlay comes from the shared resolver (per-user store first), SOURCED — no
      # fork on the statusline path. A bad LA_MODEL_CATALOG_LOCAL prints its error on stderr and
      # the lookup continues without the overlay: the statusline must never die.
      local overlay=""
      # shellcheck source=la-catalog-overlay.sh
      if [ -f "$IDENTITY_DIR/la-catalog-overlay.sh" ] && . "$IDENTITY_DIR/la-catalog-overlay.sh"; then
        overlay="$(la_catalog_overlay_path "$cfg")" || overlay=""
      fi
      for f in ${overlay:+"$overlay"} "$cfg/model-catalog.psv" \
               "$cfg"/model-catalog.acquisitions.*.psv; do
        [ -f "$f" ] || continue
        name=$(awk -F'|' -v a="$2" '
          /^[ \t]*#/ { next }
          NF >= 5 && ($1 == a || $5 == a) { d = $2; sub(/ — .*/, "", d); print d; exit }' \
          "$f" 2>/dev/null)
        [ -n "$name" ] && break
      done
      ;;
  esac
  printf '%s' "$name"
}
_la_display="$(_la_registry_display "$session_kind" "${MODEL_ALIAS:-}")"
[ -n "$_la_display" ] && actual_model_display="$_la_display"

# --- Determine role profile ------------------------------------------------
role_profile="${LA_CUR_ROLES:-untagged}"

# --- Determine thinking mode -----------------------------------------------
thinking_mode="unknown"
case "${LA_CUR_THINK:-}" in
  true) thinking_mode="on" ;;
  false) thinking_mode="off" ;;
esac

# --- Determine context policy ----------------------------------------------
context_policy="default"
if [ -n "${LA_AUTO_COMPACT_WINDOW:-}" ]; then
  context_policy="${LA_AUTO_COMPACT_WINDOW}"
fi

# --- Determine transcript marker version -----------------------------------
transcript_marker_version=1

# --- Determine unknown fallback --------------------------------------------
# unknown_fallback initialized early; update based on session_kind and MODEL_ALIAS
if [ "$session_kind" = "unknown" ]; then
  unknown_fallback=true
fi
if [ -z "${MODEL_ALIAS:-}" ]; then
  unknown_fallback=true
fi

# --- Generate stable session ID ----------------------------------------------
# Use a deterministic ID based on launch time, PID, and model alias.
# If LA_SESSION_ID is provided (e.g., on resume), use it instead.
if [ -n "${LA_SESSION_ID:-}" ]; then
  session_id="${LA_SESSION_ID}"
else
  # Generate: YYYYMMDD-HHMMSS-PID-alias-hash
  _ts=$(date -u +"%Y%m%d-%H%M%S")
  _pid=$$
  _alias_hash=$(printf '%s' "${MODEL_ALIAS:-unknown}" | cksum | cut -d' ' -f1 | cut -c1-6)
  session_id="${_ts}-${_pid}-${_alias_hash}"
fi

# Escape function for JSON strings (defined early for use in transition detection)
json_escape() {
  local s="$1"
  s="${s//\\/\\\\}"
  s="${s//\"/\\\"}"
  s="${s//$'\n'/\\n}"
  s="${s//$'\r'/\\r}"
  s="${s//$'\t'/\\t}"
  printf '%s' "$s"
}

# --- Detect transition -------------------------------------------------------
# If LA_PREV_SESSION_KIND is set and differs from current session_kind,
# emit a transition object. This handles resume from cloud->local, local->free_api, etc.
transition_json="null"
if [ -n "${LA_PREV_SESSION_KIND:-}" ] && [ "${LA_PREV_SESSION_KIND}" != "${session_kind}" ]; then
  _transition_type="resume"
  _from="${LA_PREV_SESSION_KIND}"
  _to="${session_kind}"
  case "${_from}:${_to}" in
    cloud:local) _transition_type="cloud-to-local" ;;
    local:cloud) _transition_type="local-to-cloud" ;;
    cloud:free_api) _transition_type="cloud-to-free-api" ;;
    free_api:cloud) _transition_type="free-api-to-cloud" ;;
    local:free_api) _transition_type="local-to-free-api" ;;
    free_api:local) _transition_type="free-api-to-local" ;;
    unknown:*) _transition_type="unknown-to-${_to}" ;;
    *:unknown) _transition_type="${_from}-to-unknown" ;;
  esac
  _transition_ts=$(date -u +"%Y-%m-%dT%H:%M:%SZ")
  transition_json=$(printf '{"from_kind":"%s","to_kind":"%s","transition_type":"%s","timestamp":"%s"}' \
    "$(json_escape "${_from}")" \
    "$(json_escape "${_to}")" \
    "$(json_escape "${_transition_type}")" \
    "$(json_escape "${_transition_ts}")")
fi

# --- Emit JSON -------------------------------------------------------------

schema_version=1

MODEL_SPOOF_ESC=$(json_escape "${MODEL_SPOOF:-unknown}")
ACTUAL_MODEL_ID_ESC=$(json_escape "$actual_model_id")
# model_alias: the launcher alias, recorded directly so csl can preselect the
# same model on resume (remote sessions overwrite actual_model_id with the
# provider model id, losing the alias). Additive field, schema stays V1.
MODEL_ALIAS_ESC=$(json_escape "${MODEL_ALIAS:-}")
ACTUAL_MODEL_DISPLAY_ESC=$(json_escape "$actual_model_display")
PROVIDER_DISPLAY_ESC=$(json_escape "$provider_display")
BACKEND_DISPLAY_ESC=$(json_escape "${BACKEND:-unknown}")
ROLE_PROFILE_ESC=$(json_escape "$role_profile")
# Resolve effort: per-session file (launcher's explicit choice) > LA_CUR_EFFORT > medium
_effort_val=""
if [ -n "${LA_SESSION_ID:-}" ]; then
    _effort_file="/tmp/claude-effort-${LA_SESSION_ID}"
    if [ -r "$_effort_file" ]; then
        _effort_val="$(cat "$_effort_file" 2>/dev/null || echo "")"
    fi
fi
if [ -z "$_effort_val" ]; then
    _effort_val="${LA_CUR_EFFORT:-medium}"
fi
_effort_val="${_effort_val:-medium}"
EFFORT_ESC=$(json_escape "$_effort_val")
THINKING_MODE_ESC=$(json_escape "$thinking_mode")
CONTEXT_POLICY_ESC=$(json_escape "$context_policy")
THEME_IDENTIFIER_ESC=$(json_escape "$theme_identifier")
SPINNER_PROFILE_ESC=$(json_escape "$spinner_profile_id")
SESSION_KIND_ESC=$(json_escape "$session_kind")
SESSION_EMOJI_ESC=$(json_escape "$session_emoji")
EVIDENCE_ESC=$(json_escape "$evidence")
LAUNCHER_ESC=$(json_escape "${LA_SESSION_LAUNCHER:-unknown}")
SESSION_ID_ESC=$(json_escape "$session_id")
# transition_json is already a valid JSON string (null or object), don't escape it

printf '{"schema_version":%d,"session_kind":"%s","session_emoji":"%s","compatibility_model_id":"%s","actual_model_id":"%s","model_alias":"%s","actual_model_display":"%s","provider_display":"%s","backend_display":"%s","role_profile":"%s","effort":"%s","thinking_mode":"%s","context_policy":"%s","theme_identifier":"%s","spinner_profile_id":"%s","transcript_marker_version":%d,"evidence":"%s","unknown_fallback":%s,"launcher":"%s","session_id":"%s","transition":%s}\n' \
  "$schema_version" \
  "$SESSION_KIND_ESC" \
  "$SESSION_EMOJI_ESC" \
  "$MODEL_SPOOF_ESC" \
  "$ACTUAL_MODEL_ID_ESC" \
  "$MODEL_ALIAS_ESC" \
  "$ACTUAL_MODEL_DISPLAY_ESC" \
  "$PROVIDER_DISPLAY_ESC" \
  "$BACKEND_DISPLAY_ESC" \
  "$ROLE_PROFILE_ESC" \
  "$EFFORT_ESC" \
  "$THINKING_MODE_ESC" \
  "$CONTEXT_POLICY_ESC" \
  "$THEME_IDENTIFIER_ESC" \
  "$SPINNER_PROFILE_ESC" \
  "$transcript_marker_version" \
  "$EVIDENCE_ESC" \
  "$unknown_fallback" \
  "$LAUNCHER_ESC" \
  "$SESSION_ID_ESC" \
  "$transition_json"

exit 0