#!/usr/bin/env python3
"""lineage-stop.py — Stop hook (0.75.0 Task 7): a takeover SUCCESSOR that goes idle must arm
its inbox watcher, or a delta/stand-down delivered while it is parked is never seen.

For a lineage successor whose <root>/inbox/<sid>/.armed names no live pid, print ONE
{"decision":"block","reason": ...} at most once per 10 min per sid (marker
<root>/.stop-nudged/<sid> = epoch seconds). The reason carries the exact background command to
run with run_in_background (12 h deadline; zsh- and bash-3.2-safe). Non-members and armed
successors stay silent. Fail-open: any error -> exit 0, print nothing.

Usage: lineage-stop.py [--help]   (Stop payload JSON on stdin)
Env:   FA_TAKEOVER_DIR (takeover root override; invalid => silent), XDG_STATE_HOME, HOME
"""
import json
import os
import sys
import time
from pathlib import Path

USAGE = "usage: lineage-stop.py [--help]   (Stop payload JSON on stdin)"

# The watcher command, verbatim from the plan (zsh- and bash-3.2-safe: no bare glob).
ARM_CMD = ('mkdir -p "{inbox}" && echo $$ > "{inbox}/.armed" && i=0; '
           'while [ $i -lt 2160 ]; do find "{inbox}" -maxdepth 1 -name \'*.md\' | grep -q . '
           '&& {{ echo INBOX; exit 0; }}; sleep 20; i=$((i+1)); done; exit 1')

# Host-only: bin/ exists only in the full plugin, not in portable/ (not registered there).
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "bin"))
try:
    import fa_capture
    import fa_lineage
except Exception:
    fa_capture = None
    fa_lineage = None


def _is_successor(root: Path, sid: str) -> bool:
    if fa_lineage is None:
        return False
    lineage = fa_lineage.lineage_root_for(root, sid)
    return any(e.get("kind") == "launch" and e.get("successor") == sid
               for e in fa_lineage.read(root, lineage))


def _armed_alive(root: Path, sid: str) -> bool:
    try:
        pid = int((root / "inbox" / sid / ".armed").read_text(encoding="utf-8").strip())
    except (OSError, ValueError):
        return False
    if pid <= 0:
        return False
    try:
        os.kill(pid, 0)
        return True
    except OSError:
        return False


def main(argv) -> int:
    if argv:
        if argv[0] in ("-h", "--help"):
            print((__doc__ or USAGE).strip())
            return 0
        print(f"lineage-stop.py: unknown argument: {argv[0]}\n{USAGE}", file=sys.stderr)
        return 2
    try:
        if fa_capture is None or fa_lineage is None:
            return 0
        root = fa_capture.default_root()
        payload = json.loads(sys.stdin.read() or "null")
        sid = payload.get("session_id") if isinstance(payload, dict) else None
        if not isinstance(sid, str) or not sid or "/" in sid or sid.startswith("."):
            return 0
        if not _is_successor(root, sid):
            return 0
        if _armed_alive(root, sid):
            return 0
        now = time.time()
        marker = root / ".stop-nudged" / sid
        try:
            if now - float(marker.read_text(encoding="utf-8").strip()) < 600:
                return 0                      # at most once per 10 min per sid
        except (OSError, ValueError):
            pass
        inbox = root / "inbox" / sid
        reason = ("free-agents takeover: your lineage inbox may hold a delta or a stand-down "
                  "while you are idle. Arm the watcher by running this with run_in_background "
                  "(12 h deadline):\n" + ARM_CMD.format(inbox=inbox))
        sys.stdout.write(json.dumps({"decision": "block", "reason": reason,
                                     "systemMessage": "free-agents: arm your lineage inbox "
                                                      "watcher (details in the block reason)"})
                         + "\n")
        sys.stdout.flush()
        marker.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        tmp = marker.parent / f".{sid}.tmp"
        fd = os.open(str(tmp), os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            fh.write(f"{now}\n")
        os.replace(tmp, marker)
    except Exception:  # fail-open
        return 0
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
