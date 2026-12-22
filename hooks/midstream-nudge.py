#!/usr/bin/env python3
"""midstream-nudge.py — Stop hook (0.67.3): deliver the mid-stream-cut note without a user round-trip.

The proxy hook (bin/la_proxy_hooks.py) writes proxy-<port>.midstream.json into RUNDIR when a
response dies mid-stream. This hook runs at Stop (turn end — fires on its own, no user prompt):
it removes the file and prints `{"decision": "block", "reason": <agent guidance>}` so the session
CONTINUES by itself (0.68.1 — plain stdout was only displayed and the session waited for the
user), plus a yellow systemMessage for the user. At most MAX_RESUMES per session within FRESH_S
(state: proxy-<port>.midstream-resumes.json); after that it only tells the user to continue.
Silent exit 0 when there is no fresh note, so it costs nothing on normal turns.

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
MAX_RESUMES = 2  # auto-resumes per session within FRESH_S; the next cut waits for the user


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
    now = time.time()
    try:
        at = float(data.get("at"))
    except (TypeError, ValueError):
        at = None  # absent/malformed — old stale-note semantics: drop quietly, never crash
    if at is None or now - at > FRESH_S:
        return 0
    yel, rst = "\x1b[33m", "\x1b[0m"
    head = (f"{yel}⚠️  [free-agents] the provider closed the last response mid-stream "
            f"({data.get('reason', '?')}, {data.get('secs', '?')} s after the last data) — "
            f"the last tool call may have been lost.{rst}")
    # 0.68.1: plain stdout is only DISPLAYED — the turn still ended and the session waited for
    # the user. A Stop hook continues the session only with decision:block (the reason goes to
    # the model). Capped per session so a call that is cut every time cannot loop forever.
    session = str(_payload().get("session_id") or "")
    if not _take_resume(Path(rundir) / f"proxy-{port}.midstream-resumes.json", session, now):
        print(json.dumps({"systemMessage": f"{head}\n{yel}[free-agents] auto-resumed {MAX_RESUMES}x "
                                           f"already — reply \"continue\" to resume by hand.{rst}"}))
        return 0
    agent = str(data.get("agent", "")) or "[free-agents] the last response was cut mid-stream."
    # (observation 334): the cut can consume far more wall time than the turn suggests (measured:
    # ~50 min of a 2 h box) — hand the model the clock so it re-derives the remaining budget
    # before building at the old plan's scale.
    utc = time.strftime('%Y-%m-%d %H:%M:%S UTC', time.gmtime(now))
    cut = time.strftime('%Y-%m-%d %H:%M:%S UTC', time.gmtime(at))
    print(json.dumps({"decision": "block",
                      "reason": (agent + f" The stream died at {cut}; it is now {utc} — the cut may "
                                 "have consumed more wall time than the turn suggests. FIRST "
                                 "action: re-derive the remaining budget against any deadline this "
                                 "task has and salvage-triage the plan to what still fits; build "
                                 "nothing at the old plan's scale before that. Then continue the "
                                 "task now from where it stopped."),
                      "systemMessage": f"{head}\n{yel}[free-agents] resuming automatically.{rst}"}))
    return 0


def _payload() -> dict:
    """The Stop hook's stdin JSON ({} when absent or unreadable)."""
    try:
        if sys.stdin is None or sys.stdin.isatty():
            return {}
        return json.loads(sys.stdin.read() or "{}")
    except Exception:
        return {}


def _take_resume(path: Path, session: str, now: float) -> bool:
    """Count one auto-resume for `session` in the last FRESH_S seconds; False once MAX_RESUMES is
    reached. Best-effort state: an unreadable file starts a fresh count, never blocks forever."""
    try:
        state = json.loads(path.read_text(encoding="utf-8"))
    except Exception:
        state = {}
    recent = [t for t in state.get(session, []) if now - float(t) <= FRESH_S]
    if len(recent) >= MAX_RESUMES:
        return False
    state = {s: ts for s, ts in state.items() if any(now - float(t) <= FRESH_S for t in ts)}
    state[session] = recent + [now]
    try:
        path.write_text(json.dumps(state), encoding="utf-8")
    except OSError:
        pass
    return True


if __name__ == "__main__":
    sys.exit(main())
