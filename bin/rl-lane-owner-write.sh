#!/usr/bin/env bash
# rl-lane-owner-write.sh — run `rate_limiter.py set-owner <owner> --priority --user-approved`
# for THIS session's owner, so the launchers' --priority arm leaves a user-approved entry in
# the limiter's owners map (never hand-write the JSON). Called AFTER LA_SESSION_ID is final.
# Trade-off (user decision 2026-11-29, brief F3): the launcher IS the user acting, so an
# agent calling a launcher with --priority can still self-approve — but the env var
# LA_LIMITER_PRIORITY=1 alone grants nothing (bin/rate_limiter.py _owner_opts needs the entry).
# Usage: rl-lane-owner-write.sh [--help]
set -u
if [ "${1:-}" = "--help" ]; then
  sed -n '2,8p' "$0"
  exit 0
fi
if [ $# -gt 0 ]; then
  echo "rl-lane-owner-write.sh: unknown flag '$1' (try --help)" >&2
  exit 2
fi
d="$(cd -P "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
# Resolve the owner exactly the way the limiter does in this session's processes
# (LA_LIMITER_OWNER, else LA_SESSION_IDENTITY, else pid) so the entry key matches.
owner="$(python3 -c 'import sys; sys.path.insert(0, sys.argv[1]); import rate_limiter as rl; print(rl._owner())' "$d" 2>/dev/null)" || exit 0
[ -n "$owner" ] || exit 0
python3 "$d/rate_limiter.py" set-owner "$owner" --priority --user-approved >/dev/null 2>&1 || true
exit 0
