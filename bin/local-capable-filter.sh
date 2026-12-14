#!/usr/bin/env bash
# requires: bash>=4 (door: bin/fa-door) — launcher-store internals: run through the door, which re-execs under a modern bash or prints one reason
# local-capable-filter.sh — classify remote roster rows by whether they could reasonably run
# locally on THIS device (unified RAM on macOS/Linux, VRAM on CUDA — derived by
# estimate-model-footprint.py from sysctl/nvidia-smi, never a hardcoded machine size).
#
# Usage:
#   local-capable-filter.sh --parse <policy.psv> [--roster <roster-file-or-->]
#     Reads the policy file and pipe-separated roster lines, prints a JSON report.
#   local-capable-filter.sh --report <policy.psv> [--roster <roster-file-or-->]
#     Prints a human-readable hidden-model report grouped by provider.
#   local-capable-filter.sh --help
#
# Policy file format (PSV, comments and blank lines allowed):
#   provider|remote_model_id|classification|local_artifact|runtime|estimated_size_gb|reason
#
#   classification must be one of:
#     local-capable | potentially-local-capable | remote-preferred | unknown
#   Rows with an unrecognized classification are treated as unknown (visible).
#   Duplicate (provider, remote_model_id) keys are rejected deterministically.
#   Missing/unknown classifications remain visible (fail-open).
#
# Roster input: one pipe-separated row per line:
#   alias|provider|model_id|display|tier|notes
#
# Exit:
#   0 — success
#   1 — malformed policy (prints filename:line diagnostics on stderr)
#   2 — usage error
set -uo pipefail

usage() {
  cat <<'EOF'
local-capable-filter.sh — local-capable filter for the remote roster.

Usage:
  local-capable-filter.sh --parse  <policy.psv> [--roster <file|->]   # JSON report
  local-capable-filter.sh --report <policy.psv> [--roster <file|->]   # human-readable report
  local-capable-filter.sh --help

Policy file format (PSV, comments/# and blank lines are skipped):
  provider|remote_model_id|classification|local_artifact|runtime|estimated_size_gb|reason

Roster input: pipe-separated lines from a file, or '-' to read stdin.
  alias|provider|model_id|display|tier|notes

Classifications:
  local-capable              — hidden by default in the remote picker
  potentially-local-capable  — visible, but marked: the footprint estimate lands near the
                               memory ceiling, so it needs real evidence before it is hidden
  remote-preferred           — visible
  unknown                    — visible (fail-open: uncertainty must never silently hide)

Exit codes:
  0 success
  1 malformed policy (filename:line diagnostics on stderr)
  2 usage error
EOF
}

die() { printf '%s\n' "$*" >&2; exit 2; }

[[ $# -ge 1 ]] || usage

MODE=""
POLICY_FILE=""
ROSTER_SOURCE=""
ROSTER_TMP=""

while [[ $# -gt 0 ]]; do
  case "$1" in
    --help|-h) usage; exit 0 ;;
    --parse|--report) MODE="$1"; MODE="${MODE#--}"; shift ;;
    --roster)
      [[ $# -ge 2 ]] || { echo "local-capable-filter: --roster requires a path or '-'" >&2; exit 2; }
      ROSTER_SOURCE="$2"; shift 2 ;;
    -)
      # Stdin sentinel for roster input.
      ROSTER_SOURCE="-"; shift ;;
    -*) die "unknown option: $1" ;;
    *)
      # Positional: first non-option arg is the policy file; second is optional roster file.
      if [[ -z "$POLICY_FILE" ]]; then
        POLICY_FILE="$1"
      elif [[ -z "$ROSTER_SOURCE" ]]; then
        ROSTER_SOURCE="$1"
      else
        die "unexpected extra argument: $1"
      fi
      shift ;;
  esac
done

[[ "$MODE" == "parse" || "$MODE" == "report" ]] || { echo "local-capable-filter: must specify --parse or --report" >&2; exit 2; }
[[ -n "$POLICY_FILE" ]] || { echo "local-capable-filter: --parse/--report requires a policy file" >&2; exit 2; }

if [[ -z "$ROSTER_SOURCE" ]]; then
  if [[ -t 0 ]]; then
    echo "local-capable-filter: roster input is required (pass --roster <file|->, or pipe via stdin)" >&2
    exit 2
  else
    ROSTER_TMP="$(mktemp)"
    cat > "$ROSTER_TMP"
    ROSTER_SOURCE="$ROSTER_TMP"
  fi
fi

# ---- policy parser ----------------------------------------------------------
declare -A POLICY_CLASSIFICATION POLICY_REASON POLICY_SEEN
_parse_policy() {
  local file="$1" lineno=0 provider="" model_id="" classification="" reason="" row
  while IFS= read -r row || [[ -n "$row" ]]; do
    lineno=$((lineno + 1))
    # Strip leading whitespace; skip blanks and comments.
    row="${row#"${row%%[![:space:]]*}"}"
    [[ -z "$row" || "$row" == \#* ]] && continue
    # Split on '|'. We only need fields 1,2,3,7 — the rest we ignore.
    local f1 f2 f3 f4 f5 f6 f7
    # shellcheck disable=SC2034  # f4-f6 intentionally unused, see comment above
    IFS='|' read -r f1 f2 f3 f4 f5 f6 f7 <<< "$row"
    provider="${f1:-}"; provider="${provider#"${provider%%[![:space:]]*}"}"; provider="${provider%"${provider##*[![:space:]]}"}"
    model_id="${f2:-}"; model_id="${model_id#"${model_id%%[![:space:]]*}"}"; model_id="${model_id%"${model_id##*[![:space:]]}"}"
    classification="${f3:-}"; classification="${classification#"${classification%%[![:space:]]*}"}"; classification="${classification%"${classification##*[![:space:]]}"}"
    reason="${f7:-}"; reason="${reason#"${reason%%[![:space:]]*}"}"; reason="${reason%"${reason##*[![:space:]]}"}"
    [[ -n "$provider" && -n "$model_id" && -n "$classification" ]] \
      || { echo "$file:$lineno: malformed row (need at least provider|model_id|classification): $row" >&2; return 1; }
    case "$classification" in
      local-capable|potentially-local-capable|remote-preferred|unknown) ;;
      *)
        echo "$file:$lineno: unrecognized classification '$classification'; must be local-capable|potentially-local-capable|remote-preferred|unknown" >&2
        return 1
        ;;
    esac
    local key="${provider}|${model_id}"
    [[ -z "${POLICY_SEEN[$key]+x}" ]] || {
      echo "$file:$lineno: duplicate key '$key' (first seen at line ${POLICY_SEEN[$key]})" >&2
      return 1
    }
    POLICY_SEEN[$key]="$lineno"
    POLICY_CLASSIFICATION[$key]="$classification"
    POLICY_REASON[$key]="${reason:-}"
  done < "$file"
  return 0
}
_parse_policy "$POLICY_FILE" || exit 1

# ---- join against roster ----------------------------------------------------
HIDDEN_COUNT=0
VISIBLE_COUNT=0

# _emit_json <alias> <provider> <model_id> <display> <tier>
# Prints one JSON object on stdout and updates VISIBLE_COUNT/HIDDEN_COUNT.
_emit_json() {
  local alias="$1" prov="$2" mid="$3" disp="$4" tier="$5"
  local key="${prov}|${mid}"
  local classification="${POLICY_CLASSIFICATION[$key]:-}"
  local reason="${POLICY_REASON[$key]:-}"
  local visible="true"
  if [[ "$classification" == "local-capable" ]]; then
    visible="false"
    HIDDEN_COUNT=$((HIDDEN_COUNT + 1))
  else
    VISIBLE_COUNT=$((VISIBLE_COUNT + 1))
  fi
  # One TAB-separated record per row; _json_rows turns the whole batch into JSON in ONE python
  # call. (A python process per row cost ~1.6 s on every remote-session.sh start.) Fields never
  # contain TAB or newline: they come from '|'-split, line-based files.
  printf '%s\t%s\t%s\t%s\t%s\t%s\t%s\t%s\n' "$alias" "$prov" "$mid" "$disp" "$tier" "$visible" "$classification" "$reason"
}

# _json_rows: TAB records on stdin -> the same one-JSON-object-per-line output as before.
# ACQUISITION EVIDENCE (0.29.0; promised in 0.16.0). A remote model with NO policy classification that
# EXACTLY matches a row of the acquisition catalogues (bin/acquisition_catalog.py: normalised id
# equality, never fuzzy) is marked potentially-local-capable with the row's measured size as the
# reason -- visible, never hidden: an acquisition row says the weights CAN be fetched, not that they
# are on disk and qualified. A malformed or missing catalogue changes nothing (fail-open).
# LA_LC_ACQUISITION_EVIDENCE=0 turns it off.
_json_rows() {
  LC_BIN="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)" python3 -c '
import json, os, sys
rows_acq = []
if os.environ.get("LA_LC_ACQUISITION_EVIDENCE", "1") != "0":
    try:
        sys.path.insert(0, os.environ["LC_BIN"])
        import acquisition_catalog as ac
        rows_acq, _problems = ac.load(os.environ.get("LA_ACQUISITION_CATALOGS", "").split(":") if os.environ.get("LA_ACQUISITION_CATALOGS") else None)
    except Exception:
        rows_acq = []
for line in sys.stdin.read().splitlines():
    p = line.split("\t")
    if len(p) != 8: continue
    classification, reason = p[6], p[7]
    if not classification and rows_acq:
        hit = ac.match(p[2], rows_acq)
        if hit is not None:
            classification = "potentially-local-capable"
            reason = "acquisition catalogue: %s (%s GB, %s)" % (hit.alias, hit.fields.get("size_GB", "?"), hit.fields.get("runtime", "?"))
    print(json.dumps({"alias":p[0],"provider":p[1],"remote_model_id":p[2],"display":p[3],"tier":p[4],
                      "visible":p[5]=="true","classification":classification,"reason":reason}))'
}

# ---- join + output ----------------------------------------------------------
# We inline the roster loop so VISIBLE_COUNT/HIDDEN_COUNT stay in the
# current shell (no subshell = no lost assignments with set -u).

_rows_tmp=""
_rows_write() {
  local line alias prov model_id disp tier
  if [[ "$ROSTER_SOURCE" == "-" ]]; then
    while IFS= read -r line || [[ -n "$line" ]]; do
      [[ -z "$line" ]] && continue
      IFS='|' read -r alias prov model_id disp tier _ <<< "$line"
      _emit_json "$alias" "$prov" "$model_id" "$disp" "$tier"
    done || true
  elif [[ -f "$ROSTER_SOURCE" ]]; then
    while IFS= read -r line || [[ -n "$line" ]]; do
      [[ -z "$line" ]] && continue
      IFS='|' read -r alias prov model_id disp tier _ <<< "$line"
      _emit_json "$alias" "$prov" "$model_id" "$disp" "$tier"
    done < "$ROSTER_SOURCE" || true
  else
    while IFS= read -r line || [[ -n "$line" ]]; do
      [[ -z "$line" ]] && continue
      IFS='|' read -r alias prov model_id disp tier _ <<< "$line"
      _emit_json "$alias" "$prov" "$model_id" "$disp" "$tier"
    done <<< "$ROSTER_SOURCE" || true
  fi
}

if [[ "$MODE" == "parse" ]]; then
  _rows_tmp="$(mktemp)"
  _rows_write > "$_rows_tmp.raw"     # in this shell, so the counts survive
  _json_rows < "$_rows_tmp.raw" > "$_rows_tmp"; rm -f "$_rows_tmp.raw"
  # Join JSON rows with commas into a single-line array.
  rows_json="$(awk 'NR>1{printf ","} {printf "%s",$0} END{print ""}' < "$_rows_tmp")"
  rm -f "$_rows_tmp"
  printf '{"visible_count":%d,"hidden_count":%d,"rows":[%s]}\n' \
    "$VISIBLE_COUNT" "$HIDDEN_COUNT" "$rows_json"
else
  # Human-readable grouped report.
  _rows_tmp="$(mktemp)"
  _rows_write > "$_rows_tmp.raw"
  _json_rows < "$_rows_tmp.raw" > "$_rows_tmp"; rm -f "$_rows_tmp.raw"
  echo "Hidden remote-model entries (local-capable), grouped by provider:"
  current_prov=""
  while IFS= read -r line; do
    [[ -z "$line" ]] && continue
    prov="$(printf '%s' "$line" | python3 -c 'import json,sys;print(json.loads(sys.stdin.read()).get("provider",""))')"
    classification="$(printf '%s' "$line" | python3 -c 'import json,sys;print(json.loads(sys.stdin.read()).get("classification",""))')"
    reason="$(printf '%s' "$line" | python3 -c 'import json,sys;print(json.loads(sys.stdin.read()).get("reason",""))')"
    alias="$(printf '%s' "$line" | python3 -c 'import json,sys;print(json.loads(sys.stdin.read()).get("alias",""))')"
    model_id="$(printf '%s' "$line" | python3 -c 'import json,sys;print(json.loads(sys.stdin.read()).get("remote_model_id",""))')"
    if [[ "$prov" != "$current_prov" ]]; then
      echo ""
      echo "  [$prov]"
      current_prov="$prov"
    fi
    printf '    - %-30s %s' "$alias" "$model_id"
    [[ -n "$classification" ]] && printf ' (%s)' "$classification"
    [[ -n "$reason" ]] && printf ' — %s' "$reason"
    echo
  done < "$_rows_tmp"
  rm -f "$_rows_tmp"
  echo ""
  echo "Visible: $VISIBLE_COUNT  Hidden: $HIDDEN_COUNT  (toggle with the local-capable switch in the remote menu)"
  echo "Entries marked potentially-local-capable stay VISIBLE: the estimate is near the memory"
  echo "ceiling, where its own error exceeds the headroom, so hiding them needs real evidence."
fi

# Clean up temp roster file if we created one.
if [[ -n "${ROSTER_TMP:-}" && -f "${ROSTER_TMP:-}" ]]; then rm -f "$ROSTER_TMP"; fi