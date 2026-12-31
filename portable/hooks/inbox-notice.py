#!/usr/bin/env python3
"""inbox-notice.py — PostToolUse hook (0.75.0 Task 7): deliver lineage inbox files to a BUSY
successor as additional context on its next tool result.

Stat <root>/inbox/<sid>/*.md; none -> exit 0 in <50 ms with no output. Else print ONE ASCII JSON
object {"hookSpecificOutput":{"hookEventName":"PostToolUse","additionalContext": <text(s)>}};
fa_lineage.drain_inbox appends ack{sid,delta_id} and moves each file to inbox/<sid>/done/.
Fail-open: any error -> exit 0, print nothing.

Usage: inbox-notice.py [--help]   (hook payload JSON on stdin)
Env:   FA_TAKEOVER_DIR (takeover root override; invalid => silent), XDG_STATE_HOME, HOME
"""
import json
import sys
from pathlib import Path

USAGE = "usage: inbox-notice.py [--help]   (PostToolUse payload JSON on stdin)"

# Host-only: bin/ exists only in the full plugin, not in portable/ (not registered there).
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "bin"))
try:
    import fa_capture
    import fa_lineage
except Exception:
    fa_capture = None
    fa_lineage = None


def main(argv) -> int:
    if argv:
        if argv[0] in ("-h", "--help"):
            print((__doc__ or USAGE).strip())
            return 0
        print(f"inbox-notice.py: unknown argument: {argv[0]}\n{USAGE}", file=sys.stderr)
        return 2
    try:
        if fa_capture is None or fa_lineage is None:
            return 0
        root = fa_capture.default_root()
        payload = json.loads(sys.stdin.read() or "null")
        sid = payload.get("session_id") if isinstance(payload, dict) else None
        if not isinstance(sid, str) or not sid or "/" in sid or sid.startswith("."):
            return 0
        files = fa_lineage.drain_inbox(root, sid)
        if not files:
            return 0
        text = "\n\n---\n\n".join(t for _delta_id, t in files)
        sys.stdout.write(json.dumps({"hookSpecificOutput": {
            "hookEventName": "PostToolUse", "additionalContext": text}}) + "\n")
        sys.stdout.flush()
    except Exception:  # fail-open: a notice is never worth a broken tool result
        return 0
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
