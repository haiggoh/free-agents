#!/usr/bin/env bash
# local-llm-hotswap.sh — land a registered model on the first FREE port and print SUCCESS_PORT.
#
# Config-driven: the model registry + machine settings come from config/config.local.sh
# (your private overlay) or config/config.example.sh (shipped defaults). SAFE by design — it
# scans ports, reuses a healthy matching server, reclaims only frozen zombies, and NEVER kills a
# healthy model already running on another port (so it can't shut down a live local session).
# --help prints this header and exits BEFORE anything runs (config sourcing, osascript, network).
case "${1:-}" in -h|--help) awk 'NR>1 && /^#/ {sub(/^# ?/,""); print; next} NR>1 {exit}' "$0"; exit 0 ;; esac
set -uo pipefail

# Resolve symlinks so invocation via a symlink still finds this repo's config (portable).
_s="${BASH_SOURCE[0]}"; while [ -h "$_s" ]; do _d="$(cd -P "$(dirname "$_s")" && pwd)"; _s="$(readlink "$_s")"; case "$_s" in /*) ;; *) _s="$_d/$_s";; esac; done
HOTSWAP_DIR="$(cd -P "$(dirname "$_s")" && pwd)"
# shellcheck source=/dev/null
. "$HOTSWAP_DIR/../config/config-lib.sh"
la_load_config || exit 1

# --- Hardware detection for CUDA tier routing ---------------------------------
# Source la-hw-detect.sh to get LA_HARDWARE, LA_VRAM_GB, LA_CUDA_WARNING
# shellcheck source=/dev/null
. "$HOTSWAP_DIR/la-hw-detect.sh"

# Determine CUDA tier based on VRAM
# Tier A: VRAM >= 16GB → vLLM fully resident
# Tier B: VRAM <= 8GB + high system RAM → vLLM with UVM/KV offload or llama-server with -ngl
# Tier C: CPU-only (no CUDA) → llama-server CPU mode
CUDA_TIER=""
if [ "$LA_HARDWARE" = "cuda" ] && [ -n "${LA_VRAM_GB:-}" ] && [ "$LA_VRAM_GB" -gt 0 ]; then
    if [ "$LA_VRAM_GB" -ge 16 ]; then
        CUDA_TIER="A"
    else
        CUDA_TIER="B"
    fi
fi

# --- Profile-aware mode ---------------------------------------------------------
# If --profile is given, resolve through the canonical resolver and extract
# the model alias, backend, environment, resource profile, artifact path, etc.
# This replaces the direct registry lookup with a profile-aware resolution.
USE_PROFILE=false
PROFILE_ID=""
MODEL_NAME=""
EFFORT_OVERRIDE=""
LA_TEMPERATURE="${LA_TEMPERATURE:-}"   # from the environment (launcher) or --temperature below

while (( $# > 0 )); do
    case "$1" in
        --profile)
            USE_PROFILE=true
            PROFILE_ID="${2:-}"
            shift 2
            ;;
        --dry-run)
            # Not implemented here. It used to set an unused flag and then START A SERVER, so a
            # caller asking for a harmless preview got a real model load. Refuse instead; the
            # launcher's own --dry-run (launch-claude-agent.sh --dry-run) is the preview path.
            echo "local-llm-hotswap.sh: --dry-run is not supported (it would still load the model);" >&2
            echo "  use launch-claude-agent.sh --dry-run <alias> to preview a launch." >&2
            exit 2
            ;;
        --temperature)
            [[ $# -ge 2 ]] || { echo "local-llm-hotswap.sh: --temperature needs a value (0.0-2.0)" >&2; exit 2; }
            if ! python3 -c '
import math, sys
# No try/except around sys.exit: a bare `except:` also catches SystemExit, which turned the
# sys.exit(0) of every VALID value into exit 1 (0.34.5) — no local session with a temperature
# could launch. float() is the only call that can raise, so only it is guarded.
try:
    v = float(sys.argv[1])
except ValueError:
    sys.exit(1)
sys.exit(0 if math.isfinite(v) and 0.0 <= v <= 2.0 else 1)
' "$2"; then
                echo "local-llm-hotswap.sh: --temperature must be a number 0.0-2.0, got '$2'" >&2
                exit 2
            fi
            LA_TEMPERATURE="$2"
            shift 2
            ;;
        *)
            if [ -z "$MODEL_NAME" ]; then
                MODEL_NAME="$1"
            elif [ -z "$EFFORT_OVERRIDE" ]; then
                EFFORT_OVERRIDE="$1"
            fi
            shift
            ;;
    esac
done

# Canonical form (0.600 -> 0.6), so the server-reuse identity compares VALUES, not spellings.
if [ -n "$LA_TEMPERATURE" ]; then
    LA_TEMPERATURE=$(python3 -c 'import sys; print(format(float(sys.argv[1]), "g"))' "$LA_TEMPERATURE" 2>/dev/null) || {
        echo "local-llm-hotswap.sh: LA_TEMPERATURE is not a number: $LA_TEMPERATURE" >&2; exit 2; }
fi

# If using profile mode, resolve the profile and find the corresponding registry alias
if [ "$USE_PROFILE" = "true" ]; then
    if [ -z "$PROFILE_ID" ]; then
        echo "❌ --profile requires a PROFILE_ID" >&2
        exit 1
    fi
    # Resolve profile through canonical resolver
    RESOLVED_JSON=$(python3 "$HOTSWAP_DIR/la-model-profile.py" resolve "$PROFILE_ID" --json 2>/dev/null) || {
        echo "❌ Failed to resolve profile '$PROFILE_ID'" >&2
        exit 1
    }
    
    ARTIFACT_ID=$(printf '%s' "$RESOLVED_JSON" | python3 -c 'import sys,json; print(json.load(sys.stdin).get("artifact_id",""))')
    BACKEND=$(printf '%s' "$RESOLVED_JSON" | python3 -c 'import sys,json; print(json.load(sys.stdin).get("backend",""))')
    ENV_PROFILE=$(printf '%s' "$RESOLVED_JSON" | python3 -c 'import sys,json; print(json.load(sys.stdin).get("environment_profile",""))')
    RES_PROFILE=$(printf '%s' "$RESOLVED_JSON" | python3 -c 'import sys,json; print(json.load(sys.stdin).get("resource_profile",""))')
    THINK=$(printf '%s' "$RESOLVED_JSON" | python3 -c 'import sys,json; print(str(json.load(sys.stdin).get("thinking",False)).lower())')
    TOOLP=$(printf '%s' "$RESOLVED_JSON" | python3 -c 'import sys,json; p=json.load(sys.stdin).get("tool_parser"); print(p if p else "")')
    REASONP=$(printf '%s' "$RESOLVED_JSON" | python3 -c 'import sys,json; p=json.load(sys.stdin).get("reasoning_parser"); print(p if p else "")')
    FALLBACK=$(printf '%s' "$RESOLVED_JSON" | python3 -c 'import sys,json; p=json.load(sys.stdin).get("fallback"); print(p if p else "")')
    
    # Find the registry alias that maps to this artifact_id
    # Search LA_SUBDIR for the matching artifact
    REGISTRY_ALIAS=""
    for alias in "${!LA_SUBDIR[@]}"; do
        if [ "${LA_SUBDIR[$alias]}" = "$ARTIFACT_ID" ]; then
            REGISTRY_ALIAS="$alias"
            break
        fi
    done
    
    if [ -z "$REGISTRY_ALIAS" ]; then
        echo "❌ No registry alias found for artifact '$ARTIFACT_ID' (profile: $PROFILE_ID)" >&2
        exit 1
    fi
    
    MODEL_NAME="$REGISTRY_ALIAS"
    export LA_PROFILE_ID="$PROFILE_ID"
    export LA_PROFILE_ARTIFACT_ID="$ARTIFACT_ID"
    export LA_PROFILE_BACKEND="$BACKEND"
    export LA_PROFILE_ENV="$ENV_PROFILE"
    export LA_PROFILE_RESOURCE="$RES_PROFILE"
    export LA_PROFILE_THINK="$THINK"
    export LA_PROFILE_TOOLP="$TOOLP"
    export LA_PROFILE_REASONP="$REASONP"
    export LA_PROFILE_FALLBACK="$FALLBACK"
fi

LOG_FILE_BASE="$HOME/.claude/logs/vllm"
CONFIG_DIR="$HOME/.claude/logs/local-agents-configs"
mkdir -p "$CONFIG_DIR" "$(dirname "$LOG_FILE_BASE")"

# Base flag for EVERY vllm tier. --enable-auto-tool-choice is what surfaces structured tool_calls;
# without it the model's commands leak into chat as markdown. Per-model --tool-call-parser is added
# from the registry. Concurrent Claude Code requests (main turn + background calls) hit the
# single-slot SimpleEngine; LA_ADMISSION=wait makes overflow QUEUE instead of erroring (EngineBusy).
export VLLM_MLX_SIMPLE_ENGINE_LOCK_ADMISSION="$LA_ADMISSION"

# Accept a ROLE NAME as well as an alias (see la_resolve_target); an alias always wins.
if [ -n "$MODEL_NAME" ] && [ "$USE_PROFILE" = "false" ]; then
    _resolved="$(la_resolve_target "$MODEL_NAME" 2>/dev/null || true)"
    if [ -n "$_resolved" ] && [ "$_resolved" != "$MODEL_NAME" ]; then
        echo "🎯 role '$MODEL_NAME' -> $_resolved" >&2
        MODEL_NAME="$_resolved"
    fi
fi

if [ "$USE_PROFILE" = "true" ]; then
    # Use the registry alias we found for the profile's artifact
    if [ -z "$MODEL_NAME" ] || ! la_lookup "$MODEL_NAME"; then
        echo "❌ Could not find registry alias for artifact '$ARTIFACT_ID' (profile: $PROFILE_ID)" >&2
        exit 1
    fi
else
    if [ -z "$MODEL_NAME" ] || ! la_lookup "$MODEL_NAME"; then
        la_retired_hint "$MODEL_NAME" || true
        echo "Usage: $0 [--profile PROFILE_ID] <alias> [effort]"; echo "Registered aliases:"; la_aliases_help; exit 1
    fi
fi

MODEL_DIR="$LA_CUR_DIR"; SPOOF_NAME="$LA_CUR_SPOOF"; SERVE="$LA_CUR_SERVE"
TOOLP="$LA_CUR_TOOLP"; REASONP="$LA_CUR_REASONP"; THINK="$LA_CUR_THINK"
RAPID_SPEC_CONFIG="$LA_CUR_RAPID_SPEC_CONFIG"
RAPID_SPEC_CONFIG_SHA256="$(
    printf '%s' "$RAPID_SPEC_CONFIG" |
        /usr/bin/shasum -a 256 |
        awk '{print $1}'
)"
SPOOF_PRIMARY="${SPOOF_NAME%%,*}"

# Override with profile-resolved values if in profile mode
if [ "$USE_PROFILE" = "true" ]; then
    SERVE="$BACKEND"
    TOOLP="${TOOLP:-$LA_CUR_TOOLP}"
    REASONP="${REASONP:-$LA_CUR_REASONP}"
    THINK="${THINK:-$LA_CUR_THINK}"
    # Session thinking override (waypoint fa-thinking-toggle): the picker's choice beats the
    # profile's THINK too — it is a session-level decision, not a per-model default.
    case "${LA_THINKING_OVERRIDE:-}" in
        true|false) THINK="$LA_THINKING_OVERRIDE" ;;
    esac
fi

# State the backend BEFORE anything loads, and say where it came from.
echo "🔧 backend: $(la_serve_display "$MODEL_NAME")   (machine default: $LA_DEFAULT_MLX_BACKEND)"
if [ "$SERVE" = "vllm" ]; then
    echo "   ℹ️  vllm-mlx is the LEGACY lane — kept for A/B against recorded evidence. The default is rapid."
fi
if [ ! -d "$MODEL_DIR" ]; then echo "❌ model dir not found: $MODEL_DIR (check LA_MODELS_DIR / subdir in config)"; exit 1; fi
if [ -z "$(find -L "$MODEL_DIR" -type f -size +1024k -print -quit 2>/dev/null)" ]; then
    echo "❌ no weight files in $MODEL_DIR — the directory exists but holds no model (metadata-only shell)."
    echo "   This is NOT the same as 'not downloaded': something is there, so a re-download may skip it."
    echo "   Inspect with bin/la-disk-inventory.sh --empty, then re-fetch or repoint the alias."
    exit 1
fi

# --- success exit: report started-vs-reused and register the caller as a HOLDER --------------
# Every SUCCESS exit goes through here (R3, 2026-12-06). A caller that set FA_HOLDER_KIND
# (session|once|run|keep; FA_HOLDER_OWNER_PID, optional FA_HOLDER_SESSION) is recorded via
# bin/server_holders.py BEFORE SUCCESS_PORT, so the server stops when its last holder releases.
_succeed() {  # _succeed PORT STARTED(0|1)
    echo "SERVER_STARTED=$2"
    if [ "$2" = 1 ]; then
        # Fresh start: the pid written at launch (pid=$! of the nohup'd rapid/omlx/moe binary)
        # is the WRAPPER, not the listener — those backends fork a child that binds the port.
        # server_holders' stop path refuses unless meta pid == live listener (pid-reuse guard),
        # so rewrite the meta pid to the real listener now that the server is up. Measured in
        # the 0.74.0 dogfood: meta pid 96163 vs listener 98879 and the holder stop never fired.
        _lp="$(lsof -t -i ":$1" -sTCP:LISTEN 2>/dev/null | head -1)"
        _mdir="${FA_HOTSWAP_META_DIR:-$CONFIG_DIR}"
        _meta="$_mdir/server_$1.meta"
        if [ -n "$_lp" ] && [ -f "$_meta" ]; then
            sed -i '' -e "s/^pid=.*/pid=$_lp/" "$_meta"
        fi
    fi
    if [ -n "${FA_HOLDER_KIND:-}" ]; then
        if [ -n "${FA_HOLDER_SESSION:-}" ]; then
            _hid=$(python3 "$HOTSWAP_DIR/server_holders.py" add "$1" "$FA_HOLDER_KIND" \
                "${FA_HOLDER_OWNER_PID:-$PPID}" --session "$FA_HOLDER_SESSION") || _hid=""
        else
            _hid=$(python3 "$HOTSWAP_DIR/server_holders.py" add "$1" "$FA_HOLDER_KIND" \
                "${FA_HOLDER_OWNER_PID:-$PPID}") || _hid=""
        fi
        if [ -n "$_hid" ]; then
            echo "HOLDER_ID=$_hid"
        else
            # M5 QC finding 7: a failed registration must be LOUD, not silently "no holder":
            # the 6h idle sweep is the fallback, but the caller should see the registry failed.
            echo "HOLDER_REGISTER_FAILED=1 (holder registry failed; idle sweep is the fallback)" >&2
        fi
    fi
    echo "SUCCESS_PORT=$1"
}

# --- bounded readiness wait (dumps log tail + PID liveness on timeout; validates identity) ----
wait_ready() {
    local port="$1" logf="$2" label="${3:-server}" pid="${4:-}" expected_id="${5:-}"
    local timeout="${HOTSWAP_READY_TIMEOUT:-480}"
    local deadline=$(( SECONDS + timeout ))
    until curl -s --max-time 2 "http://localhost:$port/v1/models" > /dev/null 2>&1; do
        # A server that has EXITED will never answer: say so now, not at the deadline (a dead
        # interpreter once looked like 480 s of "loading", 2026-10-30).
        if [ -n "$pid" ] && ! kill -0 "$pid" 2>/dev/null; then
            { echo "❌ $label startup FAILED — pid $pid DEAD (exited before serving; port $port, log $logf)"
              echo "   --- last 80 log lines ---"; tail -n 80 "$logf" 2>/dev/null; } >&2
            exit 1
        fi
        if (( SECONDS >= deadline )); then
            { echo "❌ $label startup FAILED — /v1/models silent after ${timeout}s (port $port, log $logf)"
              if [ -n "$pid" ]; then kill -0 "$pid" 2>/dev/null \
                 && echo "   pid $pid ALIVE (loading/wedged)" || echo "   pid $pid DEAD (crashed — see log)"; fi
              echo "   --- last 80 log lines ---"; tail -n 80 "$logf" 2>/dev/null; } >&2
            exit 1
        fi
        sleep 2
    done
    if [ -n "$expected_id" ]; then
        local observed
        observed=$(curl -s --max-time 4 "http://localhost:$port/v1/models" 2>/dev/null | grep -oE '"id"[[:space:]]*:[[:space:]]*"[^"]*"' | sed -E 's/.*:[[:space:]]*"([^"]*)"/\1/' | tr '\n' ' ')
        case " $observed " in *" $expected_id "*) : ;; *) echo "⚠️  $label: expected id '$expected_id' not in /v1/models (observed: ${observed:-none})." >&2 ;; esac
    fi
}

# _require_backend_bin <label> <binary> -> returns only when the binary can RUN; otherwise prints
# why and the one repair command, and exits 1 BEFORE any "Launching" line or port is claimed.
# Every launch branch calls this: a dead binary must fail here in milliseconds, not at wait_ready's
# deadline (measured 2026-10-30: `[ -x ]` passed a venv whose base Python was gone).
_require_backend_bin() {
    local label="$1" bin="$2" why
    if why="$(la_backend_bin_health "$bin" 2>&1)"; then return 0; fi
    echo "❌ $label cannot run: ${why#broken: }" >&2
    echo "   Repair:  $(la_backend_repair_hint "$bin")" >&2
    exit 1
}

# --- readiness gate: one real minimal generation, retried until the deadline (2026-12-08
# dispatch guards T5-1): a slow first generation (23 s measured on 2026-12-08) gets the
# REMAINING window as --max-time — never a fixed short cap — and a failure at the deadline is
# FATAL (the caller exits 1 before SUCCESS_PORT). /v1/models answering 200 is not readiness.
_preflight_warmup() {
    local port="$1" spoof="$2" label="${3:-server}"
    local timeout="${HOTSWAP_LOADED_TIMEOUT:-${HOTSWAP_READY_TIMEOUT:-480}}"
    [ "${LA_HOTSWAP_PREFLIGHT:-1}" = "0" ] && { echo "✅ $label ready (preflight disabled)"; return 0; }
    local deadline=$(( SECONDS + timeout )) resp
    while :; do
        local remaining=$(( deadline - SECONDS ))
        [ "$remaining" -le 0 ] && break
        resp=$(curl -s --max-time "$remaining" -X POST "http://localhost:$port/v1/chat/completions" \
            -H "Content-Type: application/json" \
            -d "{\"model\":\"$spoof\",\"messages\":[{\"role\":\"user\",\"content\":\"hi\"}],\"max_tokens\":3}" 2>/dev/null) || resp=""
        if grep -q '"choices"' <<< "$resp"; then
            echo "✅ $label ready — a real generation answered"
            return 0
        fi
        [ "$remaining" -le 0 ] && break
        sleep 2
    done
    echo "❌ $label not ready — no real generation within ${timeout}s (port $port, last: ${resp:0:200})" >&2
    return 1
}

# --- Memory guard: per-model KV precision (Phase 4 plumbing) ------------------------------------
# Read BEFORE the port scan and refuse BEFORE any kill path: the scan reclaims zombie ports and
# LA_HOTSWAP_FORCE_FRESH kills healthy servers, and a refused precision must never take a server
# down with it (workflow review: a refusal after the kill paths strands the user with nothing).
# The menu store is the one source (session_menu_state.py kv-get); a read failure fails open to
# `auto`. `auto` skips the kv-flags call entirely (never refused, empty flags) — no extra spawn on
# the default path.
MG_KV="$(python3 "$HOTSWAP_DIR/session_menu_state.py" kv-get "$MODEL_NAME" 2>/dev/null || echo auto)"
MG_KV_FLAGS=""
if [ "$SERVE" = "rapid" ] && [ "$MG_KV" != "auto" ]; then
    if ! MG_KV_FLAGS="$(python3 "$HOTSWAP_DIR/la-memguard-window.py" kv-flags --backend rapid --model-id "${LA_REPO[$MODEL_NAME]:-$MODEL_DIR}" --kv "$MG_KV")"; then
        echo "🛑 Not launching $MODEL_NAME — the RAM usage out-of-memory protection refused its saved KV precision." >&2
        echo "   Back to the backend default with:  session_menu_state.py kv-set $MODEL_NAME auto" >&2
        exit 1
    fi
fi

# Weight-format gate (2026-10-25). An MLX backend can only read an MLX serialization: a foreign
# bundle loads for tens of seconds and then dies inside strict load_weights, which reaches the
# session as a 409 "unavailable after a previous load failure" naming no cause and no fix —
# measured on ~/.models/deepseek-v4-flash-0731-coder (weight_format=mxtq plus *.tq_bundle keys:
# 53 GB loaded, then `ValueError: Received 46 parameters not in model`). Read the artifact's own
# declaration BEFORE the port scan, exactly like the KV refusal above, so a refusal can never take
# a running server down with it. The verdict comes from bin/la-detect-backend.py --gate, so this
# rule has ONE implementation (and one set of tests); LA_GATE_WEIGHT_FORMAT=0 is the escape hatch
# for an operator whose engine does read the format (a newer runtime than this checkout knows).
if [ "${LA_GATE_WEIGHT_FORMAT:-1}" != "0" ]; then
  case "$SERVE" in
    rapid|vllm|mlx_lm|omlx|mlx_vlm)
      if ! _fmt_gate="$(python3 "$HOTSWAP_DIR/la-detect-backend.py" --gate "$MODEL_DIR" 2>/dev/null)"; then
        echo "🛑 Not launching $MODEL_NAME on $SERVE — its weights are not readable by an MLX engine." >&2
        [ -n "$_fmt_gate" ] && echo "   $_fmt_gate" >&2
        echo "   Set the alias's serve to the runtime named above, install it, or re-point the alias at an MLX build." >&2
        echo "   Override once you know your engine reads it:  LA_GATE_WEIGHT_FORMAT=0" >&2
        exit 1
      fi ;;
  esac
fi

echo "Scanning ports $LA_PORT_START-$LA_PORT_MAX for a free slot (config: ${LA_CONFIG_SOURCE})..."
TARGET_PORT=""
for ((port=LA_PORT_START; port<=LA_PORT_MAX; port++)); do
    if lsof -i :$port -sTCP:LISTEN -t >/dev/null 2>&1; then
        CURRENT_IDS=$(curl -s --max-time 4 "http://localhost:$port/v1/models" | grep -oE '"id"[[:space:]]*:[[:space:]]*"[^"]*"' | sed -E 's/.*:[[:space:]]*"([^"]*)"/\1/')
        CURRENT_MODEL=$(printf '%s\n' "$CURRENT_IDS" | head -n 1)

        if [ "$SERVE" = "rapid" ] || [ "$SERVE" = "omlx" ] || [ "$SERVE" = "moespresso" ] || [ "$SERVE" = "extensa" ] || [ "$SERVE" = "mlx_vlm" ]; then
            _meta="$CONFIG_DIR/server_${port}.meta"
            _listener_pid=$(lsof -t -i ":$port" -sTCP:LISTEN 2>/dev/null | head -1)
            _meta_backend=$(awk -F= '$1=="backend"{print substr($0,index($0,"=")+1)}' "$_meta" 2>/dev/null)
            _meta_alias=$(awk -F= '$1=="alias"{print substr($0,index($0,"=")+1)}' "$_meta" 2>/dev/null)
            _meta_model=$(awk -F= '$1=="model_dir"{print substr($0,index($0,"=")+1)}' "$_meta" 2>/dev/null)
            _meta_spec=$(awk -F= '$1=="spec_config_sha256"{print substr($0,index($0,"=")+1)}' "$_meta" 2>/dev/null)
            _meta_temp=$(awk -F= '$1=="temperature"{print substr($0,index($0,"=")+1)}' "$_meta" 2>/dev/null)
            _meta_pid=$(awk -F= '$1=="pid"{print $2}' "$_meta" 2>/dev/null)
            _meta_kv=$(awk -F= '$1=="kv_dtype"{print substr($0,index($0,"=")+1)}' "$_meta" 2>/dev/null)
            [ -n "$_meta_kv" ] || _meta_kv="auto"   # a pre-memory-guard meta served the backend default
            # ★ MoEspresso serves the PACKAGE, not a spoof id: measured 2026-10-25, its
            # /v1/chat/completions accepts and ECHOES any model name, and GET /v1/models returns
            # {"error": {"message": "not found"}} — there is no model-list route at all. So the
            # advertised-id test below can never be satisfied, and a healthy MoEspresso server
            # would never be reused: every launch would start a fresh 57 GB one. For that
            # backend the served identity IS the package, which the meta file already pins
            # (backend + alias + model_dir + a live pid); the id check stays for the others.
            if [ "$SERVE" = "moespresso" ]; then
                _served_ok=1
            elif grep -qxF -- "$SPOOF_PRIMARY" <<<"$CURRENT_IDS"; then
                _served_ok=1
            else
                _served_ok=0
            fi
            if [ "${LA_HOTSWAP_FORCE_FRESH:-0}" != "1" ] &&
               [ "$_meta_backend" = "$SERVE" ] &&
               [ "$_meta_alias" = "$MODEL_NAME" ] &&
               [ "$_meta_model" = "$MODEL_DIR" ] &&
               [ "$_meta_spec" = "$RAPID_SPEC_CONFIG_SHA256" ] &&
               [ "$_meta_temp" = "${LA_TEMPERATURE:-}" ] &&
               [ "$_meta_kv" = "$MG_KV" ] &&
               [ -n "$_listener_pid" ] &&
               [ "$_listener_pid" = "$_meta_pid" ] &&
               [ "$_served_ok" = 1 ]; then
                echo "✅ $MODEL_NAME already healthy via $SERVE on port $port."
                # The served id is the spoof for both backends; say so, so the launcher's
                # DISPATCH_MODEL contract holds on reuse exactly as on a fresh launch.
                echo "DISPATCH_MODEL=$SPOOF_PRIMARY"
                _succeed "$port" 0; exit 0
            fi
            # Same model on the same backend but a different KV precision: the chain above
            # declined the reuse, so a fresh server will take the new setting. Say WHY — this
            # is the one config the healthy-reuse seam silently ate before Phase 4's review.
            if [ "$_meta_backend" = "$SERVE" ] && [ "$_meta_alias" = "$MODEL_NAME" ] && \
               [ "$_meta_model" = "$MODEL_DIR" ] && [ "$_meta_kv" != "$MG_KV" ]; then
                echo "ℹ️ Port $port serves $MODEL_NAME with kv=$_meta_kv, but the saved precision is $MG_KV — a fresh server will pick up the new setting; the old one keeps running (kill $_meta_pid to reclaim the port)."
            fi
        fi

        if [ -n "$CURRENT_MODEL" ]; then HEALTH="alive:$CURRENT_MODEL"; else
            HEALTH=$(curl -s --max-time 25 -X POST "http://localhost:$port/v1/chat/completions" -H "Content-Type: application/json" \
                     -d '{"model":"probe","messages":[{"role":"user","content":"p"}],"max_tokens":1}'); fi
        if [ -z "$HEALTH" ]; then
            echo "⚠️ Port $port frozen (zombie). Reclaiming..."; TARGET_PID=$(lsof -t -i :$port -sTCP:LISTEN)
            [ -n "$TARGET_PID" ] && { kill -9 "$TARGET_PID"; sleep 1; }; TARGET_PORT=$port; break
        elif grep -qxF -- "$MODEL_NAME" <<<"$CURRENT_IDS" || grep -qxF -- "$MODEL_DIR" <<<"$CURRENT_IDS"; then
            echo "✅ $MODEL_NAME already healthy on port $port."
            if [ "${LA_HOTSWAP_FORCE_FRESH:-0}" = "1" ]; then
                echo "   (LA_HOTSWAP_FORCE_FRESH=1 — restarting to pick up changed config)"
                _pid=$(lsof -t -i ":$port" -sTCP:LISTEN 2>/dev/null | head -1)
                [ -n "$_pid" ] && { kill -9 "$_pid"; sleep 1; }
                TARGET_PORT=$port; break
            fi
            _pid=$(lsof -t -i ":$port" -sTCP:LISTEN 2>/dev/null | head -1)
            _rt=$(ps -o command= -p "${_pid:-0}" 2>/dev/null | grep -o -- "--timeout [0-9.]*" | awk '{print $2}')
            if [ -n "$_rt" ] && [ "${_rt%%.*}" -lt "$LA_SERVER_TIMEOUT_S" ] 2>/dev/null; then
                echo "⚠️  That server runs --timeout ${_rt}s, below this config's ${LA_SERVER_TIMEOUT_S}s."
                echo "    Streaming turns longer than ${_rt}s get killed server-side and retried."
                echo "    Restart it to pick up the current setting:  kill $_pid  (then relaunch)"
            elif [ -z "$_rt" ]; then
                echo "⚠️  That server was started without --timeout, so it uses vllm-mlx's 300s default:"
                echo "    any streaming turn over 5 min is killed server-side, then retried from scratch."
                echo "    Restart it to pick up ${LA_SERVER_TIMEOUT_S}s:  kill ${_pid:-<pid on port $port>}  (then relaunch)"
            fi
            _succeed "$port" 0; exit 0
        fi
        # Name the occupant honestly: the advertised id when there is one, else what the meta
        # file records (MoEspresso advertises no model list, so CURRENT_MODEL is empty there and
        # this message used to read "busy serving ''"). The meta was already read this iteration
        # for the reuse check, so the answer is free.
        _occupant="$CURRENT_MODEL"
        if [ -z "$_occupant" ] && [ -n "${_meta:-}" ] && [ -f "${_meta:-}" ]; then
            _occ_alias=$(awk -F= '$1=="alias"{print substr($0,index($0,"=")+1)}' "$_meta" 2>/dev/null)
            _occ_dir=$(awk -F= '$1=="model_dir"{print substr($0,index($0,"=")+1)}' "$_meta" 2>/dev/null)
            _occupant="${_occ_alias:-$(basename "${_occ_dir:-unknown}")} (${_meta_backend:-unknown} server)"
        fi
        echo "ℹ️ Port $port busy serving '${_occupant:-<unidentifiable>}'. Skipping..."
    else TARGET_PORT=$port; break; fi
done
[ -z "$TARGET_PORT" ] && { echo "❌ All ports $LA_PORT_START-$LA_PORT_MAX saturated."; exit 1; }
LOG_FILE="${LOG_FILE_BASE}_${TARGET_PORT}.log"

# --- reclaim before loading: servers whose every holder is gone stop first (R3, fail-open) ----
python3 "$HOTSWAP_DIR/server_holders.py" reclaim 2>/dev/null || true

# --- RAM PREFLIGHT: only reached when a NEW server is about to load weights --------------------
if [ -x "$HOTSWAP_DIR/la-ram-preflight.sh" ]; then
    if ! "$HOTSWAP_DIR/la-ram-preflight.sh" "$MODEL_NAME"; then
        echo
        echo "🛑 Not launching $MODEL_NAME on port $TARGET_PORT — see the RAM preflight above."
        echo "   Nothing was killed. Free memory yourself, or retry once a server exits."
        echo "   Override with LA_SKIP_RAM_PREFLIGHT=1 if you are certain the numbers are wrong."
        [ "${LA_SKIP_RAM_PREFLIGHT:-0}" = "1" ] || exit 1
        echo "   LA_SKIP_RAM_PREFLIGHT=1 set — continuing at your own risk."
    fi
fi

# --- Memory guard: per-model KV cache precision (Phase 4 plumbing) ------------------------------
# The menu store is the one source (session_menu_state.py kv-get); a read failure fails open to
# `auto`, which adds no flag, so a launch behaves exactly as it did before the memory guard.
MG_KV="$(python3 "$HOTSWAP_DIR/session_menu_state.py" kv-get "$MODEL_NAME" 2>/dev/null || echo auto)"

# --- Rapid-MLX branch ---------------------------------------------------------
if [ "$SERVE" = "rapid" ]; then
    # Memory guard: refuse BEFORE anything else when the saved KV precision is invalid for this
    # architecture (rapid-mlx rejects explicit int8/int4 for sliding-window and MLA models, so a
    # server started with it would die at startup anyway).
    if ! MG_KV_FLAGS="$(python3 "$HOTSWAP_DIR/la-memguard-window.py" kv-flags --backend rapid --model-id "${LA_REPO[$MODEL_NAME]:-$MODEL_DIR}" --kv "$MG_KV")"; then
        echo "🛑 Not launching $MODEL_NAME — the RAM usage out-of-memory protection refused its saved KV precision." >&2
        echo "   Back to the backend default with:  session_menu_state.py kv-set $MODEL_NAME auto" >&2
        exit 1
    fi
    if [ ! -x "$LA_RAPID_BIN" ]; then
        echo "❌ Rapid-MLX executable not found or not executable: ${LA_RAPID_BIN:-<none discovered>}" >&2
        echo "   Rapid is the DEFAULT backend, so this stops every generic registration. Fix by either:" >&2
        echo "     brew install rapid-mlx                    (maintained install, discovered automatically)" >&2
        echo "     LA_RAPID_BIN=<path> in config.local.sh     (pin an exact version, e.g. an isolated venv)" >&2
        echo "   Or set LA_DEFAULT_MLX_BACKEND=vllm in config.local.sh to fall back to the legacy lane." >&2
        exit 1
    fi
    _require_backend_bin "Rapid-MLX ($LA_RAPID_BIN)" "$LA_RAPID_BIN"

    RAPID_META="$CONFIG_DIR/server_${TARGET_PORT}.meta"
    RAPID_META_TMP="${RAPID_META}.tmp.$$"

    # Override Rapid config from profile if available
    if [ "$USE_PROFILE" = "true" ] && [ -n "$RES_PROFILE" ]; then
        # Read resource profile for Rapid config
        RES_JSON=$(python3 "$HOTSWAP_DIR/la-model-profile.py" resolve "$RES_PROFILE" --json 2>/dev/null || echo '{}')
        CACHE_MB=$(printf '%s' "$RES_JSON" | python3 -c 'import sys,json; print(json.load(sys.stdin).get("cache_memory_mb", ""))')
        HYBRID=$(printf '%s' "$RES_JSON" | python3 -c 'import sys,json; print(json.load(sys.stdin).get("hybrid_cache_entries", ""))')
        PIN_SYS=$(printf '%s' "$RES_JSON" | python3 -c 'import sys,json; print(json.load(sys.stdin).get("pin_system_prompt", ""))')
        RELOCATE=$(printf '%s' "$RES_JSON" | python3 -c 'import sys,json; print(json.load(sys.stdin).get("relocate_mid_system", ""))')
        PFLASH=$(printf '%s' "$RES_JSON" | python3 -c 'import sys,json; print(json.load(sys.stdin).get("pflash", ""))')
        MAX_SEQS=$(printf '%s' "$RES_JSON" | python3 -c 'import sys,json; print(json.load(sys.stdin).get("max_num_seqs", ""))')
        [ -n "$CACHE_MB" ] && LA_RAPID_CACHE_MEMORY_MB="$CACHE_MB"
        [ -n "$HYBRID" ] && LA_RAPID_HYBRID_CACHE_ENTRIES="$HYBRID"
        [ -n "$PIN_SYS" ] && LA_RAPID_PIN_SYSTEM_PROMPT="$PIN_SYS"
        [ -n "$RELOCATE" ] && LA_RAPID_RELOCATE_MID_SYSTEM="$RELOCATE"
        [ -n "$PFLASH" ] && LA_RAPID_PFLASH="$PFLASH"
        [ -n "$MAX_SEQS" ] && LA_RAPID_MAX_NUM_SEQS="$MAX_SEQS"
    fi

    # ⚠ Rapid takes ONE --served-model-name, so ONLY THE FIRST id of the spoof list is
    # actually served here — unlike the vllm branch, which serves every id. Do not add a
    # second id expecting a fallback: it will 404. Any consumer that needs to know which id
    # this port answers to must read /v1/models or the served_id line in the meta file, never
    # the configured list. The ids themselves come from LA_SPOOF_CURRENT in config-lib.sh.
    RAPID_CMD=(
        "$LA_RAPID_BIN" --no-telemetry
        serve "$MODEL_DIR"
        --served-model-name "$SPOOF_PRIMARY"
        --host 127.0.0.1
        --port "$TARGET_PORT"
        --max-num-seqs "$LA_RAPID_MAX_NUM_SEQS"
        --max-concurrent-requests "$LA_RAPID_MAX_CONCURRENT_REQUESTS"
        --cache-memory-mb "$LA_RAPID_CACHE_MEMORY_MB"
        --hybrid-cache-entries "$LA_RAPID_HYBRID_CACHE_ENTRIES"
        --timeout "$LA_SERVER_TIMEOUT_S"
        --no-mllm
        --pflash "$LA_RAPID_PFLASH"
    )
    # shellcheck disable=SC2206  # our module's fixed flag spellings; no spaces inside a value
    [ -n "$MG_KV_FLAGS" ] && RAPID_CMD+=($MG_KV_FLAGS)

    if [ -n "$RAPID_SPEC_CONFIG" ]; then
        RAPID_CMD+=(--speculative-config "$RAPID_SPEC_CONFIG")
    else
        RAPID_CMD+=(--no-spec-decode)
    fi

    case "$LA_RAPID_PIN_SYSTEM_PROMPT" in
        true|1|yes) RAPID_CMD+=(--pin-system-prompt) ;;
    esac
    case "$LA_RAPID_RELOCATE_MID_SYSTEM" in
        true|1|yes) RAPID_CMD+=(--relocate-mid-conversation-system) ;;
    esac

    RAPID_TOOLP="$TOOLP"
    case "$RAPID_TOOLP" in
        qwen|qwen3_coder) RAPID_TOOLP="qwen3_coder_xml" ;;
    esac
    if [ -n "$RAPID_TOOLP" ]; then
        RAPID_CMD+=(--enable-auto-tool-choice --tool-call-parser "$RAPID_TOOLP")
    fi

    if [ "$THINK" = "true" ]; then
        RAPID_CMD+=(--reasoning-parser "${REASONP:-qwen3}")
        # Use LA_TEMPERATURE if set, otherwise default to 0.6 for thinking models
        if [ -n "${LA_TEMPERATURE:-}" ]; then
            RAPID_CMD+=(--default-temperature "$LA_TEMPERATURE")
        else
            RAPID_CMD+=(--default-temperature 0.6)
        fi
        RAPID_CMD+=(--default-top-p 0.95)
    else
        RAPID_CMD+=(--no-thinking --no-reasoning-parser)
        # For non-thinking models, still apply temperature if explicitly set
        if [ -n "${LA_TEMPERATURE:-}" ]; then
            RAPID_CMD+=(--default-temperature "$LA_TEMPERATURE")
        fi
    fi

    echo "🚀 Launching $MODEL_NAME via Rapid-MLX on free port $TARGET_PORT  (🧠 thinking: $THINK)..."
    RAPID_MLX_TELEMETRY=0 nohup "${RAPID_CMD[@]}" > "$LOG_FILE" 2>&1 &
    RAPID_PID=$!

    {
        echo "backend=rapid"
        echo "alias=$MODEL_NAME"
        echo "model_dir=$MODEL_DIR"
        echo "served_id=$SPOOF_PRIMARY"
        echo "kv_dtype=$MG_KV"
        echo "spec_config_sha256=$RAPID_SPEC_CONFIG_SHA256"
        [ -n "${LA_TEMPERATURE:-}" ] && echo "temperature=$LA_TEMPERATURE"
        echo "pid=$RAPID_PID"
        [ "$USE_PROFILE" = "true" ] && echo "profile_id=$PROFILE_ID"
    } > "$RAPID_META_TMP"
    mv -f "$RAPID_META_TMP" "$RAPID_META"

    wait_ready "$TARGET_PORT" "$LOG_FILE" "$MODEL_NAME" "$RAPID_PID" "$SPOOF_PRIMARY"
    tail -n 12 "$LOG_FILE"
    _preflight_warmup "$TARGET_PORT" "$SPOOF_PRIMARY" "$MODEL_NAME" || exit 1
    echo "DISPATCH_MODEL=$SPOOF_PRIMARY"
    _succeed "$TARGET_PORT" 1
    [ "$USE_PROFILE" = "true" ] && echo "PROFILE_ID=$PROFILE_ID"
    exit 0
fi

# --- oMLX branch (serve=omlx): architectures only oMLX's bundled mlx_lm/mlx_vlm can build -----
# oMLX serves every SUBFOLDER of --model-dir under that folder's name, taken AFTER resolving
# symlinks (measured 0.7.0, 2026-10-15). So the spoof id needs a REAL folder named after it that
# holds per-file links to the weights; linking the whole model dir would serve the weights' own
# folder name and Claude Code's request for the spoof id would 404. Same layout as the Auto Mode
# launcher's link_model_contents (bin/launch-claude-agent-omlx.sh).
if [ "$SERVE" = "omlx" ]; then
    if [ -z "${LA_OMLX_BIN:-}" ] || [ ! -x "$LA_OMLX_BIN" ]; then
        echo "❌ oMLX executable not found: ${LA_OMLX_BIN:-<none discovered>}" >&2
        echo "   $MODEL_NAME is pinned to serve=omlx because rapid-mlx cannot build its architecture." >&2
        echo "   Install it:  brew install jundot/omlx/omlx   (or set LA_OMLX_BIN in config.local.sh)" >&2
        exit 1
    fi
    _require_backend_bin "oMLX ($LA_OMLX_BIN)" "$LA_OMLX_BIN"
    OMLX_ROOT="$HOME/.cache/local-agents/omlx-session/port-$TARGET_PORT"
    OMLX_VIEW="$OMLX_ROOT/models"
    OMLX_CACHE="$HOME/.cache/local-agents/omlx-session/cache/$MODEL_NAME"
    rm -rf "$OMLX_VIEW"
    mkdir -p "$OMLX_VIEW/$SPOOF_PRIMARY" "$OMLX_ROOT/base" "$OMLX_CACHE"
    for _item in "$MODEL_DIR"/* "$MODEL_DIR"/.[!.]*; do
        [ -e "$_item" ] || continue
        ln -s "$_item" "$OMLX_VIEW/$SPOOF_PRIMARY/$(basename "$_item")"
    done
    [ -f "$OMLX_VIEW/$SPOOF_PRIMARY/config.json" ] || {
        echo "❌ oMLX model view is incomplete (no config.json linked from $MODEL_DIR)" >&2; exit 1; }

    OMLX_CMD=(
        "$LA_OMLX_BIN" serve
        --model-dir "$OMLX_VIEW"
        --base-path "$OMLX_ROOT/base"
        --no-hf-cache
        --headless
        --host 127.0.0.1
        --port "$TARGET_PORT"
        --log-level info
        --sse-keepalive-mode chunk
        --max-concurrent-requests "$LA_OMLX_SESSION_MAX_CONCURRENT_REQUESTS"
        --memory-guard "$LA_OMLX_SESSION_MEMORY_GUARD"
        --paged-ssd-cache-dir "$OMLX_CACHE"
        --paged-ssd-cache-max-size "$LA_OMLX_SESSION_CACHE_MAX_SIZE"
        --hot-cache-max-size "${LA_OMLX_SESSION_HOT_CACHE_GB}GB"
    )
    [ "$MG_KV" != "auto" ] && echo "⚠️  KV precision $MG_KV is saved for $MODEL_NAME, but oMLX's turboquant lives in the live ~/.omlx/settings.json (user-gated) — not applied by this launch." >&2
    OMLX_META="$CONFIG_DIR/server_${TARGET_PORT}.meta"
    echo "🚀 Launching $MODEL_NAME via oMLX on free port $TARGET_PORT  (served as $SPOOF_PRIMARY)..."
    nohup "${OMLX_CMD[@]}" > "$LOG_FILE" 2>&1 &
    OMLX_PID=$!
    {
        echo "backend=omlx"
        echo "alias=$MODEL_NAME"
        echo "model_dir=$MODEL_DIR"
        echo "served_id=$SPOOF_PRIMARY"
        echo "kv_dtype=$MG_KV"
        echo "kv_dtype_saved=$MG_KV"
        echo "spec_config_sha256=$RAPID_SPEC_CONFIG_SHA256"
        [ -n "${LA_TEMPERATURE:-}" ] && echo "temperature=$LA_TEMPERATURE"
        echo "pid=$OMLX_PID"
    } > "$OMLX_META.tmp.$$"
    mv -f "$OMLX_META.tmp.$$" "$OMLX_META"

    wait_ready "$TARGET_PORT" "$LOG_FILE" "$MODEL_NAME" "$OMLX_PID" "$SPOOF_PRIMARY"
    _preflight_warmup "$TARGET_PORT" "$SPOOF_PRIMARY" "$MODEL_NAME" || exit 1
    tail -n 12 "$LOG_FILE"
    echo "DISPATCH_MODEL=$SPOOF_PRIMARY"
    _succeed "$TARGET_PORT" 1
    exit 0
fi

# --- MoEspresso branch (serve=moespresso): an artifact only this runtime can read -------------
# Measured 2026-10-25 against moespresso@3 3.0.0 serving the real deepseek-v4-flash-0731-coder:
#   * The spoof id is IRRELEVANT — /v1/chat/completions accepts and echoes ANY model name, so
#     unlike oMLX there is no per-port symlink farm to build; the package dir is served directly.
#   * GET /v1/models does not exist ({"error": {"message": "not found"}}), so wait_ready is called
#     with an EMPTY expected_id (it already passes on any HTTP response) and the reuse block above
#     keys on the meta file for this backend.
#   * `serve PACKAGE [--host --port --thinking ...]`; there is no served-model-name flag to give.
if [ "$SERVE" = "moespresso" ]; then
    if [ -z "${LA_MOESPRESSO_BIN:-}" ] || [ ! -x "$LA_MOESPRESSO_BIN" ]; then
        echo "❌ MoEspresso executable not found: ${LA_MOESPRESSO_BIN:-<none discovered>}" >&2
        echo "   $MODEL_NAME is a MoEspresso package — no MLX backend can read its weights." >&2
        echo "   Install the 3.x line:  brew install steadfastgaze/tap/moespresso@3" >&2
        echo "   (4.x cannot load it: 'Error: unsupported required package feature')" >&2
        exit 1
    fi
    _require_backend_bin "MoEspresso ($LA_MOESPRESSO_BIN)" "$LA_MOESPRESSO_BIN"
    # thinking: the registry's boolean/free value → oMLX's own vocabulary (on|off|high|max).
    case "${THINK:-false}" in
        true|1|on|high|max) MOE_THINKING="${THINK}" ;;
        *) MOE_THINKING="off" ;;
    esac
    MOE_META="$CONFIG_DIR/server_${TARGET_PORT}.meta"
    MOE_CMD=(
        "$LA_MOESPRESSO_BIN" serve "$MODEL_DIR"
        --host 127.0.0.1
        --port "$TARGET_PORT"
        --thinking "$MOE_THINKING"
    )
    echo "🚀 Launching $MODEL_NAME via MoEspresso on free port $TARGET_PORT (served as $SPOOF_PRIMARY)..."
    nohup "${MOE_CMD[@]}" > "$LOG_FILE" 2>&1 &
    MOE_PID=$!
    {
        echo "backend=moespresso"
        echo "alias=$MODEL_NAME"
        echo "model_dir=$MODEL_DIR"
        echo "served_id=$SPOOF_PRIMARY"
        # Written unconditionally, like the oMLX branch: with no spec config this is the sha256 of
        # the EMPTY string (e3b0c442…), not an empty field — and the reuse chain compares them
        # literally. Omitting it here made a healthy MoEspresso server unreusable.
        echo "spec_config_sha256=$RAPID_SPEC_CONFIG_SHA256"
        echo "pid=$MOE_PID"
        echo "kv_dtype=$MG_KV"
        echo "kv_dtype_saved=$MG_KV"
        [ -n "${LA_TEMPERATURE:-}" ] && echo "temperature=$LA_TEMPERATURE"
    } > "$MOE_META.tmp.$$"
    mv -f "$MOE_META.tmp.$$" "$MOE_META"

    # ★ Readiness is "can it generate", not "does the model list answer". Measured: MoEspresso's
    # GET /v1/models returns a 404 body that curl cannot treat as success, so the shared
    # wait_ready (which polls /v1/models) never returns for this backend; and its port binds only
    # after the weights are resident ("loaded (1328 tensors); serving on ..."), so a completion is
    # exactly the signal that the model is there. 127.0.0.1, not localhost: it binds one address.
    _wait_ready_generate() {
        local port="$1" logf="$2" label="${3:-server}" pid="${4:-}"
        local timeout="${HOTSWAP_READY_TIMEOUT:-480}"
        local deadline=$(( SECONDS + timeout )) resp remaining=$timeout
        until resp=$(curl -s --max-time "$remaining" -X POST "http://127.0.0.1:$port/v1/chat/completions" \
                     -H "Content-Type: application/json" \
                     -d '{"model":"__readiness__","messages":[{"role":"user","content":"hi"}],"max_tokens":1}') \
              && grep -q '"choices"' <<<"$resp"; do
            remaining=$(( deadline - SECONDS ))
            [ "$remaining" -lt 5 ] && remaining=5   # T5-4: never a fixed 5 s cap on a slow first generation
            if (( SECONDS >= deadline )); then
                { echo "❌ $label startup FAILED — no completion from port $port after ${timeout}s (log $logf)"
                  if [ -n "$pid" ]; then kill -0 "$pid" 2>/dev/null \
                      && echo "   pid $pid ALIVE (loading/wedged)" || echo "   pid $pid DEAD (crashed — see log)"; fi
                  echo "   --- last 40 log lines ---"; tail -n 40 "$logf" 2>/dev/null; } >&2
                exit 1
            fi
            sleep 2
        done
    }
    _wait_ready_generate "$TARGET_PORT" "$LOG_FILE" "$MODEL_NAME" "$MOE_PID"
    tail -n 12 "$LOG_FILE"
    _preflight_warmup "$TARGET_PORT" "$SPOOF_PRIMARY" "$MODEL_NAME" || exit 1
    echo "DISPATCH_MODEL=$SPOOF_PRIMARY"
    _succeed "$TARGET_PORT" 1
    exit 0
fi

# --- mlx_lm.server branch (dispatch-only tiers, e.g. Llama-4 which vllm-mlx misroutes) --------
if [ "$SERVE" = "mlx_lm" ]; then
    [ "$MG_KV" != "auto" ] && echo "⚠️  KV precision $MG_KV is saved for $MODEL_NAME, but the mlx_lm.server lane has no KV flag — not applied." >&2
    _require_backend_bin "mlx_lm ($LA_VENV/python)" "$LA_VENV/python"
    echo "🚀 Launching $MODEL_NAME via mlx_lm.server on free port $TARGET_PORT..."
    nohup "$LA_VENV/python" -m mlx_lm server --model "$MODEL_DIR" --host 127.0.0.1 --port "$TARGET_PORT" \
        --max-tokens 4096 > "$LOG_FILE" 2>&1 &
    wait_ready "$TARGET_PORT" "$LOG_FILE" "$MODEL_NAME" "$!" "$MODEL_DIR"
    echo "ℹ️  $MODEL_NAME model id = $MODEL_DIR  (use as the 'model' field when dispatching)"
    _preflight_warmup "$TARGET_PORT" "$MODEL_DIR" "$MODEL_NAME" || exit 1
    echo "DISPATCH_MODEL=$MODEL_DIR"
    _succeed "$TARGET_PORT" 1; exit 0
fi

# --- mlx-vlm branch (serve=mlx_vlm, 0.87.3): the M1-alt manager's LANE venv -----------------
# Upstream mlx-vlm's own server (MIT; Atomic's PyInstaller bundle was rejected by the M1 license
# gate). The engine is MLX-NATIVE — its CLI is --model-dir/--host/--port (server/cli.py, 0.8.x),
# so NEITHER the Atomic llama-server serving profile NOR memguard's llama kv-flags apply here.
# The lane resolves its venv from the promoted LA_MLX_VLM_VENV pin; an unpromoted machine refuses
# naming the remedy, never a silent substitution to another backend (that is what a pin means).
if [ "$SERVE" = "mlx_vlm" ]; then
    # LA_MLX_VLM_VENV is the promoted venv's ROOT (promote's pin); the console script under bin/.
    if [ -z "${LA_MLX_VLM_VENV:-}" ]; then
        echo "❌ $MODEL_NAME is pinned to serve=mlx_vlm, but no lane venv is promoted on this machine." >&2
        echo "   Install + promote:  manage-backend.py --backend mlx-vlm install <version>" >&2
        echo "                      manage-backend.py --backend mlx-vlm promote <version>" >&2
        exit 1
    fi
    MLX_VLM_SERVER="$LA_MLX_VLM_VENV/bin/mlx_vlm.server"
    _require_backend_bin "mlx-vlm ($MLX_VLM_SERVER)" "$MLX_VLM_SERVER"
    # memguard's llama KV-precision flags do NOT apply (MLX-native engine) — said, never silent.
    [ "$MG_KV" != "auto" ] && echo "⚠️  KV precision $MG_KV is saved for $MODEL_NAME, but mlx-vlm's server has no llama KV-precision flags (MLX-native) — the engine serves its own default." >&2
    MLX_VLM_CMD=(
        "$MLX_VLM_SERVER"
        --model-dir "$MODEL_DIR"
        --host 127.0.0.1
        --port "$TARGET_PORT"
    )
    # the reuse/holder machinery needs the meta the other branches write
    MLX_VLM_META="$CONFIG_DIR/server_${TARGET_PORT}.meta"
    MLX_VLM_META_TMP="${MLX_VLM_META}.tmp.$$"

    echo "🚀 Launching $MODEL_NAME via mlx-vlm (lane venv $LA_MLX_VLM_VENV) on port $TARGET_PORT..."
    nohup "${MLX_VLM_CMD[@]}" > "$LOG_FILE" 2>&1 &
    MLX_VLM_PID=$!

    {
        echo "backend=mlx_vlm"
        echo "alias=$MODEL_NAME"
        echo "model_dir=$MODEL_DIR"
        echo "served_id=$MODEL_DIR"
        echo "kv_dtype=auto"
        echo "pid=$MLX_VLM_PID"
        [ "$USE_PROFILE" = "true" ] && echo "profile_id=$PROFILE_ID"
    } > "$MLX_VLM_META_TMP"
    mv -f "$MLX_VLM_META_TMP" "$MLX_VLM_META"

    # upstream serves a custom model dir under its RESOLVED PATH as the model id (verified:
    # mlx_vlm/server/model_discovery.py -- "id": str(path)) — the llama Tier C convention.
    wait_ready "$TARGET_PORT" "$LOG_FILE" "$MODEL_NAME" "$MLX_VLM_PID" "$MODEL_DIR"
    tail -n 8 "$LOG_FILE"
    _preflight_warmup "$TARGET_PORT" "$MODEL_DIR" "$MODEL_NAME" || exit 1
    echo "DISPATCH_MODEL=$MODEL_DIR"
    _succeed "$TARGET_PORT" 1
    [ "$USE_PROFILE" = "true" ] && echo "PROFILE_ID=$PROFILE_ID"
    exit 0
fi

# --- prism branch (serve=prism, M3): the PrismML llama.cpp fork serving ternary GGUFs -------
# The engine installs from the Atomic registry (the prism manager's lane): the binary comes
# from LA_PRISM_SERVER, else the newest ~/.local/prism-*/bin. The model is a GGUF, so the
# Atomic serving profile (T5) and memguard's llama KV-precision flags apply unchanged — the
# fork reads the same engine flags. An unpromoted machine refuses naming the remedy, never a
# silent substitution to another backend (that is what a pin means).
if [ "$SERVE" = "prism" ]; then
    PRISM_ROOT="${LA_PRISM_SERVER:-}"
    if [ -z "$PRISM_ROOT" ]; then
        PRISM_ROOT="$(ls -d "$HOME"/.local/prism/*/bin 2>/dev/null | tail -n 1)"
    fi
    PRISM_SERVER="${PRISM_ROOT%/bin}/bin/llama-server"
    if [ -z "$PRISM_ROOT" ] || [ ! -x "$PRISM_SERVER" ]; then
        echo "❌ PrismML (llama-server) not found or not runnable: ${PRISM_SERVER:-<none installed>}" >&2
        echo "   Install + approve with:  manage-backend.py --backend prism install <version>" >&2
        echo "   (LA_PRISM_SERVER overrides the resolved binary)" >&2
        exit 1
    fi
    if ! MG_KV_FLAGS="$(python3 "$HOTSWAP_DIR/la-memguard-window.py" kv-flags --backend llama --model-id "${LA_REPO[$MODEL_NAME]:-$MODEL_DIR}" --kv "$MG_KV")"; then
        echo "🛑 Not launching $MODEL_NAME — the RAM usage out-of-memory protection refused its saved KV precision ($MG_KV)." >&2
        echo "   Back to the backend default with:  session_menu_state.py kv-set $MODEL_NAME auto" >&2
        exit 1
    fi
    PRISM_CMD=(
        "$PRISM_SERVER"
        -m "$MODEL_DIR"
        --host 127.0.0.1
        --port "$TARGET_PORT"
        -c 32768
        -ngl -1
        --flash-attn auto
        --cont-batching
        --parallel 2
        -kvu
        --alias "$SPOOF_PRIMARY"
    )
    # shellcheck disable=SC2206  # our module's fixed flag spellings; no spaces inside a value
    [ -n "$MG_KV_FLAGS" ] && PRISM_CMD+=($MG_KV_FLAGS)
    PRISM_META="$CONFIG_DIR/server_${TARGET_PORT}.meta"
    PRISM_META_TMP="${PRISM_META}.tmp.$$"

    echo "🚀 Launching $MODEL_NAME via PrismML ($PRISM_SERVER) on port $TARGET_PORT  (served as $SPOOF_PRIMARY)..."
    nohup "${PRISM_CMD[@]}" > "$LOG_FILE" 2>&1 &
    PRISM_PID=$!

    {
        echo "backend=prism"
        echo "alias=$MODEL_NAME"
        echo "model_dir=$MODEL_DIR"
        echo "served_id=$SPOOF_PRIMARY"
        echo "kv_dtype=$MG_KV"
        echo "pid=$PRISM_PID"
        [ "$USE_PROFILE" = "true" ] && echo "profile_id=$PROFILE_ID"
    } > "$PRISM_META_TMP"
    mv -f "$PRISM_META_TMP" "$PRISM_META"

    wait_ready "$TARGET_PORT" "$LOG_FILE" "$MODEL_NAME" "$PRISM_PID" "$SPOOF_PRIMARY"
    tail -n 8 "$LOG_FILE"
    _preflight_warmup "$TARGET_PORT" "$SPOOF_PRIMARY" "$MODEL_NAME" || exit 1
    echo "DISPATCH_MODEL=$SPOOF_PRIMARY"
    _succeed "$TARGET_PORT" 1
    [ "$USE_PROFILE" = "true" ] && echo "PROFILE_ID=$PROFILE_ID"
    exit 0
fi

# --- llama.cpp / GGUF: recognised vocabulary, deliberately NOT launched from here -------------
if [ "$SERVE" = "llama_cpp" ]; then
    echo "❌ $MODEL_NAME is registered serve=llama_cpp (GGUF). This script launches MLX backends only."
    echo "   Start it with llama-server yourself, e.g.:"
    echo "     llama-server -m $MODEL_DIR/<model>.gguf --port 8080 -c 32768"
    echo "   llama.cpp remains the backend for GGUF artifacts; rapid/vllm are for MLX artifacts."
    echo "   Or let local-llm-hotswap.sh launch it: it applies the Atomic serving profile"
    echo "   (--flash-attn auto --cont-batching --parallel 2 -kvu + the build's mlock form);"
    echo "   LA_LLAMA_PRESET_FLAGS replaces those flags wholesale."
    exit 3
fi

# --- Atomic Chat's proven llama-server serving profile (plan 2026-12-14 T5) ------------------
# The profile is what Atomic serves (registry evidence); --kvu/--reasoning-budget/--fitt/
# --reasoning-preserve were flag-diff-verified upstream on 2026-12-14 (--flash-attn/
# --cont-batching/--parallel are long-standing llama.cpp flags, outside that diff; the full
# line is smoke-proven on brew 1.2.0 build 13368). -ngl stays with each tier's own logic
# (Tier B computes it dynamically; Atomic's fixed -1 OOMs the <=8GB tier). memguard's KV flags
# append AFTER the preset so machine RAM protection wins any conflict. --reasoning-budget and
# --n-predict are deliberately NOT defaulted: the evidence proves --reasoning-budget's PRESENCE,
# not its per-template value semantics, and n_predict's default (-1 = until the context is full)
# already tracks -c — pinning a literal would silently cap completions if a tier raises -c.
# Both are opt-in via LA_LLAMA_PRESET_FLAGS, which replaces the default wholesale.
ATOMIC_LLAMA_PRESET_DEFAULT=(--flash-attn auto --cont-batching --parallel 2 -kvu)

la_llama_serve_flags() {
    # $1 = the llama-server binary; $2.. = the preset flags (known value-flags carry their value).
    # Emits ONE space-separated line: the flags this binary's own --help advertises, plus the
    # mlock pair this build supports (llama.cpp >= 1.2.x consolidated --mlock into --load-mode
    # mlock and brew 13368 REJECTS bare --mlock at arg parse; the managed b-build lane predates
    # that). A build advertising neither launches WITHOUT memory locking — warned, never silent.
    # Buffered grep (SC2337: grep -q in a pipe races under pipefail). --flash-attn/--parallel
    # are the value-flags of our preset; any other flag is probed as a boolean.
    local bin="$1"; shift
    local help_out="" out="" f
    help_out="$("$bin" --help 2>&1 || true)"
    while [ $# -gt 0 ]; do
        f="$1"
        if [ "$f" = "--flash-attn" ] || [ "$f" = "--parallel" ]; then
            if grep -q -- "$f" <<< "$help_out"; then
                out="$out $f $2"
            else
                echo "⚠️  $bin does not advertise $f — serving without '$f $2'" >&2
            fi
            shift 2
        else
            if grep -q -- "$f" <<< "$help_out"; then
                out="$out $f"
            else
                echo "⚠️  $bin does not advertise $f — serving without it" >&2
            fi
            shift
        fi
    done
    if grep -q -- '--load-mode' <<< "$help_out" && grep -q 'mlock' <<< "$help_out"; then
        out="$out --load-mode mlock"
    elif grep -q -- '--mlock' <<< "$help_out"; then
        out="$out --mlock"
    else
        echo "⚠️  $bin advertises neither --load-mode mlock nor --mlock — launching WITHOUT memory locking" >&2
    fi
    printf '%s\n' "${out# }"
}

# --- CUDA Tier A (VRAM >= 16GB): vLLM fully resident --------------------------------------
if [ "$CUDA_TIER" = "A" ]; then
    echo "🎮 CUDA Tier A detected (VRAM >= 16GB) — launching vLLM fully VRAM-resident."

    # Check for vLLM binary (could be in manage-cuda-backend venv)
    VLLM_BIN="${LA_CUDA_BIN:-$(command -v vllm 2>/dev/null || echo "")}"
    if [ -z "$VLLM_BIN" ] || [ ! -x "$VLLM_BIN" ]; then
        echo "❌ vLLM not found. Install with: manage-cuda-backend.py install vllm" >&2
        exit 1
    fi
    _require_backend_bin "vLLM ($VLLM_BIN)" "$VLLM_BIN"

    # Build vLLM command for Tier A (full VRAM)
    [ "$MG_KV" != "auto" ] && echo "⚠️  KV precision $MG_KV is saved for $MODEL_NAME, but the CUDA vLLM lane is not plumbed — not applied." >&2
    VLLM_CMD=(
        "$VLLM_BIN" serve "$MODEL_DIR"
        --host 127.0.0.1
        --port "$TARGET_PORT"
        --served-model-name "$SPOOF_PRIMARY"
        --max-model-len "$LA_MAX_MODEL_LEN"
        --max-num-seqs "$LA_VLLM_MAX_NUM_SEQS"
        --max-concurrent-requests "$LA_VLLM_MAX_CONCURRENT_REQUESTS"
        --gpu-memory-utilization 0.9
        --timeout "$LA_SERVER_TIMEOUT_S"
    )

    # Tool calling
    if [ -n "$TOOLP" ]; then
        VLLM_CMD+=(--enable-auto-tool-choice --tool-call-parser "$TOOLP")
    fi

    # Reasoning
    if [ "$THINK" = "true" ]; then
        VLLM_CMD+=(--reasoning-parser "${REASONP:-qwen3}" --default-temperature 0.6 --default-top-p 0.95)
    fi

    echo "🚀 Launching $MODEL_NAME via CUDA vLLM (Tier A) on port $TARGET_PORT..."
    nohup "${VLLM_CMD[@]}" > "$LOG_FILE" 2>&1 &
    VLLM_PID=$!

    wait_ready "$TARGET_PORT" "$LOG_FILE" "$MODEL_NAME" "$VLLM_PID" "$SPOOF_PRIMARY"
    tail -n 8 "$LOG_FILE"
    _preflight_warmup "$TARGET_PORT" "$SPOOF_PRIMARY" "$MODEL_NAME" || exit 1
    echo "DISPATCH_MODEL=$SPOOF_PRIMARY"
    _succeed "$TARGET_PORT" 1
    [ "$USE_PROFILE" = "true" ] && echo "PROFILE_ID=$PROFILE_ID"
    exit 0
fi

# --- CUDA Tier B (VRAM <= 8GB): vLLM with UVM offload or llama-server --------------------
if [ "$CUDA_TIER" = "B" ]; then
    echo "🎮 CUDA Tier B detected (VRAM <= 8GB) — using offload strategy."

    # Check model type from subdir/runtime
    if [[ "$MODEL_DIR" == *"exl2"* ]] || [[ "$MODEL_DIR" == *"EXL2"* ]]; then
        # EXL2 → TabbyAPI (cuda-exllamav2), NOT vLLM — vLLM cannot load exl2 (docs/CUDA.md);
        # the old routing sent it to vLLM and failed at load. Flags verified against
        # tabbyAPI's common/args.py (generated from config fields: --model_dir/--host/--port).
        EXL2_BIN="${LA_EXL2_BIN:-$(la_discover_cuda_bin cuda-exllamav2 python)}"
        if [ -z "$EXL2_BIN" ] || ! la_backend_bin_health "$EXL2_BIN" 2>/dev/null; then
            echo "❌ TabbyAPI (cuda-exllamav2) not found or not runnable. Install with:" >&2
            echo "   manage-backend.py --backend cuda-exllamav2 install <version>" >&2
            exit 1
        fi
        EXL2_DIR="$(cd "$(dirname "$EXL2_BIN")/.." && pwd)"
        echo "📦 EXL2 model detected — using TabbyAPI (cuda-exllamav2) on port $TARGET_PORT..."
        nohup "$EXL2_BIN" "$EXL2_DIR/main.py" --model_dir "$MODEL_DIR" --host 127.0.0.1 --port "$TARGET_PORT" > "$LOG_FILE" 2>&1 &
        EXL2_PID=$!
        wait_ready "$TARGET_PORT" "$LOG_FILE" "$MODEL_NAME" "$EXL2_PID" "$SPOOF_PRIMARY"
        tail -n 8 "$LOG_FILE"
        _preflight_warmup "$TARGET_PORT" "$SPOOF_PRIMARY" "$MODEL_NAME" || exit 1
        echo "DISPATCH_MODEL=$SPOOF_PRIMARY"
        _succeed "$TARGET_PORT" 1
        [ "$USE_PROFILE" = "true" ] && echo "PROFILE_ID=$PROFILE_ID"
        exit 0
    elif [[ "$MODEL_DIR" == *"awq"* ]] || [[ "$MODEL_DIR" == *"AWQ"* ]]; then
        # AWQ → vLLM with UVM/KV cache offload
        echo "📦 AWQ model detected — using vLLM with UVM/KV cache offload (--swap-space)."

        VLLM_BIN="${LA_CUDA_BIN:-$(la_discover_cuda_bin cuda-vllm vllm 2>/dev/null || command -v vllm 2>/dev/null || echo "")}"
        if [ -z "$VLLM_BIN" ] || ! la_backend_bin_health "$VLLM_BIN" 2>/dev/null; then
            echo "❌ vLLM (cuda-vllm) not found or not runnable. Install/repair with:" >&2
            echo "   manage-backend.py --backend cuda-vllm install <version>   (or: ... repair <version>)" >&2
            exit 1
        fi
        _require_backend_bin "vLLM ($VLLM_BIN)" "$VLLM_BIN"

        # Calculate swap space (GB): system RAM - VRAM - 10GB headroom, minimum 4GB
        if [ -n "${LA_VLLM_SWAP_SPACE:-}" ]; then
            SWAP_SPACE="$LA_VLLM_SWAP_SPACE"
        else
            # Get total system RAM in GB
            SYS_RAM_GB=$(free -g 2>/dev/null | awk '/Mem:/ {print $2}' || sysctl -n hw.memsize 2>/dev/null | awk '{print int($1/1024/1024/1024)}')
            if [ -n "$SYS_RAM_GB" ] && [ "$SYS_RAM_GB" -gt 0 ] && [ -n "$LA_VRAM_GB" ]; then
                SWAP_SPACE=$(( SYS_RAM_GB - LA_VRAM_GB - 10 ))
                [ "$SWAP_SPACE" -lt 4 ] && SWAP_SPACE=4
            else
                SWAP_SPACE=16  # fallback default
            fi
        fi

        [ "$MG_KV" != "auto" ] && echo "⚠️  KV precision $MG_KV is saved for $MODEL_NAME, but the CUDA vLLM lane is not plumbed — not applied." >&2
        VLLM_CMD=(
            "$VLLM_BIN" serve "$MODEL_DIR"
            --host 127.0.0.1
            --port "$TARGET_PORT"
            --served-model-name "$SPOOF_PRIMARY"
            --max-model-len "$LA_MAX_MODEL_LEN"
            --max-num-seqs "$LA_VLLM_MAX_NUM_SEQS"
            --max-concurrent-requests "$LA_VLLM_MAX_CONCURRENT_REQUESTS"
            --gpu-memory-utilization 0.85
            --swap-space "$SWAP_SPACE"
            --timeout "$LA_SERVER_TIMEOUT_S"
        )

        if [ -n "$TOOLP" ]; then
            VLLM_CMD+=(--enable-auto-tool-choice --tool-call-parser "$TOOLP")
        fi

        if [ "$THINK" = "true" ]; then
            VLLM_CMD+=(--reasoning-parser "${REASONP:-qwen3}" --default-temperature 0.6 --default-top-p 0.95)
        fi

        echo "🚀 Launching $MODEL_NAME via CUDA vLLM (Tier B, UVM offload) on port $TARGET_PORT..."
        nohup "${VLLM_CMD[@]}" > "$LOG_FILE" 2>&1 &
        VLLM_PID=$!

        wait_ready "$TARGET_PORT" "$LOG_FILE" "$MODEL_NAME" "$VLLM_PID" "$SPOOF_PRIMARY"
        tail -n 8 "$LOG_FILE"
        _preflight_warmup "$TARGET_PORT" "$SPOOF_PRIMARY" "$MODEL_NAME" || exit 1
        echo "DISPATCH_MODEL=$SPOOF_PRIMARY"
        _succeed "$TARGET_PORT" 1
        [ "$USE_PROFILE" = "true" ] && echo "PROFILE_ID=$PROFILE_ID"
        exit 0
    else
        # GGUF/other → llama-server with -ngl offload
        echo "📦 GGUF/other model detected — using llama-server with -ngl offload."

        LLAMA_SERVER="${LA_LLAMA_SERVER:-$(command -v llama-server 2>/dev/null || echo "")}"
        # 0.49.0: the gate RUNS the binary (a dead venv passes `[ -x ]` and then stalls the
        # readiness wait — the exact 0.16.1 failure shape). Refuse fast, naming the repair.
        if [ -z "$LLAMA_SERVER" ] || ! la_backend_bin_health "$LLAMA_SERVER" 2>/dev/null; then
            echo "❌ llama-server not found or not runnable (${LLAMA_SERVER:-unset}). Install/repair with:" >&2
            echo "   manage-backend.py --backend cuda-llama-cpp install <version>   (or: ... repair <version>)" >&2
            exit 1
        fi

        # Calculate -ngl (GPU layers): fill ~7.5GB VRAM dynamically
        # Heuristic: estimate layers from model size, then calculate layers fitting in ~7.5GB VRAM
        # Rough VRAM per layer: ~100MB for 7B, ~200MB for 13B, ~400MB for 30B+, ~800MB for 70B+
        # Target: use ~7.5GB VRAM for layers, leave ~0.5GB for KV cache
        if [[ -n "${LA_LLAMA_NGL:-}" ]]; then
            NGL="$LA_LLAMA_NGL"
        else
            # Estimate model size from directory name or config
            MODEL_SIZE_GB="${LA_SIZE[$MODEL_NAME]:-?}"
            if [[ "$MODEL_SIZE_GB" =~ ^[0-9]+(\.[0-9]+)?$ ]]; then
                SIZE_NUM=$(LC_ALL=C awk -v s="$MODEL_SIZE_GB" 'BEGIN{print s+0}')
                # VRAM per layer in GB: ~0.1 for 7B, ~0.2 for 13B, ~0.4 for 30B, ~0.8 for 70B
                VRAM_PER_LAYER=$(LC_ALL=C awk -v s="$SIZE_NUM" 'BEGIN{
                    if (s <= 8) print 0.1;
                    else if (s <= 15) print 0.2;
                    else if (s <= 35) print 0.4;
                    else print 0.8;
                }')
                # Target ~7.5GB for layers, leave 0.5GB for KV cache
                TARGET_VRAM=7.5
                NGL=$(LC_ALL=C awk -v v="$VRAM_PER_LAYER" -v t="$TARGET_VRAM" 'BEGIN{print int(t/v)}')
                # Clamp to reasonable range
                [ "$NGL" -lt 1 ] && NGL=1
                [ "$NGL" -gt 80 ] && NGL=80
            else
                # Fallback: conservative default
                NGL=20
            fi
        fi

        if ! MG_KV_FLAGS="$(python3 "$HOTSWAP_DIR/la-memguard-window.py" kv-flags --backend llama --model-id "${LA_REPO[$MODEL_NAME]:-$MODEL_DIR}" --kv "$MG_KV")"; then
            echo "🛑 Not launching $MODEL_NAME — the RAM usage out-of-memory protection refused its saved KV precision ($MG_KV)." >&2
            echo "   Back to the backend default with:  session_menu_state.py kv-set $MODEL_NAME auto" >&2
            exit 1
        fi
        # the serving flags: the preset filtered to THIS binary's own vocabulary, plus the mlock
        # pair it supports (Tier C gets the same filter; its pre-existing lighter binary gate is
        # a known asymmetry). An explicit LA_LLAMA_PRESET_FLAGS override passes through as-is —
        # it fails loudly at the binary's arg parse, naming the flag; never silently filtered.
        LLAMA_SERVE_FLAGS=()
        if [ -n "${LA_LLAMA_PRESET_FLAGS:-}" ]; then
            read -r -a LLAMA_SERVE_FLAGS <<< "$LA_LLAMA_PRESET_FLAGS" || LLAMA_SERVE_FLAGS=()
        else
            serve_line="$(la_llama_serve_flags "$LLAMA_SERVER" "${ATOMIC_LLAMA_PRESET_DEFAULT[@]}")"
            [ -n "$serve_line" ] && read -r -a LLAMA_SERVE_FLAGS <<< "$serve_line"
        fi
        LLAMA_CMD=(
            "$LLAMA_SERVER"
            -m "$MODEL_DIR"
            --host 127.0.0.1
            --port "$TARGET_PORT"
            -c 32768
            -ngl "$NGL"
            "${LLAMA_SERVE_FLAGS[@]+${LLAMA_SERVE_FLAGS[@]}}"   # bash 3.2 + set -u: empty-safe
        )
        # shellcheck disable=SC2206  # our module's fixed flag spellings; no spaces inside a value
        [ -n "$MG_KV_FLAGS" ] && LLAMA_CMD+=($MG_KV_FLAGS)

        echo "🚀 Launching $MODEL_NAME via llama-server (Tier B, -ngl $NGL) on port $TARGET_PORT..."
        nohup "${LLAMA_CMD[@]}" > "$LOG_FILE" 2>&1 &
        LLAMA_PID=$!

        wait_ready "$TARGET_PORT" "$LOG_FILE" "$MODEL_NAME" "$LLAMA_PID" "$SPOOF_PRIMARY"
        tail -n 8 "$LOG_FILE"
        _preflight_warmup "$TARGET_PORT" "$SPOOF_PRIMARY" "$MODEL_NAME" || exit 1
        echo "DISPATCH_MODEL=$SPOOF_PRIMARY"
        _succeed "$TARGET_PORT" 1
        [ "$USE_PROFILE" = "true" ] && echo "PROFILE_ID=$PROFILE_ID"
        exit 0
    fi
fi

# --- CUDA Tier C (CPU-only fallback) -------------------------------------------------------
if [ "$CUDA_TIER" = "C" ] || [ "$LA_HARDWARE" = "cpu-only" ]; then
    echo "💻 CUDA Tier C (CPU-only) — launching llama-server in CPU mode."

    LLAMA_SERVER="${LA_LLAMA_SERVER:-$(command -v llama-server 2>/dev/null || echo "")}"
    if [ -z "$LLAMA_SERVER" ] || [ ! -x "$LLAMA_SERVER" ]; then
        echo "❌ llama-server not found. Install with: brew install llama.cpp" >&2
        exit 1
    fi

    if ! MG_KV_FLAGS="$(python3 "$HOTSWAP_DIR/la-memguard-window.py" kv-flags --backend llama --model-id "${LA_REPO[$MODEL_NAME]:-$MODEL_DIR}" --kv "$MG_KV")"; then
        echo "🛑 Not launching $MODEL_NAME — the RAM usage out-of-memory protection refused its saved KV precision ($MG_KV)." >&2
        echo "   Back to the backend default with:  session_menu_state.py kv-set $MODEL_NAME auto" >&2
        exit 1
    fi
    LLAMA_SERVE_FLAGS=()
    if [ -n "${LA_LLAMA_PRESET_FLAGS:-}" ]; then
        read -r -a LLAMA_SERVE_FLAGS <<< "$LA_LLAMA_PRESET_FLAGS" || LLAMA_SERVE_FLAGS=()
    else
        serve_line="$(la_llama_serve_flags "$LLAMA_SERVER" "${ATOMIC_LLAMA_PRESET_DEFAULT[@]}")"
        [ -n "$serve_line" ] && read -r -a LLAMA_SERVE_FLAGS <<< "$serve_line"
    fi
    LLAMA_CMD=(
        "$LLAMA_SERVER"
        -m "$MODEL_DIR"
        --host 127.0.0.1
        --port "$TARGET_PORT"
        -c 32768
        "${LLAMA_SERVE_FLAGS[@]+${LLAMA_SERVE_FLAGS[@]}}"   # bash 3.2 + set -u: empty-safe
    )
    # shellcheck disable=SC2206  # our module's fixed flag spellings; no spaces inside a value
    [ -n "$MG_KV_FLAGS" ] && LLAMA_CMD+=($MG_KV_FLAGS)

    echo "💻 Launching $MODEL_NAME via llama-server (CPU mode) on port $TARGET_PORT..."
    nohup "${LLAMA_CMD[@]}" > "$LOG_FILE" 2>&1 &
    LLAMA_PID=$!

    wait_ready "$TARGET_PORT" "$LOG_FILE" "$MODEL_NAME" "$LLAMA_PID" "$MODEL_DIR"
    tail -n 8 "$LOG_FILE"
    _preflight_warmup "$TARGET_PORT" "$MODEL_DIR" "$MODEL_NAME" || exit 1
    echo "DISPATCH_MODEL=$MODEL_DIR"
    _succeed "$TARGET_PORT" 1
    [ "$USE_PROFILE" = "true" ] && echo "PROFILE_ID=$PROFILE_ID"
    exit 0
fi

# --- extensa branch (serve=extensa, CUDA-only, PIN-only; plan 2026-12-15 Task 5) ---------------
#     upstream github.com/dialectmaterial/extensa is compiled for ONE model family (qwen4_moe), so a
#     wrong architecture is refused here rather than crashing the engine; its DFlash2 drafter is the
#     speed premise, so a missing drafter refuses unless LA_EXTENSA_NO_DFLASH=1. --model-name serves
#     the spoof id directly (no symlink farm). A server that idle-sleeps (--idle-sleep) still answers
#     /v1/models and keeps its pid, so the shared reuse check above treats it as alive.
if [ "$SERVE" = "extensa" ]; then
    if [ -z "${LA_EXTENSA_BIN:-}" ] || ! la_backend_bin_health "$LA_EXTENSA_BIN" 2>/dev/null; then
        echo "❌ extensa (cuda-extensa) not found or not runnable: ${LA_EXTENSA_BIN:-<none discovered>}" >&2
        echo "   $MODEL_NAME is pinned to serve=extensa — a CUDA-only engine (Linux/WSL2; no GPU here, or not built)." >&2
        echo "   Install:  install/install-backend.sh --backend cuda-extensa   (or manage-backend.py --backend cuda-extensa install <version>)" >&2
        exit 1
    fi
    _require_backend_bin "extensa ($LA_EXTENSA_BIN)" "$LA_EXTENSA_BIN"
    EXT_ARCH=$(grep -oE '"model_type"[[:space:]]*:[[:space:]]*"[^"]*"' "$MODEL_DIR/config.json" 2>/dev/null \
               | head -1 | sed -E 's/.*"([^"]*)"$/\1/')
    if [ "$EXT_ARCH" != "qwen4_moe" ]; then
        echo "❌ $MODEL_NAME is pinned to serve=extensa, but its architecture is '${EXT_ARCH:-unknown}'." >&2
        echo "   extensa is compiled for qwen4_moe only (Qwen4-35B-A3B); pick another backend for this model." >&2
        exit 1
    fi
    if [ -n "${LA_EXTENSA_DFLASH_DIR:-}" ] && [ ! -d "$LA_EXTENSA_DFLASH_DIR" ]; then
        echo "❌ LA_EXTENSA_DFLASH_DIR is set to $LA_EXTENSA_DFLASH_DIR, but that directory does not exist." >&2
        exit 1
    fi
    EXT_DRAFT="${LA_EXTENSA_DFLASH_DIR:-${MODEL_DIR%/}-dflash2}"
    EXT_CMD=("$LA_EXTENSA_BIN" serve "$MODEL_DIR" --host 127.0.0.1 --port "$TARGET_PORT"
             --idle-sleep 300 --model-name "$SPOOF_PRIMARY")
    if [ -d "$EXT_DRAFT" ]; then
        EXT_CMD+=(--dflash "$EXT_DRAFT")
    elif [ "${LA_EXTENSA_NO_DFLASH:-0}" != "1" ]; then
        echo "❌ $MODEL_NAME: the DFlash2 drafter is missing ($EXT_DRAFT)." >&2
        echo "   Download RadixArk/Qwen4-35B-A3B-Dflash2 next to the model, or set LA_EXTENSA_DFLASH_DIR." >&2
        echo "   To run WITHOUT speculative decoding (slower, loses the speed premise): LA_EXTENSA_NO_DFLASH=1" >&2
        exit 1
    fi
    EXT_META="$CONFIG_DIR/server_${TARGET_PORT}.meta"
    echo "🚀 Launching $MODEL_NAME via extensa (cuda-extensa) on port $TARGET_PORT (served as $SPOOF_PRIMARY)..."
    nohup "${EXT_CMD[@]}" > "$LOG_FILE" 2>&1 &
    EXT_PID=$!
    {
        echo "backend=extensa"
        echo "alias=$MODEL_NAME"
        echo "model_dir=$MODEL_DIR"
        echo "served_id=$SPOOF_PRIMARY"
        echo "spec_config_sha256=$RAPID_SPEC_CONFIG_SHA256"
        echo "pid=$EXT_PID"
        echo "kv_dtype=$MG_KV"
        echo "kv_dtype_saved=$MG_KV"
        [ -n "${LA_TEMPERATURE:-}" ] && echo "temperature=$LA_TEMPERATURE"
    } > "$EXT_META.tmp.$$"
    mv -f "$EXT_META.tmp.$$" "$EXT_META"
    wait_ready "$TARGET_PORT" "$LOG_FILE" "$MODEL_NAME" "$EXT_PID" "$SPOOF_PRIMARY"
    tail -n 8 "$LOG_FILE"
    _preflight_warmup "$TARGET_PORT" "$SPOOF_PRIMARY" "$MODEL_NAME" || exit 1
    echo "DISPATCH_MODEL=$SPOOF_PRIMARY"
    _succeed "$TARGET_PORT" 1
    [ "$USE_PROFILE" = "true" ] && echo "PROFILE_ID=$PROFILE_ID"
    exit 0
fi

# --- SGLang branch (serve=sglang, CUDA-only): refuses with the backend's name on non-CUDA hw,
#     like serve=omlx refuses on non-Apple — never a silent fallback to another engine.
if [ "$SERVE" = "sglang" ]; then
    if [ -z "${LA_SGLANG_BIN:-}" ] || ! la_backend_bin_health "$LA_SGLANG_BIN" 2>/dev/null; then
        echo "❌ SGLang (cuda-sglang) not found or not runnable: ${LA_SGLANG_BIN:-<none discovered>}" >&2
        echo "   $MODEL_NAME is pinned to serve=sglang — a CUDA-only backend (no GPU here, or the venv is dead)." >&2
        echo "   Install:  manage-backend.py --backend cuda-sglang install <version>" >&2
        exit 1
    fi
    _require_backend_bin "SGLang ($LA_SGLANG_BIN)" "$LA_SGLANG_BIN"
    SGL_CMD=("$LA_SGLANG_BIN" -m sglang.launch_server --model-path "$MODEL_DIR"
             --host 127.0.0.1 --port "$TARGET_PORT" --served-model-name "$SPOOF_PRIMARY")
    [ -n "$TOOLP" ] && SGL_CMD+=(--tool-call-parser "$TOOLP")
    echo "🚀 Launching $MODEL_NAME via SGLang (cuda-sglang) on port $TARGET_PORT..."
    nohup "${SGL_CMD[@]}" > "$LOG_FILE" 2>&1 &
    SGL_PID=$!
    wait_ready "$TARGET_PORT" "$LOG_FILE" "$MODEL_NAME" "$SGL_PID" "$SPOOF_PRIMARY"
    tail -n 8 "$LOG_FILE"
    _preflight_warmup "$TARGET_PORT" "$SPOOF_PRIMARY" "$MODEL_NAME" || exit 1
    echo "DISPATCH_MODEL=$SPOOF_PRIMARY"
    _succeed "$TARGET_PORT" 1
    [ "$USE_PROFILE" = "true" ] && echo "PROFILE_ID=$PROFILE_ID"
    exit 0
fi

# --- TabbyAPI/ExLlamaV2 branch (serve=exl2, CUDA-only) ----------------------------------------
if [ "$SERVE" = "exl2" ]; then
    if [ -z "${LA_EXL2_BIN:-}" ] || ! la_backend_bin_health "$LA_EXL2_BIN" 2>/dev/null; then
        echo "❌ TabbyAPI (cuda-exllamav2) not found or not runnable: ${LA_EXL2_BIN:-<none discovered>}" >&2
        echo "   $MODEL_NAME is pinned to serve=exl2 — a CUDA-only backend (no GPU here, or the venv is dead)." >&2
        echo "   Install:  manage-backend.py --backend cuda-exllamav2 install <version>" >&2
        exit 1
    fi
    _require_backend_bin "TabbyAPI ($LA_EXL2_BIN)" "$LA_EXL2_BIN"
    EXL2_DIR="$(cd "$(dirname "$LA_EXL2_BIN")/.." && pwd)"
    EXL2_CMD=("$LA_EXL2_BIN" "$EXL2_DIR/main.py" --model_dir "$MODEL_DIR" --host 127.0.0.1 --port "$TARGET_PORT")
    echo "🚀 Launching $MODEL_NAME via TabbyAPI (cuda-exllamav2) on port $TARGET_PORT..."
    nohup "${EXL2_CMD[@]}" > "$LOG_FILE" 2>&1 &
    EXL2_PID=$!
    wait_ready "$TARGET_PORT" "$LOG_FILE" "$MODEL_NAME" "$EXL2_PID" "$SPOOF_PRIMARY"
    tail -n 8 "$LOG_FILE"
    _preflight_warmup "$TARGET_PORT" "$SPOOF_PRIMARY" "$MODEL_NAME" || exit 1
    echo "DISPATCH_MODEL=$SPOOF_PRIMARY"
    _succeed "$TARGET_PORT" 1
    [ "$USE_PROFILE" = "true" ] && echo "PROFILE_ID=$PROFILE_ID"
    exit 0
fi

# --- vllm-mlx branch (LEGACY lane — rapid is the default; see config-lib's backend vocabulary) --
TMP_CONFIG="$CONFIG_DIR/vllm_config_${TARGET_PORT}.yaml"
{
  echo "manager:"
  echo "  memory_budget_gb: $LA_MEMORY_BUDGET_GB"
  echo "models:"
  for _id in $(printf '%s' "$SPOOF_NAME" | tr ',' ' ') "$MODEL_NAME"; do
    [ -n "$_id" ] || continue
    echo "  - name: \"$_id\""
    echo "    path: \"$MODEL_DIR\""
    echo "    max_model_len: $LA_MAX_MODEL_LEN"
    echo "    kv_cache_quantization_level: 4"
  done
} > "$TMP_CONFIG"

EXTRA_ARGS=(--enable-auto-tool-choice --tool-call-parser "$TOOLP" --timeout "$LA_SERVER_TIMEOUT_S")
[ -n "$REASONP" ] && EXTRA_ARGS+=(--reasoning-parser "$REASONP" --default-temperature 0.6 --default-top-p 0.95)
export VLLM_MLX_ENABLE_THINKING="${VLLM_MLX_ENABLE_THINKING:-$THINK}"

[ "$MG_KV" != "auto" ] && echo "⚠️  KV precision $MG_KV is saved for $MODEL_NAME, but vllm-mlx has no KV-dtype serve flag (its config carries a fixed quantization level) — not applied." >&2
_require_backend_bin "vllm-mlx ($LA_VENV/vllm-mlx)" "$LA_VENV/vllm-mlx"
echo "🚀 Launching $MODEL_NAME on free port $TARGET_PORT  (🧠 thinking: $VLLM_MLX_ENABLE_THINKING)..."
nohup "$LA_VENV/vllm-mlx" serve --models-config "$TMP_CONFIG" --port "$TARGET_PORT" "${EXTRA_ARGS[@]}" > "$LOG_FILE" 2>&1 &
wait_ready "$TARGET_PORT" "$LOG_FILE" "$MODEL_NAME" "$!" "$SPOOF_PRIMARY"
tail -n 8 "$LOG_FILE"
_preflight_warmup "$TARGET_PORT" "$SPOOF_PRIMARY" "$MODEL_NAME" || exit 1
echo "DISPATCH_MODEL=$MODEL_NAME"
_succeed "$TARGET_PORT" 1
[ "$USE_PROFILE" = "true" ] && echo "PROFILE_ID=$PROFILE_ID"
