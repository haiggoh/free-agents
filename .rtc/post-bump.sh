#!/usr/bin/env bash
# .rtc/post-bump.sh — run by `rtc-ship.sh --bump-versions` (run-to-completion >= 1.10.0) after the
# version surfaces are written (cwd = the worktree, RTC_VERSION = the new version). Rebuilds
# portable/, whose plugin.json and PORTABLE-BUILD.json embed the version: 0.70.1, 0.70.2 and
# 0.72.0 each failed test_portable in the ship gate because nothing regenerated it after the bump.
set -euo pipefail
case "${1:-}" in
  -h|--help)
    printf 'Usage: bash %s [--help]\n\n%s\n' "$0" \
      "Rebuild portable/ after a version bump (called by rtc-ship.sh --bump-versions; RTC_VERSION is informational)."
    exit 0 ;;
  "") ;;
  *) echo "post-bump.sh: unknown argument: $1" >&2; exit 2 ;;
esac
python3 scripts/build-portable.py
