#!/usr/bin/env bash
# setup-meta-ai-browser.sh — create the pinned venv the meta.ai guest lane runs Playwright in.
#
# Usage:  setup-meta-ai-browser.sh [--check] [--help]
#   (no flag)  create/refresh the venv and pip install playwright into it
#   --check    report whether the venv exists and imports playwright; change nothing
#
# Playwright for Python only — it drives the INSTALLED Google Chrome (channel="chrome"),
# so there is no `playwright install` browser download here.
#
# Environment:
#   FA_META_AI_VENV   venv location (default ~/.local/share/free-agents/meta-ai-venv)
#   FA_META_AI_PYTHON interpreter used to create it (default: uv-managed 3.12, else python3)
#
# The venv is per-user and outside the repo and any plugin cache, so a plugin update never
# deletes it and a checkout never commits it.
set -euo pipefail
HERE="$(cd -P "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REQ="$HERE/meta-ai-browser-requirements.txt"
VENV="${FA_META_AI_VENV:-$HOME/.local/share/free-agents/meta-ai-venv}"
CHECK=0
case "${1:-}" in
  -h|--help) sed -n '2,/^set -euo/{/^set -euo/d;s/^# \{0,1\}//;p;}' "$0"; exit 0 ;;
  --check) CHECK=1 ;;
  "") ;;
  *) echo "setup-meta-ai-browser: unknown option: $1 (try --help)" >&2; exit 2 ;;
esac

if [ "$CHECK" -eq 1 ]; then
  if [ -x "$VENV/bin/python" ] && "$VENV/bin/python" -c 'import playwright' 2>/dev/null; then
    echo "meta.ai browser venv OK: $VENV (playwright $("$VENV/bin/python" -c 'import playwright;print(playwright.__version__)'))"
    exit 0
  fi
  echo "meta.ai browser venv missing or incomplete: $VENV" >&2; exit 1
fi

mkdir -p "$(dirname "$VENV")"
if ! command -v uv >/dev/null 2>&1 && ! "${FA_META_AI_PYTHON:-python3}" -c 'import ensurepip' >/dev/null 2>&1; then
  . "$HERE/../bin/fa-runtime.sh"
  fa_install_uv || { echo "setup-meta-ai-browser: no ensurepip and uv could not be installed (https://docs.astral.sh/uv/)" >&2; exit 1; }
fi
if command -v uv >/dev/null 2>&1; then
  uv venv -q --allow-existing --python "${FA_META_AI_PYTHON:-3.12}" "$VENV"
  uv pip install -q --python "$VENV/bin/python" -r "$REQ"
else
  "${FA_META_AI_PYTHON:-python3}" -m venv "$VENV"
  "$VENV/bin/python" -m pip install -q -r "$REQ"
fi
"$VENV/bin/python" -c 'import playwright; print("meta.ai browser ready: playwright", playwright.__version__)'
