#!/usr/bin/env python3
"""lineage-message-log.py — PostToolUse hook: journal member→member SendMessage attempts into
the takeover lineage journal (0.93.0 A). The journal could not see chat messages, so a
stand-down asked "by message" was invisible to the lineage; this makes the attempt a visible
`messaged` event (handover-intent a later wall handler can weigh). Observation only: never
blocks, never prints on stdout; every error exits 0 (fail-open).

Usage: lineage-message-log.py [--help]   (PostToolUse payload JSON on stdin)
Fires only when: tool_name is "SendMessage", the sender session_id is a lineage member, and
tool_input.to resolves (exact, else a UNIQUE case-insensitive 8-hex prefix) to a member.
Event: {"kind": "messaged", "from": <sid>, "to": <resolved member sid>, "excerpt": <=80 chars}
Env:   FA_TAKEOVER_DIR (takeover root override; invalid => silent), XDG_STATE_HOME, HOME
"""
import json
import sys
from pathlib import Path

USAGE = "usage: lineage-message-log.py [--help]   (PostToolUse payload JSON on stdin)"
EXCERPT_CHARS = 80  # the journal carries intent, not correspondence: cap the body

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "bin"))
try:
    import fa_capture  # the ONE takeover-root resolver
    import fa_lineage
except Exception:  # fail-open: a notice is never worth a broken prompt
    fa_capture = None
    fa_lineage = None


def _member_to(members, to):
    """The member `to` resolves to (exact, else a UNIQUE case-insensitive 8-hex prefix), else
    None — an ambiguous or unresolvable recipient is not journaled."""
    if to in members:
        return to
    p = to[:8].lower()
    hits = [m for m in members if m[:8].lower() == p]
    return hits[0] if len(hits) == 1 else None


def event_for(payload, root):
    """(lineage_root, event) when the message is member→member, else None. Pure: decides
    only, writes nothing."""
    if fa_capture is None or fa_lineage is None or not isinstance(payload, dict):
        return None
    sid = payload.get("session_id")
    if not isinstance(sid, str) or not sid or "/" in sid or sid.startswith("."):
        return None
    if payload.get("tool_name") != "SendMessage":
        return None
    ti = payload.get("tool_input")
    if not isinstance(ti, dict):
        return None
    to, message = ti.get("to"), ti.get("message")
    if not isinstance(to, str) or not to or not isinstance(message, str):
        return None
    lineage = fa_lineage.lineage_root_for(root, sid)
    events = fa_lineage.read(root, lineage)
    if not events or sid not in fa_lineage.members(events):
        return None
    resolved = _member_to(fa_lineage.members(events), to)
    if resolved is None:
        return None
    return lineage, {"kind": "messaged", "from": sid, "to": resolved,
                     "excerpt": message[:EXCERPT_CHARS]}


def main(argv) -> int:
    if argv:
        if argv[0] in ("-h", "--help"):
            print((__doc__ or USAGE).strip())
            return 0
        print(f"lineage-message-log.py: unknown argument: {argv[0]}\n{USAGE}", file=sys.stderr)
        return 2
    try:
        if fa_capture is None or fa_lineage is None:
            return 0
        payload = json.loads(sys.stdin.read() or "null")
        root = fa_capture.default_root()
        hit = event_for(payload, root)
        if hit is not None:
            lineage, event = hit
            fa_lineage.append(root, lineage, event)
    except Exception:  # fail-open
        return 0
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
