#!/usr/bin/env python3
"""release-run-holders.py — SessionEnd hook: release this session's `run` server holders.

A dispatch with "server": "run" keeps its local model server for the rest of the Claude session;
when the session ends, this hook drops that session's `run` holders and stops every server left
with no live holder (bin/server_holders.py; design docs/superpowers/specs/2026-12-06-local-server-
holders-design.md). Fail-open: any error exits 0 so a session never hangs on its way out.

Usage: release-run-holders.py [--help]   (reads the SessionEnd hook JSON on stdin)
Env: FA_HOTSWAP_META_DIR (meta dir override), FA_SERVER_LIFECYCLE=0 (stop nothing).
"""
import json
import os
import sys


def main(argv=None) -> int:
    argv = sys.argv[1:] if argv is None else argv
    if argv and argv[0] in ("-h", "--help"):
        print((__doc__ or "").strip())
        return 0
    if argv:
        print(f"release-run-holders.py: unknown argument {argv[0]!r} (see --help)", file=sys.stderr)
        return 2
    try:
        payload = json.loads(sys.stdin.read() or "{}")
        sid = payload.get("session_id")
        if not sid:
            return 0
        sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.realpath(__file__))), "bin"))
        import server_holders as sh
        for port in sh.release_session(sid):
            sh.stop_detached(port)            # never make a session wait out the settle window
    except Exception as exc:                        # fail-open: never block a session's exit
        print(f"release-run-holders.py: {exc}", file=sys.stderr)
    return 0


if __name__ == "__main__":
    sys.exit(main())
