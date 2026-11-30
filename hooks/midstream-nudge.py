#!/usr/bin/env python3
"""midstream-nudge.py — Stop hook (0.67.3): deliver the mid-stream-cut note without a user round-trip.

The proxy hook (bin/la_proxy_hooks.py) writes proxy-<port>.midstream.json into RUNDIR when a
response dies mid-stream. This hook runs at Stop (turn end — fires on its own, no user prompt):
it prints the note in yellow as hook output and removes the file. Silent exit 0 when there is
no fresh note, so it costs nothing on normal turns.

Env read: ANTHROPIC_BASE_URL (the session's proxy URL carries the port), LA_REMOTE_RUNDIR / TMPDIR
(RUNDIR default matches bin/remote-session.sh).
"""
import json
import os
import re
import sys
import time
from pathlib import Path

FRESH_S = 900  # a note older than this belongs to an earlier turn — drop it quietly


def main() -> int:
    args = sys.argv[1:]
    if args in (["-h"], ["--help"]):
        print(__doc__)
        return 0
    if args:
        print(f"midstream-nudge.py: unknown argument(s): {' '.join(args)}", file=sys.stderr)
        print("usage: midstream-nudge.py [--help]   (Stop hook — takes no arguments)", file=sys.stderr)
        return 2
    m = re.search(r":(\d+)(?:/|$)", os.environ.get("ANTHROPIC_BASE_URL", ""))
    port = m.group(1) if m else ""
    if not port:
        return 0
    rundir = os.environ.get("LA_REMOTE_RUNDIR") or os.path.join(
        os.environ.get("TMPDIR", "/tmp"), "local-agents-remote")
    note = Path(rundir) / f"proxy-{port}.midstream.json"
    try:
        data = json.loads(note.read_text(encoding="utf-8"))
    except Exception:
        return 0
    try:
        note.unlink()
    except OSError:
        pass
    if time.time() - float(data.get("at", 0)) > FRESH_S:
        return 0
    yel, rst = "\x1b[33m", "\x1b[0m"
    print(f"{yel}⚠️  [free-agents] the provider closed the last response mid-stream "
          f"({data.get('reason', '?')}, {data.get('secs', '?')} s after the last data) — "
          f"the last tool call may have been lost.{rst}")
    agent = str(data.get("agent", ""))
    if agent:
        print(f"{yel}{agent}{rst}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
