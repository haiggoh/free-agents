#!/usr/bin/env bash
# requires: bash>=4 (door: bin/fa-door) — launcher-store internals: run through the door, which re-execs under a modern bash or prints one reason
# config-lib.sh — the OVERLAY loader for local-agents.
#
# Design (the "additive overlay" principle): your machine-specific values and model
# registry live in config.local.sh, which is GITIGNORED and never published. This lib
# loads config.local.sh if present, otherwise falls back to the shipped config.example.sh
# so a fresh clone still runs (with example defaults) and shows you what to customize.
# Nothing here touches your ~/.claude/settings.json or any other tool's config.
#
# Sourced by launch-claude-agent.sh, local-llm-hotswap.sh, and csl.

# Resolve the plugin root (this file is in <root>/config/).
# Handle being sourced from bash -c or similar where BASH_SOURCE[0] may be empty/unset.
# Respect pre-set LA_CONFIG_DIR (e.g., from tests) to allow overriding the config location.
if [[ -z "${LA_CONFIG_DIR:-}" ]]; then
    if [[ -n "${BASH_SOURCE[0]:-}" && "${BASH_SOURCE[0]}" != "${0}" ]]; then
        _cl_src="${BASH_SOURCE[0]}"
    elif [[ -n "${BASH_SOURCE[0]:-}" ]]; then
        _cl_src="${BASH_SOURCE[0]}"
    else
        _cl_src="${0}"
    fi
    LA_CONFIG_DIR="$(cd "$(dirname "${_cl_src}")" && pwd)"
    _LA_CONFIG_DIR_EXPLICIT=0
else
    _LA_CONFIG_DIR_EXPLICIT=1
fi
LA_ROOT="$(cd "$LA_CONFIG_DIR/.." && pwd)"

# The LIVE config (0.41.1; precedence fixed 2026-10-23): config.local.sh is machine state that
# is deliberately GITIGNORED, so a second copy of this code (an installed plugin, a fresh
# worktree) has none of it and silently fell back to shipped example defaults — every
# registered model read as "on disk, not registered yet" there (user report 2026-10-23; the
# registry itself was never lost). The state dir serves exactly those trees.
# PRECEDENCE: an explicit LA_CONFIG_DIR (tests, one-off overrides) wins; then the OWN tree's
# config.local.sh when it has one (a standalone install's seeded file, a test sandbox's
# fixture — the 0.41.1 state-wins order hijacked sandboxes and loaded the real machine roster
# into them); then the machine-stable state dir when it holds a config.local.sh; else the own
# tree's example defaults. One registry comes from MOVING the live file into the state dir, so
# real checkouts have no own file left to shadow it — not from the state dir outranking an
# existing one. LA_CONFIG_DIR itself stays code-adjacent: LA_ROOT below locates bin/install
# relative to it.
LA_USER_STATE_DIR="${LA_USER_STATE_DIR:-$HOME/.local/share/free-agents}"
_LA_STATE_CONFIG_DIR="$LA_USER_STATE_DIR/config"
# A PRE-SET LA_LIVE_CONFIG_DIR is honoured only when it is an operator override (no _LA_LIVE_FOR
# marker) or was resolved for THIS code tree (a re-source, or a child of the same checkout). This
# file exports it, so every process a launcher session starts inherits it; honouring a value
# resolved for ANOTHER tree loaded the real machine roster into test sandboxes and turned 15 suites
# red whenever a gate ran from a launcher session (test-shell-suites-red-live, 2026-10-27).
if [[ -n "${LA_LIVE_CONFIG_DIR:-}" && ( -z "${_LA_LIVE_FOR:-}" || "${_LA_LIVE_FOR}" == "$LA_CONFIG_DIR" ) ]]; then
    :
else
    if [[ -f "$LA_CONFIG_DIR/config.local.sh" ]]; then
        LA_LIVE_CONFIG_DIR="$LA_CONFIG_DIR"
    elif [[ "$_LA_CONFIG_DIR_EXPLICIT" == 0 && -f "$_LA_STATE_CONFIG_DIR/config.local.sh" ]]; then
        LA_LIVE_CONFIG_DIR="$_LA_STATE_CONFIG_DIR"
    else
        LA_LIVE_CONFIG_DIR="$LA_CONFIG_DIR"
    fi
    # Resolved HERE, so mark which tree it belongs to (an operator override stays unmarked).
    _LA_LIVE_FOR="$LA_CONFIG_DIR"
    export _LA_LIVE_FOR
fi
export LA_LIVE_CONFIG_DIR

# --- roles: the STABLE vocabulary the routing rules refer to -------------------
# The offload rules (skill + CLAUDE.md) route by ROLE, never by a specific model name, so the
# roster can change without touching any rule. A model declares which role(s) it can fill via the
# `roles` field of la_register; a role may be filled by 0, 1, or several models (several = the
# user's A/B choice). One model can also fill several roles by varying EFFORT/thinking (fast =
# operator/utility, deeper = reasoner/validator), so a small roster spans a wide role spectrum.
# These four are the current canonical roles — keep the names stable, but they're EXTENSIBLE (add
# tags like coder/vision/long-context as the roster grows; reports list canonical + extras):
#   operator  — the BROAD DEFAULT / catch-all: bulk / mechanical / tool-driving (favor it)
#   reasoner  — escalation: reasoning-heavy first pass (analysis, trade-offs, plan drafts)
#   validator — escalation: independent validation / second-opinion / adversarial review
#   utility   — down-shift: cheap classification / extraction at volume
LA_CANONICAL_ROLES="operator reasoner validator utility"

# --- backend vocabulary and the DEFAULT MLX backend --------------------------
# Two kinds of value can appear in a registration's `serve` field:
#
#   GENERIC   mlx | "" (empty)      "whichever MLX backend this machine defaults to"
#   PINNED    rapid | vllm | mlx_lm | llama_cpp    "exactly this backend, never substituted"
#
# A generic value is resolved ONCE, in la_finalize_serve (called by la_load_config after the
# machine defaults are applied), to $LA_DEFAULT_MLX_BACKEND. Every consumer therefore reads an
# already-resolved concrete backend out of LA_SERVE / LA_CUR_SERVE and needs no resolution logic
# of its own — while LA_SERVE_DECLARED keeps what the config actually said, so reports can show
# "mlx→rapid" instead of pretending the file said "rapid". Nothing is hidden: la_aliases_help,
# hotswap and the launcher all print the resolved backend AND the declaration it came from.
#
# ★ 2026-08-31 — the default flipped from vllm to rapid. Rapid-MLX's hybrid prefix cache is what
#   made interactive local sessions usable at all (27,290 of 27,584 prompt tokens cached; warm
#   TTFT 2.0s vs 135.6s cold on the incumbent), so it is the backend a bare registration should
#   get. vllm-mlx remains fully supported as an explicit pin and is the LEGACY comparison lane.
#   ONE-LINE ROLLBACK: set LA_DEFAULT_MLX_BACKEND=vllm in config.local.sh — every generic
#   registration reverts, and every explicit pin is unaffected either way.
#
# llama_cpp is deliberately NOT reachable from a generic value: GGUF artifacts belong to
# llama.cpp / llama-server and MLX backends cannot load them, so a GGUF model must pin
# serve=llama_cpp explicitly. la_finalize_serve warns loudly if a GGUF-looking artifact ends up
# on an MLX backend, because that combination fails late (at weight load) and confusingly.
# omlx is a legal PIN (oMLX, Homebrew tap jundot/omlx) for architectures only oMLX's bundled
# mlx_lm/mlx_vlm can build — measured 2026-10-15: 0.16.1 (rapid-mlx) rejected `laguna` and lacked
# `deepseek_v4`. bin/la-detect-backend.py chooses it per model; it is never the machine default.
# extensa (plan 2026-12-15 Task 5) is a CUDA-only PIN: the engine is compiled for one model family
# (qwen4_moe), so it must never be reachable from a generic value (not in LA_MLX_BACKENDS).
# mlx_vlm (0.87.3): upstream mlx-vlm's own server (the M1-alt manager's venv) for
# multimodal/vl registrations — NOT in LA_MLX_BACKENDS (it serves vision-language
# models, not arbitrary MLX text models). The lane resolves its venv from the promoted
# LA_MLX_VLM_VENV pin.
# prism (M3): the PrismML llama.cpp fork — installs from the Atomic registry (the manager's
# lane), serves ternary GGUFs with the Atomic serving profile. Not in LA_MLX_BACKENDS (it reads
# GGUFs, not MLX models).
LA_SERVE_BACKENDS="rapid vllm mlx_lm omlx moespresso mlx_vlm prism llama_cpp litellm api extensa"
LA_SERVE_GENERIC="mlx auto"
# Which backends a GENERIC value may resolve to. Narrower than LA_SERVE_BACKENDS on purpose:
# llama_cpp, litellm and api are legal PINS but must never be the MLX default, or flipping one line would reroute
# every MLX model to an engine that cannot load safetensors at all. omlx is excluded for a different
# reason: it is a per-model hard dependency, and its single-maintainer bus factor keeps the machine
# default on rapid (roadmap 0.24.0, corrected 2026-10-15).
LA_MLX_BACKENDS="rapid vllm mlx_lm"

# --- canonical Claude spoof identities: ONE place to edit when Anthropic ships a model ---------
# Claude Code will only talk to a model id its org allowlist recognises, so every local server
# answers to a Claude id it does not actually run ("spoofing"). Those ids therefore have to track
# Anthropic's lineup — and they used to be written out literally on every la_register line (40 of
# them), which made a new model a 40-line edit where any missed line KEEPS WORKING while serving a
# stale id. Silent-stale, not loud-broken: the same failure shape as a shortcut that pins a roster
# name. So the ids live here, once, and a registration may leave the spoof field EMPTY to inherit
# them.
#
# LA_SPOOF_CURRENT is what a current Claude Code asks for; LA_SPOOF_PREVIOUS keeps one older client
# working. When the next model lands (5-2, 6, …), move CURRENT down to PREVIOUS and put the new id
# in CURRENT — one edit, and every registration that did not override follows.
#
# ⚠ Order is load-bearing, and the two backends do NOT treat the list alike:
#   vllm-mlx serves EVERY id in the list, so either one satisfies a client.
#   Rapid-MLX takes a single --served-model-name and gets only the FIRST id.
# On Rapid the fallback id is therefore NOT reachable, which is why consumers must read the ids a
# port actually advertises (/v1/models, or the per-port served_id in the meta file) instead of
# assuming the configured primary. See tests/test_spoof_identity.sh.
: "${LA_SPOOF_CURRENT:=claude-opus-5-5}"
: "${LA_SPOOF_PREVIOUS:=claude-opus-5}"
# The list la_register falls back to when its spoof field is empty. An overlay may override this
# wholesale, and any single registration may still name its own ids (llama-scout pins a Haiku id).
: "${LA_SPOOF_DEFAULT:=${LA_SPOOF_CURRENT},${LA_SPOOF_PREVIOUS}}"
# Utility tier: a small/fast local model spoofs Haiku rather than Opus.
: "${LA_SPOOF_UTILITY:=claude-haiku-4-5-20251001}"
# The dense classifier identity Auto Mode exposes alongside the session id.
: "${LA_SPOOF_CLASSIFIER:=claude-sonnet-5}"

# --- parsing the ids a port advertises ----------------------------------------
# Every consumer decides what a server is serving by reading /v1/models, and the obvious
# `grep -o '"id":"[^"]*"'` has two independent bugs, both silent:
#
#   1. It requires NO whitespace after the colon, so a server that pretty-prints
#      ("id": "x") yields NOTHING and the caller concludes the port serves nothing.
#      Measured 2026-09-13: la-reboot.sh reported a working server as "not ready".
#   2. The tempting fix — sed -n 's/.*"id"[[:space:]]*:[[:space:]]*"\([^"]*\)".*/\1/p' —
#      is whitespace-tolerant but returns only the LAST id on a line, because the leading
#      .* is greedy. vllm-mlx serves EVERY id in the spoof list on one line, and reuse
#      matching compares against the whole set, so that fix breaks reuse instead.
#
# Both properties are needed at once: tolerate whitespace, and return every id, one per
# line (callers use `grep -qxF` against the output). Known limits, neither of which occurs
# in these payloads: a newline BETWEEN the key and its value is not matched (grep is
# line-based), and an escaped quote inside a value truncates it.
#
# Reads stdin, writes one id per line. la-reboot.sh deliberately does NOT source this file —
# a recovery tool must not depend on the stack it is repairing — so it carries its own copy of
# the same expression; keep them in step. (la-evict.sh only kills listeners; it never parses
# /v1/models, so it needs no copy.)
la_parse_served_ids() {
  grep -oE '"id"[[:space:]]*:[[:space:]]*"[^"]*"' | sed -E 's/.*:[[:space:]]*"([^"]*)"/\1/'
}

# --- model registry storage (populated by la_register in the config file) ----
# Parallel arrays keyed by insertion; la_lookup fills LA_* vars for a given alias.
LA_ALIASES=()
# Assoc arrays need bash 4+; under macOS /bin/bash 3.2, declare -A is a hard error, so
# guard the declarations: sourcing stays clean under 3.2 and la_load_config (below)
# refuses loudly there — the non-registry helpers keep working under 3.2 (waypoint
# config-lib-sh-requires-bash-4).
if (( BASH_VERSINFO[0] >= 4 )); then
declare -A LA_SUBDIR LA_SERVE LA_SERVE_DECLARED LA_TOOLP LA_REASONP LA_THINK LA_SPOOF LA_EFFORT LA_ROLES LA_REPO LA_SIZE
declare -A LA_RAPID_SPEC_CONFIG LA_STATUS   # LA_STATUS: 12th-field status word (e.g. "experimental"), never a spec
# Optional per-alias Claude Code auto-compaction overrides. csl applies
# these only to the selected model's child launcher process.
declare -A LA_SESSION_AUTO_COMPACT

# Per-model local overrides (can be set in config.local.sh)
declare -A LA_MODEL_CONTEXT_OVERRIDE LA_MODEL_AUTOCOMPACT_OVERRIDE

# Derived catalogue context/autocompaction (loaded from model-catalogue-derived.psv)
# These provide the catalogue defaults per model folder.
declare -A LA_CATALOGUE_CONTEXT LA_CATALOGUE_AUTOCOMPACT LA_CATALOGUE_EXTENDED_CONTEXT LA_CATALOGUE_EXTENDED_AUTOCOMPACT LA_CATALOGUE_ENTRY_TYPE
fi

# la_register <alias> <subdir> <serve:mlx|rapid|vllm|mlx_lm|omlx|llama_cpp|litellm|api> <tool_parser> <reasoning_parser>
#             <thinking:true|false> <spoof_id> <effort> [roles] [hf_repo] [size_gb] [rapid_spec_json]
# reasoning_parser may be "" (none). The last four are OPTIONAL and additive, so pre-existing
# 8-field config lines keep working unchanged:
#   roles    comma-separated role tags (see LA_CANONICAL_ROLES); "" = untagged (still launchable,
#            just not offered by role in the resolver).
#   hf_repo  Hugging Face repo id — lets the interactive installer download this model; "" = the
#            installer won't manage it (you place the weights yourself).
#            For serve=litellm|api: the provider/model identifier for the API (e.g., "nvidia/nemotron-3-ultra-550b-a55b").
#   size_gb  approx download size, for the installer's disk/consent display; "" = unknown.
#            For serve=litellm|api: the model parameter count in billions (e.g., "550").
#   rapid_spec_json  optional Rapid --speculative-config JSON; "" = force baseline decode.
# Called once per model from the config file.
la_register() {
  local alias="$1"
  LA_ALIASES+=("$alias")
  # Keep the DECLARED serve value verbatim. LA_SERVE holds the same string for now and is
  # rewritten to a concrete backend by la_finalize_serve; resolution cannot happen here because
  # the config file may set LA_DEFAULT_MLX_BACKEND after (or never, leaving it to the default).
  LA_SUBDIR[$alias]="$2"; LA_SERVE[$alias]="$3"; LA_SERVE_DECLARED[$alias]="$3"
  LA_TOOLP[$alias]="$4"
  LA_REASONP[$alias]="$5"; LA_THINK[$alias]="$6"
  # An empty spoof field inherits the central default, so a registration need not name any Claude
  # model at all — that is what keeps a new Anthropic release a one-line change here.
  LA_SPOOF[$alias]="${7:-$LA_SPOOF_DEFAULT}"
  [ -n "${LA_SPOOF[$alias]}" ] || LA_SPOOF[$alias]="$LA_SPOOF_DEFAULT"
  LA_EFFORT[$alias]="$8"
  LA_ROLES[$alias]="${9:-}"; LA_REPO[$alias]="${10:-}"; LA_SIZE[$alias]="${11:-}"
  # Only a JSON object is a speculative config. The live "experimental roster" block writes a
  # STATUS word ("experimental") in this 12th field; passed through, hotswap launched rapid with
  # `--speculative-config experimental` and 0.36.0 derived phantom -no-mtp variants (measured
  # 2026-10-16). A non-JSON value is kept as the status it is, never as a spec.
  case "${12:-}" in
    "{"*) LA_RAPID_SPEC_CONFIG[$alias]="${12}"; LA_STATUS[$alias]="" ;;
    *)    LA_RAPID_SPEC_CONFIG[$alias]=""; LA_STATUS[$alias]="${12:-}" ;;
  esac
}

# la_derive_mtp_variants -> for every registration carrying a speculative config (rapid_spec_json),
# register <alias>-no-mtp: the same weights and settings with NO drafter, so the picker and the
# tournament can compare a model with and without speculative decoding (user 2026-10-06). The empty
# spec makes hotswap pass --no-spec-decode, and its different spec hash keeps the two on separate
# servers. LA_MTP_VARIANTS=0 turns this off; an explicit registration of the name always wins.
la_derive_mtp_variants() {
  [ "${LA_MTP_VARIANTS:-1}" = "0" ] && return 0
  local a v
  for a in "${LA_ALIASES[@]:-}"; do
    [ -n "$a" ] && [ -n "${LA_RAPID_SPEC_CONFIG[$a]:-}" ] || continue
    case "$a" in *-no-mtp) continue ;; esac
    v="$a-no-mtp"
    [ -n "${LA_SUBDIR[$v]+x}" ] && continue
    la_register "$v" "${LA_SUBDIR[$a]}" "${LA_SERVE_DECLARED[$a]}" "${LA_TOOLP[$a]}" \
      "${LA_REASONP[$a]}" "${LA_THINK[$a]}" "${LA_SPOOF[$a]}" "${LA_EFFORT[$a]}" \
      "${LA_ROLES[$a]:-}" "${LA_REPO[$a]:-}" "${LA_SIZE[$a]:-}" ""
  done
}

# --- retired aliases: a rename must not fail silently -------------------------
# la_retired <old-alias> <replacement-alias-or-note>
# When an alias goes away (typically because the thing it named became the default), a bare
# "unknown alias" is a dead end: the user typed a name that worked last week and gets no route
# forward. Registering it here keeps the OLD name discoverable — la_retired_hint prints where it
# went, so the unknown-alias error can say "renamed" instead of "no such thing".
if (( BASH_VERSINFO[0] >= 4 )); then
declare -A LA_RETIRED=()
fi
la_retired() { (( BASH_VERSINFO[0] >= 4 )) && LA_RETIRED[$1]="$2"; }

# la_retired_hint <alias> -> prints a one-line redirect on stderr if <alias> was retired.
# Returns 0 if a hint was printed, 1 if the alias is simply unknown.
la_retired_hint() {
  local a="$1"
  [ -n "${LA_RETIRED[$a]+x}" ] || return 1
  echo "ℹ️  '$a' was RETIRED — ${LA_RETIRED[$a]}" >&2
  return 0
}

# la_prism_server -> prints the PrismML llama-server the serve=prism lane launches; exit 1 if none.
# LA_PRISM_SERVER (a dir, its bin/llama-server) wins; else the highest-NUMBERED build under
# ~/.local/prism/b<N>/ (a lexical sort would rank b9999 above b12368), in either layout the
# prism manager accepts: <build>/bin/llama-server or a flat <build>/llama-server.
la_prism_server() {
  if [ -n "${LA_PRISM_SERVER:-}" ]; then
    local o="${LA_PRISM_SERVER%/bin}/bin/llama-server"
    [ -x "$o" ] && { printf '%s\n' "$o"; return 0; }
    # the override is set but unusable — say so, never render it as "nothing installed"
    echo "LA_PRISM_SERVER override not runnable: $o" >&2
    return 1
  fi
  local d n best=-1 hit="" s
  for d in "$HOME"/.local/prism/b*/; do
    n="${d%/}"; n="${n##*/b}"
    case "$n" in ''|*[!0-9]*) continue ;; esac
    for s in "${d}bin/llama-server" "${d}llama-server"; do
      if [ -x "$s" ] && [ "$n" -gt "$best" ]; then best="$n"; hit="$s"; break; fi
    done
  done
  [ -n "$hit" ] && { printf '%s\n' "$hit"; return 0; }
  return 1
}

# la_backend_bin_health <binary> -> exit 0 when the backend binary can actually RUN; else exit 1
# with one "broken: <reason>" line on stderr. `[ -x ]` is not enough: a Homebrew upgrade deletes
# the patch keg a venv was built on and leaves bin/<backend> executable (measured 2026-10-30,
# rapid-mlx-0.16.1 — every Rapid launch then stalled at the readiness deadline). So: the file, its
# #! interpreter, and — for a venv — RUN bin/python. A missing interpreter fails instantly, so no
# timeout wrapper is needed (macOS has no GNU `timeout`). Mirrors venv_health() in
# install/managers/_common.py; tests/test_backend_bin_health.sh pins both behaviours.
la_backend_bin_health() {
  local bin="${1:-}" first interp py
  if [ -z "$bin" ] || [ ! -f "$bin" ] || [ ! -x "$bin" ]; then
    echo "broken: missing or not executable: ${bin:-<empty>}" >&2; return 1
  fi
  IFS= read -r first < "$bin" 2>/dev/null || true
  case "$first" in
    '#!'*)
      interp="${first#\#!}"; interp="${interp#"${interp%%[! ]*}"}"; interp="${interp%% *}"
      if [ -n "$interp" ] && [ ! -x "$interp" ]; then
        echo "broken: $bin names a missing interpreter: $interp${interp:+$( [ -L "$interp" ] && printf ' -> %s' "$(readlink "$interp")")}" >&2
        return 1
      fi ;;
  esac
  py="$(dirname "$bin")/python"
  if [ -L "$py" ] || [ -e "$py" ]; then
    if ! "$py" -c 'import encodings' >/dev/null 2>&1; then
      echo "broken: $py cannot start — its base Python is gone ($(readlink "$py" 2>/dev/null || echo "$py"))" >&2
      return 1
    fi
  fi
  return 0
}

# la_backend_roots -> the venv roots scanned for managed installs, NEW root first, one
# per line (0.58.0): the 0.50.0 XDG root and the legacy shared ~/.venvs, still READ so
# pre-0.50.0 installs keep working. Mirrors install/managers/base.py discovery_roots();
# every shell reader goes through this so shell and Python cannot disagree about
# where venvs live.
la_backend_roots() {
  printf '%s\n' "${XDG_DATA_HOME:-$HOME/.local/share}/free-agents/backends"
  printf '%s\n' "$HOME/.venvs"
}

# la_relocated_pin <path> -> when <path> is a NON-EXECUTABLE managed-venv binary
# (<root>/<prefix>-<ver>/<rest>), print the SAME <prefix>-<ver>/<rest> under the OTHER
# root when that copy passes la_backend_bin_health. 0.58.0: migration and manual
# reinstalls move venvs between the legacy ~/.venvs and the XDG root, which used to
# leave an explicit pin pointing at a deleted directory and gate the whole lane.
# A different version is NEVER substituted — the pin names a version on purpose —
# and nothing is printed (exit 1) unless a replacement was printed; the caller warns.
la_relocated_pin() {
  local b="${1:-}" pair name ver rest root cand
  [ -n "$b" ] || return 1
  [ -x "$b" ] && return 1
  pair="$(printf '%s' "$b" | sed -nE 's#.*/(\.venvs|free-agents/backends)/(rapid-mlx|vllm-mlx|litellm)-([0-9][^/]*)/(.+)#\2 \3 \4#p')"
  [ -n "$pair" ] || return 1
  name="${pair%% *}"; pair="${pair#* }"
  ver="${pair%% *}"; rest="${pair#* }"
  while IFS= read -r root; do
    case "$b" in "$root"/*) continue ;; esac  # the OTHER root only
    cand="$root/$name-$ver/$rest"
    if [ -x "$cand" ] && la_backend_bin_health "$cand" 2>/dev/null; then
      printf '%s\n' "$cand"
      return 0
    fi
  done < <(la_backend_roots)
  return 1
}

# la_backend_repair_hint <binary> -> the one command that rebuilds a managed venv binary, or a
# reinstall hint for anything the backend manager does not own.
la_backend_repair_hint() {
  local b="${1:-}" name ver
  name="$(printf '%s' "$b" | sed -nE 's#.*/(\.venvs|free-agents/backends)/(rapid-mlx|vllm-mlx|litellm)-([0-9][^/]*)/bin/.*#\2#p')"
  ver="$(printf '%s' "$b" | sed -nE 's#.*/(\.venvs|free-agents/backends)/(rapid-mlx|vllm-mlx|litellm)-([0-9][^/]*)/bin/.*#\3#p')"
  if [ -n "$name" ] && [ -n "$ver" ]; then
    echo "python3 \"${LA_ROOT:-<free-agents>}/install/manage-backend.py\" --backend $name repair $ver"
  else
    echo "reinstall the package that provides $b"
  fi
}

# la_discover_cuda_bin <venv-prefix> <binary> -> prints the first HEALTHY CUDA-backend binary
# from the versioned venvs under <LA_USER_STATE_DIR>/cuda-backends (0.49.0 Task 14), newest by
# sort -V, every candidate through la_backend_bin_health. Defaults: cuda-vllm / vllm.
la_discover_cuda_bin() {
  local prefix="${1:-cuda-vllm}" bin="${2:-vllm}" root c
  root="${LA_USER_STATE_DIR:-$HOME/.local/share/free-agents}/cuda-backends"
  while IFS= read -r c; do
    [ -x "$c" ] && la_backend_bin_health "$c" 2>/dev/null && { echo "$c"; return 0; }
  done < <(find "$root" -maxdepth 2 -name "$prefix-*" -type d 2>/dev/null | sed "s|$|/bin/$bin|" | sort -V -r)
  echo ""
  return 1
}

# la_discover_rapid_bin -> prints the first HEALTHY Rapid-MLX executable, or "".
# Order is deliberate: the brew install first, because that is the one the user's own upgrade
# habit keeps current; a PATH install second; the versioned venvs last and newest-first, so a
# machine that pre-dates the brew formula behaves exactly as it did before. Every candidate must
# pass la_backend_bin_health: a dead newest venv is skipped, never handed to a launcher.
# _LA_RAPID_SYSTEM_CANDIDATES overrides the fixed brew paths (tests set it empty).
la_discover_rapid_bin() {
  local c name root d
  for c in ${_LA_RAPID_SYSTEM_CANDIDATES-/opt/homebrew/bin/rapid-mlx /usr/local/bin/rapid-mlx}; do
    [ -x "$c" ] && la_backend_bin_health "$c" 2>/dev/null && { echo "$c"; return 0; }
  done
  c="$(command -v rapid-mlx 2>/dev/null)"
  [ -n "$c" ] && la_backend_bin_health "$c" 2>/dev/null && { echo "$c"; return 0; }
  # Newest venv by version sort, not by mtime: reinstalling an OLD version would otherwise make
  # it look newest. `sort -V` orders 0.12.18 < 0.13.2 correctly, which a lexical sort does not.
  # Both roots, via la_backend_roots (0.58.0): sort the <prefix>-<ver> DIRNAMES — a full-path
  # sort would hand a version tie to ~/.venvs (reverse-lexicographic), and the tie must go to
  # the NEW root — then check the roots in la_backend_roots order per version. Managed names
  # only (`rapid-mlx-[0-9]*`): the user's own ~/.venvs/rapid-mlx-notes is never a candidate.
  while IFS= read -r name; do
    while IFS= read -r root; do
      c="$root/$name/bin/rapid-mlx"
      [ -x "$c" ] && la_backend_bin_health "$c" 2>/dev/null && { echo "$c"; return 0; }
    done < <(la_backend_roots)
  done < <( { la_backend_roots | while IFS= read -r root; do
                find "$root" -maxdepth 2 -name 'rapid-mlx-[0-9]*' ! -name '*.repair-*' -type d 2>/dev/null
              done; } | while IFS= read -r d; do printf '%s\n' "${d##*/}"; done | sort -V -r -u)
  echo ""
  return 1
}

# --- MoEspresso: pinned to the 3.x line, resolved by KEG PATH never by PATH name --------------
# ★ The order below is load-bearing, and the reason is measured (2026-10-25). Homebrew links the
# UNVERSIONED `moespresso` (currently 4.0.0) at /opt/homebrew/bin/moespresso, and it STAYS there
# after `brew install moespresso@3` — brew says so out loud: "the following moespresso@3
# executables are shadowed by linked moespresso commands". 4.0.0 is a Qwen engine that REFUSES a
# MoEspresso-packaged DeepSeek V4 model with `Error: unsupported required package feature`
# (the package manifest requires `calibration` + `deepseek_v4_per_layer_experts`). So a discovery
# that accepts the PATH name reports a healthy install which fails at load time — silent-wrong,
# and the worst kind: every command succeeds until 53 GB have been read.
la_moespresso_reports_3x() {
  local v
  v="$("$1" --version 2>&1 | head -1 | awk '{for (i=1; i<=NF; i++) if ($i ~ /^v?[0-9]+\./) {print $i; exit}}')"
  case "$v" in
    3.*|v3.*) return 0 ;;
    *) return 1 ;;
  esac
}

la_discover_moespresso_bin() {
  local root c
  # 1. An operator pin (LA_MOESPRESSO_BIN) always wins — INCLUDING a set-but-EMPTY one, which
  #    means "this machine has no MoEspresso" and resolves to nothing. bin/la-detect-backend.py
  #    reads the same variable the same way, so the two implementations cannot disagree about
  #    whether a binary is present; an empty pin that meant "discover" here but "none" there is
  #    how a gate and a launcher end up with opposite answers about the same model.
  if [ -n "${LA_MOESPRESSO_BIN+set}" ]; then
    if [ -x "${LA_MOESPRESSO_BIN:-}" ]; then echo "$LA_MOESPRESSO_BIN"; return 0; fi
    echo ""; return 1
  fi
  # 2. The @3 kegs, newest first. Same `sort -V` rule as rapid above: version, not mtime.
  root="${LA_MOESPRESSO_CELLAR_ROOT:-/opt/homebrew/Cellar/moespresso@3}"
  while IFS= read -r c; do
    [ -x "$c" ] && { echo "$c"; return 0; }
  done < <(find "$root" -maxdepth 3 -path '*/bin/moespresso' 2>/dev/null | sort -V -r)
  # 3. Homebrew's versioned symlink, then the unversioned PATH entry — accepted ONLY when the
  #    binary itself reports a 3.x version. This is where a 4.x machine correctly yields nothing.
  for c in /opt/homebrew/bin/moespresso@3 /usr/local/bin/moespresso@3 \
           "${LA_MOESPRESSO_PATH_BIN:-}" /opt/homebrew/bin/moespresso /usr/local/bin/moespresso; do
    [ -n "$c" ] && [ -x "$c" ] || continue
    la_moespresso_reports_3x "$c" && { echo "$c"; return 0; }
  done
  echo ""
  return 1
}


# la_resolve_serve <declared> -> prints the concrete backend a declared value means.
# Generic ("", mlx, auto) -> $LA_DEFAULT_MLX_BACKEND. Anything in LA_SERVE_BACKENDS is a pin and
# passes through. Legacy spellings are normalized. An unrecognized value is a config ERROR: it
# would otherwise reach the launcher as an unknown backend and fall through to the vllm branch,
# which is exactly the kind of silent wrong-backend run this vocabulary exists to prevent.
la_resolve_serve() {
  local d="$1"
  case "$d" in
    vllm-mlx|vllm_mlx)      echo vllm ;;
    rapid-mlx|rapid_mlx)    echo rapid ;;
    mlx-lm|mlx_lm.server)   echo mlx_lm ;;
    llama.cpp|llama-cpp|llama_server|llama-server) echo llama_cpp ;;
    oMLX|OMLX|omlx-serve)   echo omlx ;;
    *)
      case " $LA_SERVE_GENERIC " in
        *" ${d:-mlx} "*) echo "$LA_DEFAULT_MLX_BACKEND"; return 0 ;;
      esac
      case " $LA_SERVE_BACKENDS " in
        *" $d "*) echo "$d"; return 0 ;;
      esac
      echo "__invalid__"; return 1 ;;
  esac
}

# la_finalize_serve -> rewrite LA_SERVE from LA_SERVE_DECLARED for every registration.
# Called from la_load_config AFTER the machine defaults, so LA_DEFAULT_MLX_BACKEND is settled.
# Idempotent: it always reads the declared value, never its own output.
la_finalize_serve() {
  local a d r bad=0
  # Validate the machine default itself before it is handed to any registration. A typo here
  # would otherwise be copied onto the whole roster at once.
  case " $LA_MLX_BACKENDS " in
    *" $LA_DEFAULT_MLX_BACKEND "*) ;;
    *) echo "❌ local-agents: LA_DEFAULT_MLX_BACKEND='$LA_DEFAULT_MLX_BACKEND' is not an MLX backend." >&2
       echo "   It must be one of: $LA_MLX_BACKENDS   (llama_cpp is a per-model PIN only — GGUF artifacts)" >&2
       return 1 ;;
  esac
  for a in "${LA_ALIASES[@]:-}"; do
    [ -n "$a" ] || continue
    d="${LA_SERVE_DECLARED[$a]:-}"
    r="$(la_resolve_serve "$d")" || {
      echo "❌ local-agents: model '$a' declares serve='$d', which is not a backend." >&2
      echo "   Pinned backends: $LA_SERVE_BACKENDS   Generic (resolves to the default): $LA_SERVE_GENERIC" >&2
      bad=1; continue
    }
    LA_SERVE[$a]="$r"
    # GGUF cannot load on an MLX backend. Catching it here turns a confusing late failure at
    # weight-load time into one line naming the model and the fix.
    case "${LA_SUBDIR[$a]:-}" in
      *gguf*|*GGUF*)
        case "$r" in
          rapid|vllm|mlx_lm|omlx)
            echo "⚠️  local-agents: '$a' looks like a GGUF artifact (${LA_SUBDIR[$a]}) but resolves to serve=$r." >&2
            echo "    MLX backends cannot load GGUF. Pin serve=llama_cpp on that registration." >&2 ;;
        esac ;;
    esac
  done
  # ★ 2026-10-25 — the net over EVERY launch route. local-llm-hotswap.sh carries the HARD gate
  # (it refuses before the port scan); this catches the routes that do not go through it — the
  # auto-mode launchers, the prewarm gate, and csl's own offer — at config-load time, when the
  # operator can still read it. An MLX backend can only read an MLX serialization: a foreign bundle
  # loads for tens of seconds and then dies inside strict load_weights, which reaches the session
  # as a 409 naming no cause (measured on deepseek-v4-flash-0731-coder: 53 GB, then "Received 46
  # parameters not in model"). ONE spawn for the whole roster, and the verdict is
  # bin/la-detect-backend.py's — never a second copy of the rule. A warning by design: failing the
  # load here would break every listing tool for one unlaunchable artifact, and the hard gate is
  # what actually protects a launch.
  local _fmt_dirs="" _a _d _line
  for _a in "${LA_ALIASES[@]:-}"; do
    [ -n "$_a" ] || continue
    case "${LA_SERVE[$_a]:-}" in
      rapid|vllm|mlx_lm|omlx) ;;
      *) continue ;;
    esac
    _d="$LA_MODELS_DIR/${LA_SUBDIR[$_a]:-}"
    [ -n "${LA_SUBDIR[$_a]:-}" ] && [ -d "$_d" ] && _fmt_dirs="$_fmt_dirs $_d"
  done
  if [ -n "$_fmt_dirs" ]; then
    # $_fmt_dirs is deliberately unquoted: it is a PATH LIST, and splitting it is the point.
    # shellcheck disable=SC2086
    while IFS= read -r _line; do
      [ -n "$_line" ] || continue
      echo "⚠️  local-agents: $_line" >&2
      echo "    Its weights are another runtime's format — launching it will fail after a full" >&2
      echo "    weight load, surfacing to the session as a 409 that names no cause." >&2
    done < <(python3 "$LA_ROOT/bin/la-detect-backend.py" --gate $_fmt_dirs 2>/dev/null)
  fi
  [ "$bad" = 0 ]
}

# la_serve_display <alias> -> "rapid" for a pin, "rapid (mlx→rapid)" when it came from a generic
# declaration. Used by every human-facing listing so the resolved backend is never presented as
# though the config file had named it.
la_serve_display() {
  local a="$1" d="${LA_SERVE_DECLARED[$1]:-}" r="${LA_SERVE[$1]:-}"
  case " $LA_SERVE_GENERIC " in
    *" ${d:-mlx} "*) echo "$r (${d:-mlx}->$r)"; return 0 ;;
  esac
  echo "$r"
}

# --- role bindings: role × (model, effort) — SINGLE SOURCE OF TRUTH for roles ----
# la_role <role> <alias> <effort> [mode:dispatch|session|both]
# Binds a ROLE to a specific model AT a specific effort/thinking depth. This unifies the two axes
# that define a role: the SAME weights fill different roles at different efforts (fast operator vs
# deep reasoner). BOTH the resolver (la-roles.sh) and the csl launch menu are generated from these
# bindings, so a role is never defined twice. Several bindings for one role = your A/B choice; the
# same alias at two efforts = an effort-split (e.g. operator@medium and reasoner@xhigh on one model).
#   mode: where the binding is offered — dispatch (curl only), session (interactive launch only), or
#         both (default). A dispatch-only model (no structured tool_calls) should be `dispatch`.
# This is the preferred source. If NO la_role lines are declared, bindings are auto-derived from the
# `roles` tags on la_register at each model's default effort (see la_finalize_roles) — so older
# configs keep working. The legacy `la_preset` list still feeds the csl menu as a fallback.
LA_ROLE_BINDINGS=()   # "role|alias|effort|mode" strings, in declaration order
la_role() { LA_ROLE_BINDINGS+=("$1|$2|${3:-}|${4:-both}"); }

# --- legacy selector PRESETS (fallback for the csl menu if no la_role bindings) --------------
# (label, registered alias, effort). Presets REUSE the aliased model's server — effort is a launcher
# flag, not a new model. Superseded by la_role (which drives BOTH the menu and the resolver); kept
# working for back-compat. If neither la_role nor la_preset is set, csl lists one entry per model.
LA_PRESET_LABEL=(); LA_PRESET_ALIAS=(); LA_PRESET_EFFORT=()
la_preset() { LA_PRESET_LABEL+=("$1"); LA_PRESET_ALIAS+=("$2"); LA_PRESET_EFFORT+=("$3"); }

# Load derived catalogue (model-catalogue-derived.psv) if present.
# This provides context/autocompaction defaults for registered models.
la_load_derived_catalogue() {
  local derived_psv="$LA_CONFIG_DIR/model-catalogue-derived.psv"
  [ -f "$derived_psv" ] || return 0  # Optional - not an error if missing

  # Parse PSV: folder|entry_type|session_model|catalogue_action|context|autocompact|ext_context|ext_autocompact|alias_target|target_model|model_family|notes
  while IFS='|' read -r folder entry_type session_model catalogue_action ctx ac ext_ctx ext_ac alias_target target_model model_family notes; do
    # Skip comments and empty lines
    [[ "$folder" =~ ^#.*$ ]] && continue
    [[ -z "$folder" ]] && continue
    [[ "$folder" == "folder" ]] && continue  # Skip header

    # Only populate for standalone models that are session-eligible
    if [ "$session_model" = "true" ] && [ -n "$ctx" ]; then
      LA_CATALOGUE_CONTEXT["$folder"]="$ctx"
      [ -n "$ac" ] && LA_CATALOGUE_AUTOCOMPACT["$folder"]="$ac"
      [ -n "$ext_ctx" ] && LA_CATALOGUE_EXTENDED_CONTEXT["$folder"]="$ext_ctx"
      [ -n "$ext_ac" ] && LA_CATALOGUE_EXTENDED_AUTOCOMPACT["$folder"]="$ext_ac"
      LA_CATALOGUE_ENTRY_TYPE["$folder"]="$entry_type"
    fi
  done < "$derived_psv"
}

# Auto-scan for models on disk that may not be in any catalogue.
# Filters for text-capable models that can drive a Claude Code session.
# Excludes: TTS, image generation (Flux, Stable Diffusion), depth estimation, drafters, processors.
la_auto_scan_models() {
  local models_dir="${LA_MODELS_DIR:-$HOME/.models}"
  [ -d "$models_dir" ] || return 0

  # Known exclusion patterns (case-insensitive folder name matching)
  # Use word-boundary-aware patterns; escape regex metacharacters
  # Note: "mtp" (Multi-Token Prediction) is deliberately NOT excluded: an MTP build such as
  # Qwen3.8-27B-MTP-4bit is what lets Qwen 3.8 launch with speculative decoding, which is much faster.
  local exclude_patterns=(
    "tts" "chatterbox" "kokoro" "qwen3-tts" "qwen-tts"
    "flux" "stable.diffusion" "sdxl" "sd."
    "depth" "depthart"
    "drafter" "speculative"
    "processor" "mmproj" "vision" "clip" "vae"
    "ds_store"
  )

  # Build grep pattern for exclusions - escape special chars. Escaping is pure parameter
  # expansion: one sed spawn per pattern cost ~18 spawns per scan (measured 2026-11-01,
  # csl --inventory ~22s wall of which most was per-dir/per-pattern subprocess latency).
  local exclude_regex
  local escaped_patterns=() p esc bs="\\"
  for p in "${exclude_patterns[@]}"; do
    esc=$p
    esc=${esc//"$bs"/"$bs$bs"}; esc=${esc//'['/'\['}; esc=${esc//']'/'\]'}
    esc=${esc//'.'/'\.'}; esc=${esc//'*'/'\*'}; esc=${esc//'+'/'\+'}; esc=${esc//'?'/'\?'}
    esc=${esc//'^'/'\^'}; esc=${esc//'$'/'\$'}; esc=${esc//'{'/'\{'}; esc=${esc//'}'/'\}'}
    esc=${esc//'('/'\('}; esc=${esc//')'/'\)'}; esc=${esc//'|'/'\|'}
    escaped_patterns+=("$esc")
  done
  exclude_regex=$(IFS='|'; echo "${escaped_patterns[*]}") || true

  # Candidates in ONE pass: top-level dirs (hidden pruned) holding a config.json, a
  # model.safetensors, or a *.gguf — checked with builtins and a glob, not per-dir spawns
  # (the old -exec find per dir was one subprocess per candidate).
  local candidates dir name
  candidates=$(find -L "$models_dir" -mindepth 1 -maxdepth 1 -type d \
      \( -name "*.DS_Store" -o -name ".*" \) -prune -o -print 2>/dev/null |
    while read -r dir; do
      name=${dir##*/}
      if [ -e "$dir/config.json" ] || [ -e "$dir/model.safetensors" ]; then
        printf '%s\n' "$name"
        continue
      fi
      set -- "$dir"/*.gguf
      [ -e "$1" ] && printf '%s\n' "$name"
    done | grep -viE "$exclude_regex")
  [ -n "$candidates" ] || return 0

  # Same weight rule as la_on_disk, answered for EVERY dir in ONE find (was: one find per
  # candidate): a model dir has some file at most two levels below it larger than 1M — a
  # config.json-only shell (an aborted download) is NOT a model. The top-level dir name is
  # recovered from the path in awk; -L stays REQUIRED (symlink farms are legitimate models).
  local weighted wlist
  weighted=$(find -L "$models_dir" -mindepth 2 -maxdepth 3 -type f -size +1M -print 2>/dev/null |
    awk -v md="$models_dir/" '{ if (index($0, md) == 1) { p = substr($0, length(md) + 1); sub(/\/.*/, "", p); print p } }' |
    sort -u)
  wlist="|$(printf '%s\n' "$weighted" | tr '\n' '|')|"

  while IFS= read -r name; do
    [ -n "$name" ] || continue
    case "$wlist" in *"|$name|"*) printf '%s\n' "$name" ;; esac
  done <<< "$candidates"
}

# Get effective context for an alias using the precedence hierarchy:
# 1. Explicit per-session override (LA_SESSION_AUTO_COMPACT)
# 2. Explicit per-model local override (config.local.sh could add LA_MODEL_CONTEXT_OVERRIDE)
# 3. Selected catalogue context mode (extended vs native)
# 4. Catalogue default (from derived PSV)
# 5. LA_MAX_MODEL_LEN fallback
la_get_effective_context() {
  local alias="$1"
  local use_extended="${2:-false}"  # true to use extended context if available

  local subdir="${LA_SUBDIR[$alias]:-}"
  [ -n "$subdir" ] || return 1

  # 1. Check per-session override
  local session_override="${LA_SESSION_AUTO_COMPACT[$alias]:-}"
  if [ -n "$session_override" ] && [ "$session_override" != "auto" ]; then
    # Convert autocompaction back to effective context (approximate)
    # autocompaction of N*100K means effective context is at least N*100K
    local ac_val
    ac_val=$(echo "$session_override" | sed 's/[kK]/*1000/;s/[mM]/*1000000/' | bc 2>/dev/null || echo "$session_override")
    if [ "$ac_val" -ge 100000 ]; then
      echo "$ac_val"
      return 0
    fi
  fi

  # 2. Check per-model local override (could be added to config.local.sh)
  local model_override="${LA_MODEL_CONTEXT_OVERRIDE[$alias]:-}"
  if [ -n "$model_override" ]; then
    echo "$model_override"
    return 0
  fi

  # 3-4. Catalogue context (extended or native)
  if [ "$use_extended" = "true" ] && [ -n "${LA_CATALOGUE_EXTENDED_CONTEXT[$subdir]:-}" ]; then
    echo "${LA_CATALOGUE_EXTENDED_CONTEXT[$subdir]}"
    return 0
  fi
  if [ -n "${LA_CATALOGUE_CONTEXT[$subdir]:-}" ]; then
    echo "${LA_CATALOGUE_CONTEXT[$subdir]}"
    return 0
  fi

  # 5. Fallback to LA_MAX_MODEL_LEN
  if [ "${LA_MAX_MODEL_LEN:-0}" -ge 100000 ]; then
    echo "$LA_MAX_MODEL_LEN"
    return 0
  fi

  return 1
}

# Get autocompaction for an alias using the same precedence
la_get_autocompaction() {
  local alias="$1"
  local use_extended="${2:-false}"

  local subdir="${LA_SUBDIR[$alias]:-}"
  [ -n "$subdir" ] || return 1

  # 1. Per-session override
  local session_override="${LA_SESSION_AUTO_COMPACT[$alias]:-}"
  if [ -n "$session_override" ] && [ "$session_override" != "auto" ]; then
    echo "$session_override"
    return 0
  fi

  # 2. Per-model override
  local model_override="${LA_MODEL_AUTOCOMPACT_OVERRIDE[$alias]:-}"
  if [ -n "$model_override" ]; then
    echo "$model_override"
    return 0
  fi

  # 3-4. Catalogue autocompaction
  if [ "$use_extended" = "true" ] && [ -n "${LA_CATALOGUE_EXTENDED_AUTOCOMPACT[$subdir]:-}" ]; then
    echo "${LA_CATALOGUE_EXTENDED_AUTOCOMPACT[$subdir]}"
    return 0
  fi
  if [ -n "${LA_CATALOGUE_AUTOCOMPACT[$subdir]:-}" ]; then
    echo "${LA_CATALOGUE_AUTOCOMPACT[$subdir]}"
    return 0
  fi

  # 5. Derive from effective context
  local effective
  effective=$(la_get_effective_context "$alias" "$use_extended")
  if [ -n "$effective" ] && [ "$effective" -ge 100000 ]; then
    local floor
    floor=$(( (effective / 100000) * 100000 ))
    [ "$floor" -gt 1000000 ] && floor=1000000
    echo "$floor"
    return 0
  fi

  return 1
}

# Load the LIVE config.local.sh (see the LA_LIVE_CONFIG_DIR resolution above) if it exists,
# else config.example.sh (shipped defaults) from the code tree.
# Backend-binary overrides that an operator may set in the ENVIRONMENT. Sourcing config.local.sh
# runs its plain `LA_RAPID_BIN=…` line, which used to overwrite the environment — so the one
# emergency escape hatch did nothing (measured 2026-10-30). la_load_config snapshots these before
# sourcing and restores them after; a set-but-broken value aborts naming it. LA_MOESPRESSO_BIN is
# deliberately absent: it is EXPORTED with a resolved value and its set-but-empty form means "no
# MoEspresso" (la_discover_moespresso_bin), so it keeps its own semantics.
LA_BIN_ENV_OVERRIDES="LA_RAPID_BIN LA_RAPID_AUTO_BIN LA_OMLX_BIN LA_CUDA_BIN LA_LLAMA_SERVER LA_EXL2_BIN LA_SGLANG_BIN LA_EXTENSA_BIN"

la_load_config() {
  # Bash 4+ guard (waypoint config-lib-sh-requires-bash-4): the registry uses associative
  # arrays (declare -A above), a HARD syntax error under macOS /bin/bash 3.2 — the failure
  # used to be cryptic ("declare: -A: invalid option" + an arithmetic error in la_register).
  # Scoped HERE (not at file top) so bash-3.2 callers of the non-registry helpers
  # (la_backend_roots, la_discover_rapid_bin, … — the shell test suites run under 3.2)
  # keep working; only loading the model registry requires bash 4+.
  if (( BASH_VERSINFO[0] < 4 )); then
    echo "config-lib: la_load_config requires bash 4+ (associative-array model registry); this is bash ${BASH_VERSINFO[0]}.${BASH_VERSINFO[1]} — run under a modern bash (e.g. /opt/homebrew/bin/bash); the launchers relaunch themselves" >&2
    return 1
  fi
  local _la_n _la_v _la_i=0 _la_snap=() _la_r
  for _la_n in $LA_BIN_ENV_OVERRIDES; do
    eval "_la_snap[$_la_i]=\"\${$_la_n-}\""; _la_i=$((_la_i + 1))
  done
  if [ -f "$LA_LIVE_CONFIG_DIR/config.local.sh" ]; then
    # shellcheck source=/dev/null
    . "$LA_LIVE_CONFIG_DIR/config.local.sh"
    LA_CONFIG_SOURCE="$LA_LIVE_CONFIG_DIR/config.local.sh"
    LA_FALLBACK_CONFIG=0
  elif [ -f "$LA_CONFIG_DIR/config.example.sh" ]; then
    # shellcheck source=/dev/null
    . "$LA_CONFIG_DIR/config.example.sh"
    LA_CONFIG_SOURCE="config.example.sh (defaults — copy to config.local.sh and edit)"
    # Structured predicate for callers (e.g. csl's home screen) that need to show a
    # fallback notice without parsing the human-facing LA_CONFIG_SOURCE string.
    LA_FALLBACK_CONFIG=1
  else
    echo "❌ local-agents: no config found in $LA_LIVE_CONFIG_DIR (code tree: $LA_CONFIG_DIR)" >&2
    return 1
  fi
  _la_i=0
  for _la_n in $LA_BIN_ENV_OVERRIDES; do
    _la_v="${_la_snap[$_la_i]:-}"; _la_i=$((_la_i + 1))
    [ -n "$_la_v" ] || continue
    if ! la_backend_bin_health "$_la_v"; then
      echo "❌ $_la_n is set in the environment to $_la_v, but it cannot run. Unset it or point it at a working binary." >&2
      return 1
    fi
    eval "$_la_n=\"\$_la_v\""
  done
  # Machine defaults (only set if the config file didn't).
  : "${LA_MODELS_DIR:=$HOME/.models}"
  : "${LA_VENV:=$HOME/.local-llm/bin}"
  # 0.87.3: the mlx-vlm lane's venv pin — EMPTY until a promote (manage-backend.py --backend
  # mlx-vlm promote <version>); the hotswap branch refuses loudly naming that remedy.
  : "${LA_MLX_VLM_VENV:=}"
  # 0.58.0: same moved-venv rescue for a vllm-mlx LA_VENV pin (binary: $LA_VENV/vllm-mlx).
  if ! [ -x "$LA_VENV/vllm-mlx" ] &&
       _la_r="$(la_relocated_pin "$LA_VENV/vllm-mlx")"; then
    echo "⚠️  LA_VENV points at a moved venv; using the same version at $(dirname "$_la_r"). Fix: $(la_backend_repair_hint "$_la_r")" >&2
    LA_VENV="$(dirname "$_la_r")"
  fi
  # Rapid-MLX is the DEFAULT MLX backend (see the backend-vocabulary block above). Set this to
  # `vllm` to send every generic registration back to the incumbent in one line.
  : "${LA_DEFAULT_MLX_BACKEND:=rapid}"
  # Rapid-MLX executable. An explicit LA_RAPID_BIN in config.local.sh always wins — pin it when
  # you need a KNOWN version (A/B against measured evidence, or a rollback). Left unset, it is
  # DISCOVERED in this order, so an ordinary `brew upgrade` keeps the backend current without
  # editing config, and a machine with no brew formula still finds its isolated venv:
  #   1. /opt/homebrew/bin/rapid-mlx      the maintained install (homebrew-core, bottled)
  #   2. whatever `rapid-mlx` is on PATH  a pipx/uv/user install
  #   3. the newest ~/.venvs/rapid-mlx-*  the pinned-venv layout this stack started on
  # Discovery is by EXISTENCE, never by version string: a path that isn't executable is skipped
  # rather than reported as the answer, and hotswap refuses to launch if none resolved.
  if [ -z "${LA_RAPID_BIN:-}" ]; then
    LA_RAPID_BIN="$(la_discover_rapid_bin)"
  fi
  # 0.58.0: a config pin may point at a venv that MOVED between ~/.venvs and the XDG
  # root. The same version under the other root keeps the lane running — with a loud
  # warning naming the real fix, because the lane is never gated to force the hand.
  if [ -n "${LA_RAPID_BIN:-}" ] && ! [ -x "$LA_RAPID_BIN" ] &&
       _la_r="$(la_relocated_pin "$LA_RAPID_BIN")"; then
    echo "⚠️  LA_RAPID_BIN points at a moved venv; using the same version at $_la_r. Fix: $(la_backend_repair_hint "$_la_r")" >&2
    LA_RAPID_BIN="$_la_r"
  fi
  # CUDA backends (0.49.0 Task 14): an explicit pin in the live config / env always wins
  # (LA_CUDA_BIN, LA_LLAMA_SERVER, LA_EXL2_BIN, LA_SGLANG_BIN); otherwise the newest HEALTHY
  # versioned venv is discovered. exl2/sglang pin the venv's bin/python; the launchers add the
  # `-m tabbyapi` / `-m sglang.launch_server` module part themselves.
  if [ -z "${LA_CUDA_BIN:-}" ]; then
    LA_CUDA_BIN="$(la_discover_cuda_bin cuda-vllm vllm)"
  fi
  if [ -z "${LA_EXL2_BIN:-}" ]; then
    LA_EXL2_BIN="$(la_discover_cuda_bin cuda-exllamav2 python)"
  fi
  if [ -z "${LA_SGLANG_BIN:-}" ]; then
    LA_SGLANG_BIN="$(la_discover_cuda_bin cuda-sglang python)"
  fi
  if [ -z "${LA_EXTENSA_BIN:-}" ]; then
    LA_EXTENSA_BIN="$(la_discover_cuda_bin cuda-extensa extensa)"
  fi
  # oMLX executable for serve=omlx (one install: the Homebrew tap). LA_OMLX_BIN wins when set.
  if [ -z "${LA_OMLX_BIN:-}" ]; then
    if [ -x /opt/homebrew/bin/omlx ]; then LA_OMLX_BIN=/opt/homebrew/bin/omlx
    else LA_OMLX_BIN="$(command -v omlx 2>/dev/null || true)"; fi
  fi
  # MoEspresso (the 3.x line) — resolves by keg path, see la_discover_moespresso_bin above.
  # Discover only when UNSET: a set-but-empty override means "no MoEspresso here", and discovery
  # must not quietly replace it with whatever this machine happens to have installed.
  if [ -z "${LA_MOESPRESSO_BIN+set}" ]; then
    LA_MOESPRESSO_BIN="$(la_discover_moespresso_bin)"
  fi
  export LA_MOESPRESSO_BIN="${LA_MOESPRESSO_BIN:-}"
  # oMLX session server knobs (serve=omlx). The paged SSD cache persists prefixes across restarts;
  # it is PER ALIAS under ~/.cache so a session model never shares the Auto Mode classifier's cache.
  : "${LA_OMLX_SESSION_CACHE_MAX_SIZE:=40GB}"
  : "${LA_OMLX_SESSION_HOT_CACHE_GB:=4}"
  : "${LA_OMLX_SESSION_MEMORY_GUARD:=balanced}"
  : "${LA_OMLX_SESSION_MAX_CONCURRENT_REQUESTS:=2}"
  : "${LA_PORT_START:=8000}"
  : "${LA_PORT_MAX:=8010}"
  : "${LA_MAX_OUTPUT_TOKENS:=8192}"
  : "${LA_MEMORY_BUDGET_GB:=96}"
  : "${LA_ADMISSION:=wait}"
  : "${LA_MAX_MODEL_LEN:=32768}"
  # Claude Code's API_TIMEOUT_MS defaults to 600000 (10 min) — too strict for a slow local model on a
  # heavy prompt (big prefill × many tools can exceed it, then retry-loop into a "Request timed out").
  # Give local sessions generous headroom. (Max is 2147483647; stay well under.)
  # Raised 30min -> 60min (2026-08-17). The old value predates knowing the real arithmetic: at the
  # ~0.9 tok/s measured on this stack, LA_MAX_OUTPUT_TOKENS=8192 is ~2.5 HOURS of generation, so any
  # cap short of that can still truncate a maximal turn. 60 min covers ~3,200 output tokens, which
  # comfortably fits real turns while remaining a backstop against a genuinely stuck request. If you
  # want a cap that can never truncate, set 10800000 (3h) — client-side disconnect detection, not this
  # timeout, is what normally retires an abandoned request.
  : "${LA_API_TIMEOUT_MS:=3600000}"   # 60 min per request for local sessions
  # Exclude configured MCP servers from local interactive sessions (--strict-mcp-config).
  # MCP tool DEFINITIONS are the single largest slice of a local session's prompt, and the local
  # model must prefill them. Measured on this stack (2026-08-17, `claude -p` payload intercepted):
  #
  #   default   99 tool defs  173,558 chars (~46.9k tok)  ← 68% of a 254k-char request
  #   strict    28 tool defs   88,585 chars (~23.9k tok)  ← 71 fewer tools, ~23k tok saved (-33%)
  #
  # A 27B local model prefills that on every cache miss (fresh session, or any prefix change), so the
  # default is ON: local sessions run lean. Set LA_STRICT_MCP=false in your config to keep MCP tools
  # available to local sessions at that prefill cost. The launcher always PRINTS which mode it used,
  # so a missing MCP tool is explainable rather than mysteriously absent.
  : "${LA_STRICT_MCP:=true}"
  # Built-in tools withheld from local interactive sessions, via --disallowedTools. Unlike
  # --allowedTools (which only filters what may RUN and leaves every definition in the prompt),
  # --disallowedTools removes the definition from the payload — measured: 22 names dropped the
  # request from 254,045 to 82,206 chars (~68.7k -> ~22.2k tok, -68%). Each name below is either
  # unusable in a local session or contrary to how this stack works:
  #   SendMessage/ListAgents                 cross-session messaging; meaningless for a local engine
  #   DesignSync/Artifact                    claude.ai-account-coupled; a local session has no auth
  #   Cron{Create,List,Delete}               session-only schedulers; durable scheduling is launchd
  #   Enter/ExitWorktree                     isolation is driven by the supervising session, not from
  #                                          inside the local one
  #   Monitor/ScheduleWakeup                 watch/loop orchestration; heavy defs, Bash covers it
  #   ReportFindings                         host-UI plumbing for cloud code review
  # Agent and Workflow are NOT here since 0.27.0: a subagent of a local session runs on the same local
  # server (Rapid answers every model name under its spoof id), so parallel subagents and ultracode
  # work — capped to the server's slots by LA_SUBAGENT_MAX_CONCURRENT. They cost ~6k prefill tokens
  # per turn (Workflow ALONE is 21,865 chars); add them back to LA_DENY_TOOLS for the leanest prompt.
  # Set empty to withhold nothing. AskUserQuestion is deliberately NOT here: a local session must ask.
  : "${LA_DENY_TOOLS:=DesignSync,Artifact,SendMessage,ListAgents,Monitor,ScheduleWakeup,CronCreate,CronList,CronDelete,EnterWorktree,ExitWorktree,ReportFindings}"
  # Optional: path to a JSON file declaring the ONLY MCP servers a local session should load. Composes
  # with LA_STRICT_MCP=true (which otherwise loads none), so you can keep one cheap server whose tools
  # you actually want without paying for the whole configured set. Empty = load none.
  : "${LA_MCP_CONFIG:=}"
  # Server-side per-request cap passed to `vllm-mlx serve --timeout` (seconds). Its default is 300,
  # which a local model at ~0.9 tok/s exceeds on ordinary turns — the server then kills the stream and
  # the client retries the whole turn, so 300s of work is discarded before the attempt that succeeds.
  # Derived from LA_API_TIMEOUT_MS so the server and client caps stay in step by default.
  : "${LA_SERVER_TIMEOUT_S:=$(( LA_API_TIMEOUT_MS / 1000 ))}"
  # Rapid agent profile. These affect only registrations with serve=rapid.
  # They are explicit so baseline/off experiments can override them per launch.
  : "${LA_RAPID_CACHE_MEMORY_MB:=2048}"
  : "${LA_RAPID_HYBRID_CACHE_ENTRIES:=2}"
  : "${LA_RAPID_PIN_SYSTEM_PROMPT:=true}"
  : "${LA_RAPID_RELOCATE_MID_SYSTEM:=true}"
  : "${LA_RAPID_PFLASH:=off}"
  # --- CONCURRENCY: deliberately ONE sequence, and that is not a placeholder ---------------
  # Rapid DOES have a real continuous-batching scheduler (--max-num-seqs, its own default 256), so
  # unlike vllm-mlx's single-slot SimpleEngine it is *capable* of serving an interactive session and
  # a cloud dispatch at once. This stack still runs it at 1, because the binding constraint here is
  # Metal memory, not the scheduler:
  #
  #   measured on Qwen3.8 27B 4-bit / 128 GB: Metal high-water 37.9 GB at 32,214 prompt tokens but
  #   99.9 GB at 103,020 — against a 103.9 GB allocation limit. ~0.6-0.8 GB of KV per 1,000 tokens.
  #   Seven SIGABRTs in ~22h of long-context use. Reducing --cache-memory-mb does NOT move the wall.
  #
  # So ONE long-context Claude Code session already sits near the ceiling. Every additional
  # in-flight sequence carries its own KV working set, so raising this multiplies the thing that is
  # already saturating — the likely result is more aborts, i.e. crashing a live session. These were
  # hardcoded 1/2 before 0.13.1; they are knobs now so the value is DISCOVERABLE and testable, not
  # because it should casually be raised.
  #
  # Effect today: max_concurrent_requests=2 means one request runs and one queues; a third gets HTTP
  # 503 + Retry-After. A dispatch sent to a busy session's server therefore WAITS for the turn.
  # 2 = needed for the auto-mode classifier (2nd concurrent sequence on the same weights).
  # The classifier prompt is tiny (tool-calls + policy), so memory overhead is dominated by the
  # 2nd sequence's KV cache, which fits within the Metal cap on 128GB machines for 4-bit models.
  # ⚠️ Raising this further (beyond 2) is gated on the Metal-ceiling work (waypoint
  # rapid-cache-profiles-the), NOT on taste. To run a session AND a dispatch concurrently on the
  # same model, a SECOND server instance on another port is still the supported path — 27B 4-bit
  # weights are ~16 GB, so two instances fit where two long contexts do not.
  : "${LA_RAPID_MAX_NUM_SEQS:=3}"
  : "${LA_RAPID_MAX_CONCURRENT_REQUESTS:=3}"

  # Opt-in Rapid Auto Mode qualification runtime. It remains unwired from the
  # default launcher until a real Claude Code smoke test passes. One engine
  # accepts claude-opus-5 as its served name and claude-sonnet-5 as a retained
  # local model-path identity — that dual-identity route is proven. The default
  # model below resolves through bin/local-classifier-default.sh: granite-4.2-30b
  # (the qualified classifier, 2026-10-13 campaign) first, then the campaign-
  # tested latency tier. Cache and fixtures are isolated from generic Rapid
  # sessions and from oMLX.
  # The classifier follows the machine's ONE Rapid pin (LA_RAPID_BIN from the live config),
  # else the newest healthy install — no version is shipped here (0.49.0).
  : "${LA_RAPID_AUTO_BIN:=${LA_RAPID_BIN:-$(la_discover_rapid_bin)}}"
  : "${LA_RAPID_AUTO_MODEL_DIR:=$("$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)/bin/local-classifier-default.sh" --dir-only 2>/dev/null || echo "$LA_MODELS_DIR/granite-4.2-30b-q4-mlx")}"
  : "${LA_RAPID_AUTO_CLASSIFIER_MODEL_ID:=claude-sonnet-5}"
  : "${LA_RAPID_AUTO_PORT:=8002}"
  : "${LA_RAPID_AUTO_CACHE_ROOT:=$HOME/.cache/local-agents/rapid-auto}"
  : "${LA_RAPID_AUTO_PREWARM_FIXTURE_ROOT:=$HOME/.cache/local-agents/rapid-auto-fixtures}"
  : "${LA_RAPID_AUTO_CACHE_MEMORY_MB:=16384}"
  : "${LA_RAPID_AUTO_HYBRID_CACHE_ENTRIES:=8}"
  : "${LA_RAPID_AUTO_RESIDENT_MEMORY_LIMIT_GB:=32}"
  : "${LA_RAPID_AUTO_KEEP_RUNTIME_VIEW:=0}"
  : "${LA_RAPID_AUTO_DRY_RUN:=0}"

  # Backend-neutral Auto Mode readiness policy. Historical LA_OMLX_* names
  # remain the public compatibility surface while dedicated launchers isolate
  # their fixture and cache roots and fingerprint their backend version.
  # Exact request fixtures refresh weekly,
  # after Claude/oMLX/profile identity changes, or after a detected classifier
  # failure. Every Auto Mode launch performs a fast replay verification.
  : "${LA_OMLX_AUTO_PREWARM:=1}"
  : "${LA_OMLX_PREWARM_FIXTURE_ROOT:=$HOME/.cache/local-agents/omlx-auto-fixtures}"
  : "${LA_OMLX_PREWARM_MAX_AGE_DAYS:=7}"
  : "${LA_OMLX_PREWARM_REFRESH_EVERY:=0}"
  : "${LA_OMLX_PREWARM_CAPTURE_TIMEOUT_S:=900}"
  : "${LA_OMLX_PREWARM_COLD_TIMEOUT_S:=600}"
  : "${LA_OMLX_PREWARM_VERIFY_TIMEOUT_S:=45}"
  : "${LA_OMLX_SESSION_WARM_TIMEOUT_S:=600}"
  : "${LA_OMLX_PREWARM_MIN_PROMPT_TOKENS:=10000}"
  : "${LA_OMLX_PREWARM_MIN_CACHED_TOKENS:=8000}"
  : "${LA_OMLX_PREWARM_MIN_REUSE_PERCENT:=70}"
  : "${LA_OMLX_PREWARM_PROGRESS_INTERVAL_S:=15}"
  # Optional per-machine extras a user may want the agent prompt to know about (all optional):
  : "${LA_MEMORY_DIR:=}"          # absolute path to your auto-memory dir, if you want the agent told
  : "${LA_COUNCIL_NOTE:=}"        # optional extra line appended to the agent prompt (e.g. a council rule)
  # Load derived catalogue for context/autocompaction defaults
  la_load_derived_catalogue
  la_derive_mtp_variants
  la_finalize_roles
  # Resolve every generic `serve` value to a concrete backend. Must run AFTER the defaults above,
  # since LA_DEFAULT_MLX_BACKEND is one of them. A failure here is a config error, not a warning:
  # continuing would run models on a backend nobody chose.
  la_finalize_serve || return 1
}

# la_finalize_roles -> if the config declared NO explicit la_role bindings, derive them from the
# `roles` tags on la_register (each tagged role bound to that alias at its default effort, mode=both).
# Keeps pre-binding configs working; a no-op when explicit la_role lines exist.
la_finalize_roles() {
  [ "${#LA_ROLE_BINDINGS[@]}" -gt 0 ] && return 0
  local a rest r
  for a in "${LA_ALIASES[@]}"; do
    rest="${LA_ROLES[$a]:-}"; rest="${rest// /}"
    [ -z "$rest" ] && continue
    IFS=',' read -ra rs <<< "$rest"
    for r in "${rs[@]}"; do [ -n "$r" ] && la_role "$r" "$a" "${LA_EFFORT[$a]:-}" both; done
  done
}

# la_role_bindings_for <role> -> prints "alias|effort|mode" for each binding of <role>.
la_role_bindings_for() {
  local want="$1" b role alias effort mode
  for b in "${LA_ROLE_BINDINGS[@]}"; do
    IFS='|' read -r role alias effort mode <<< "$b"
    [ "$role" = "$want" ] && printf '%s|%s|%s\n' "$alias" "$effort" "$mode"
  done
}

# la_roles_for_alias <alias> -> comma-separated roles bound to this alias (from bindings), else "".
# Lets consumers (e.g. the installer) show a model's roles from the single binding source, so the
# `roles` tag on la_register can stay empty/legacy.
la_roles_for_alias() {
  local want="$1" b role alias _ out=""
  for b in "${LA_ROLE_BINDINGS[@]}"; do
    IFS='|' read -r role alias _ <<< "$b"
    [ "$alias" = "$want" ] || continue
    case ",$out," in *",$role,"*) ;; *) out="${out:+$out,}$role";; esac
  done
  echo "$out"
}

# la_bound_roles -> prints the distinct roles that have bindings, canonical order first then extras.
la_bound_roles() {
  local b role _ seen=" " r
  for r in $LA_CANONICAL_ROLES; do
    for b in "${LA_ROLE_BINDINGS[@]}"; do
      IFS='|' read -r role _ <<< "$b"
      [ "$role" = "$r" ] && { echo "$r"; seen="$seen$r "; break; }
    done
  done
  for b in "${LA_ROLE_BINDINGS[@]}"; do
    IFS='|' read -r role _ <<< "$b"
    case "$seen" in *" $role "*) ;; *) echo "$role"; seen="$seen$role ";; esac
  done
}

# la_lookup <alias> -> sets LA_CUR_* for the matched model, returns 1 if unknown.
la_lookup() {
  local a="$1"
  if [ -z "${LA_SUBDIR[$a]+x}" ]; then return 1; fi
  LA_CUR_ALIAS="$a"
  LA_CUR_DIR="$LA_MODELS_DIR/${LA_SUBDIR[$a]}"
  LA_CUR_SERVE="${LA_SERVE[$a]}"
  LA_CUR_TOOLP="${LA_TOOLP[$a]}"
  LA_CUR_REASONP="${LA_REASONP[$a]}"
  LA_CUR_THINK="${LA_THINK[$a]}"
  # Session thinking override (waypoint fa-thinking-toggle): the picker's remembered choice
  # beats the alias's configured value. ONE consumption point, so the launcher, hotswap, RAM
  # preflight and session identity all agree. An invalid value is ignored LOUDLY.
  case "${LA_THINKING_OVERRIDE:-}" in
    true|false) LA_CUR_THINK="$LA_THINKING_OVERRIDE" ;;
    "") ;;
    *) echo "config-lib: ignoring invalid LA_THINKING_OVERRIDE '$LA_THINKING_OVERRIDE' (use true|false)" >&2 ;;
  esac
  LA_CUR_SPOOF="${LA_SPOOF[$a]}"
  LA_CUR_EFFORT="${LA_EFFORT[$a]}"
  LA_CUR_RAPID_SPEC_CONFIG="${LA_RAPID_SPEC_CONFIG[$a]:-}"
  return 0
}

# la_resolve_target <alias-or-role> -> prints the ALIAS to act on, returns 1 if it resolves to
# nothing. This is the single naming entry point for every consumer that takes a `<alias>`
# argument, and it exists so nothing has to hardcode a model name again.
#
# WHY: a hardcoded alias goes stale SILENTLY. The shell aliases pinned qwen-3.6-* while the
# roster moved on to 3.8 and beyond, so `local-operator` kept launching successfully — just the
# wrong model, with no signal that anything was out of date. A role name is resolved against the
# bindings and against DISK at call time, so it cannot drift.
#
# Order of precedence, deliberately alias-first: a registered alias always wins, so adding role
# support can never change what an existing alias argument does (even if someone names a model
# after a role). Registration is enough for an alias — availability is the RAM preflight's and
# the load path's error to report, not a naming error. For a ROLE, only ON-DISK bindings are
# eligible: a role means "whatever currently fills this job", and a model whose weights are
# absent does not fill it. First on-disk binding wins (config order = preference order).
la_resolve_target() {
  local t="${1:-}"
  [ -n "$t" ] || return 1
  # 1. An exact registered alias resolves to itself, on disk or not.
  if [ -n "${LA_SUBDIR[$t]+x}" ]; then echo "$t"; return 0; fi
  # 2. A role resolves to its first ON-DISK binding.
  local alias effort mode
  while IFS='|' read -r alias effort mode; do
    [ -n "$alias" ] || continue
    la_on_disk "$alias" && { echo "$alias"; return 0; }
  done < <(la_role_bindings_for "$t")
  return 1
}

# la_on_disk <alias> -> 0 if the model's weights are actually present (a real weight file, not
# just a non-empty directory). This is what
# makes the roster "informed by what's actually available": a registered model isn't usable until
# its files are present, so the resolver/installer check disk, not just registration.
# For serve=api|litellm backends, no local weights are needed — they always return success.
la_on_disk() {
  local alias="$1"
  local sub="${LA_SUBDIR[$alias]:-}"
  local serve="${LA_SERVE[$alias]:-}"
  [ -n "$sub" ] || return 1
  # API and LiteLLM backends don't require local weights
  case "$serve" in
    api|litellm) return 0 ;;
  esac
  local d="$LA_MODELS_DIR/$sub"
  [ -d "$d" ] || return 1
  # Require an actual WEIGHT file, not merely a non-empty directory. A metadata-only shell (configs
  # + tokenizer, no weights) is left behind by an aborted download; it looks installed and is not,
  # and serving it fails at load time instead of here. Weights are always large, so "any file over
  # 1MB" is a format-agnostic test that costs one find with -quit.
  # -L is REQUIRED, not incidental: model-asset-override.sh builds legitimate models as SYMLINK
  # FARMS pointing at a shared snapshot, and plain -type f does not match a symlink, so without -L
  # a perfectly working override view is reported as having no weights. -L still rejects a farm
  # whose targets are gone, which is the behaviour we want.
  [ -n "$(find -L "$d" -type f -size +1024k -print -quit 2>/dev/null)" ]
}

# --- Manifest-driven context derivation (shared with csl) ---
# Load manifest for an alias, returns manifest JSON or empty string
la_load_manifest() {
  local alias="$1"
  local subdir="${LA_SUBDIR[$alias]:-}"
  [ -n "$subdir" ] || return 1
  local manifest_path="$LA_MODELS_DIR/$subdir/.local-model-manifest.json"
  [ -f "$manifest_path" ] || return 1
  cat "$manifest_path"
}

# Extract effective context from manifest (min of applicable limits)
la_manifest_effective_context() {
  local manifest_json="$1"
  # Use python for proper JSON parsing
  python3 -c '
import json, sys
try:
    doc = json.loads(sys.argv[1])
except Exception:
    sys.exit(1)

caps = doc.get("capabilities") or {}
rq = doc.get("runtime_qualification") or {}

# Collect all applicable limits
limits = []
for key in ("configured_context_tokens", "native_context_tokens", "extended_context_tokens"):
    val = caps.get(key)
    if isinstance(val, int):
        limits.append(val)

# Server context from runtime qualification
server_ctx = rq.get("server_context_tokens")
if isinstance(server_ctx, int):
    limits.append(server_ctx)

# Tested safe context
tested = rq.get("tested_safe_context_tokens")
if isinstance(tested, int):
    limits.append(tested)

if not limits:
    sys.exit(1)

eff = min(limits)
print(eff)
' "$manifest_json"
}

# Compute autocompaction from effective context
la_manifest_autocompaction() {
  local effective="$1"
  if [ -z "$effective" ] || [ "$effective" -lt 100000 ]; then
    echo ""
    return
  fi
  local floor=$(( (effective / 100000) * 100000 ))
  if [ "$floor" -gt 1000000 ]; then
    floor=1000000
  fi
  echo "$floor"
}

# Validate manifest-derived config before launch
la_validate_manifest_config() {
  local alias="$1"
  local manifest_json="$2"
  local server_ctx="$3"
  local autocompact="$4"
  local effective="$5"

  # Check 1: server context >= autocompaction
  if [ -n "$server_ctx" ] && [ -n "$autocompact" ] && [ "$server_ctx" -lt "$autocompact" ]; then
    echo "FAIL: server_context_tokens ($server_ctx) < autocompaction ($autocompact)"
    return 1
  fi

  # Check 2: autocompaction is valid 100K increment
  if [ -n "$autocompact" ]; then
    if [ "$((autocompact % 100000))" -ne 0 ] || [ "$autocompact" -lt 100000 ] || [ "$autocompact" -gt 1000000 ]; then
      echo "FAIL: autocompaction ($autocompact) must be 100K increment between 100K and 1M"
      return 1
    fi
  fi

  # Check 3: autocompaction <= effective context
  if [ -n "$autocompact" ] && [ -n "$effective" ] && [ "$autocompact" -gt "$effective" ]; then
    echo "FAIL: autocompaction ($autocompact) > effective context ($effective)"
    return 1
  fi

  # Check 4: extended mode has runtime support (manifest says extended but no server context)
  local caps_extended
  caps_extended=$(echo "$manifest_json" | python3 -c 'import json,sys; doc=json.loads(sys.stdin.read()); print(doc.get("capabilities",{}).get("extended_context_tokens") or "")')
  if [ -n "$caps_extended" ] && [ -z "$server_ctx" ]; then
    echo "WARN: extended_context_tokens declared ($caps_extended) but no server_context_tokens in runtime_qualification"
  fi

  # Check 5: non-launchable blocked
  local kind
  kind=$(echo "$manifest_json" | python3 -c 'import json,sys; doc=json.loads(sys.stdin.read()); print(doc.get("artifact",{}).get("kind") or "")')
  if [ "$kind" != "model" ] && [ "$kind" != "gguf_bundle" ]; then
    echo "FAIL: artifact kind=$kind is not session-eligible"
    return 1
  fi

  return 0
}

# la_dir_present <alias> -> 0 if the model's directory exists at all, regardless of whether it holds
# weights. The pair distinguishes three states a caller may want to report differently:
#   la_dir_present && la_on_disk    usable now
#   la_dir_present && ! la_on_disk  BROKEN: directory there, weights missing (re-fetch or unbind)
#   ! la_dir_present                simply not downloaded
la_dir_present() {
  local sub="${LA_SUBDIR[$1]:-}"
  [ -n "$sub" ] || return 1
  [ -d "$LA_MODELS_DIR/$sub" ]
}

# la_models_for_role <role> -> prints, one per line, the aliases tagged with <role> (any position
# in their comma-separated roles list). Empty output = no model fills that role.
la_models_for_role() {
  local want="$1" a r rest
  for a in "${LA_ALIASES[@]}"; do
    rest=",${LA_ROLES[$a]:-},"
    # normalize spaces so " operator, reasoner " matches
    rest="${rest// /}"
    case "$rest" in *,"$want",*) echo "$a";; esac
  done
}

# la_aliases_help -> prints the registered aliases (for usage messages).
la_aliases_help() {
  local a
  for a in "${LA_ALIASES[@]}"; do
    printf "  %-26s serve=%-18s spoof=%s effort=%s thinking=%s\n" \
      "$a" "$(la_serve_display "$a")" "${LA_SPOOF[$a]}" "${LA_EFFORT[$a]}" "${LA_THINK[$a]}"
  done
  # Retired names, listed so a stale alias in muscle memory gets a route forward instead of a
  # bare "unknown alias" — the aliases help text is exactly where someone looks after that error.
  if [ "${#LA_RETIRED[@]}" -gt 0 ]; then
    echo "  --- retired aliases ---"
    local r
    for r in "${!LA_RETIRED[@]}"; do
      printf "  %-26s %s\n" "$r" "${LA_RETIRED[$r]}"
    done
  fi
}

# Configure Claude Code's Auto Mode transcript representation for one local
# launch. The installed client reads CLAUDE_CODE_AUTO_MODE_SEGMENTED_TRANSCRIPT.
# Segmenting does not guarantee a cache hit; it gives the backend stable,
# message-aligned boundaries that a correct prefix cache can exploit.
#
# LA_AUTO_MODE_SEGMENTED_TRANSCRIPT:
#   1 (default) — enable for Auto Mode
#   0           — disable for this launch
la_configure_auto_mode_env() {
  local auto_mode="${1:-0}"

  : "${LA_AUTO_MODE_SEGMENTED_TRANSCRIPT:=${CLAUDE_CODE_AUTO_MODE_SEGMENTED_TRANSCRIPT:-1}}"

  case "$LA_AUTO_MODE_SEGMENTED_TRANSCRIPT" in
    0|1) ;;
    *)
      echo "ERROR: LA_AUTO_MODE_SEGMENTED_TRANSCRIPT must be 0 or 1" >&2
      return 2
      ;;
  esac

  if [ "$auto_mode" = "1" ]; then
    export CLAUDE_CODE_AUTO_MODE_SEGMENTED_TRANSCRIPT="$LA_AUTO_MODE_SEGMENTED_TRANSCRIPT"
  else
    unset CLAUDE_CODE_AUTO_MODE_SEGMENTED_TRANSCRIPT
  fi
}

# --- Local-server holders (bin/server_holders.py; R3, 2026-12-06) ---------------------------------
# A full-session launcher holds its server as kind `session` (hotswap registers it when the caller
# exports FA_HOLDER_KIND=session FA_HOLDER_OWNER_PID=$$) and releases it on exit; the server then
# stops (after a short settle, detached) only if nothing else holds it and no session is attached.
la_holder_id() {  # la_holder_id "$HOTSWAP_OUTPUT" — the HOLDER_ID hotswap printed, or empty
    printf '%s\n' "$1" | sed -n 's/^HOLDER_ID=//p' | head -1
}
la_hold_release() {  # la_hold_release PORT HOLDER_ID — never fails, never blocks the exit
    [ -n "${1:-}" ] && [ -n "${2:-}" ] || return 0
    python3 "${LAUNCH_DIR:-$LA_ROOT/bin}/server_holders.py" release "$1" "$2" --stop >/dev/null 2>&1 || true
}
