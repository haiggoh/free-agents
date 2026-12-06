#!/usr/bin/env python3
"""superseded-notice.py — UserPromptSubmit hook: tell a budget-walled session that was REVIVED
after its takeover successor launched that it has been superseded, once per successor.

Measured 2026-12-06 (free-agents 0.74.5): session 87ea7ac0 walled 08:07:49Z, its successor
launched 08:08:00Z, a background-task notification revived the source at 08:15:21Z and the two
drove the same branch for 47 minutes. UserPromptSubmit also fires on notification turns, which
is that revival route. Warn-only (user decision 2026-12-06): no automatic action.

Reads <takeover root>/.launched/<session_id> (claim -> takeover id) and that package's
launch.json; a launch with window "none" (aborted/refused) means no successor exists. Dedupe:
<root>/.superseded-noticed/<session_id> holds the last noticed takeover id. Fail-open: every
error path exits 0 and prints nothing.

Usage: superseded-notice.py [--help]   (hook payload JSON on stdin)
Env:   FA_TAKEOVER_DIR (takeover root override; invalid => silent), XDG_STATE_HOME, HOME
       (successor liveness is read from $HOME/.claude/sessions/*.json)
"""
import json
import os
import sys
from datetime import datetime, timezone
from pathlib import Path

USAGE = "usage: superseded-notice.py [--help]   (UserPromptSubmit payload JSON on stdin)"


def _ts(s):
    try:
        t = datetime.fromisoformat(str(s).replace("Z", "+00:00"))
        return t if t.tzinfo else t.replace(tzinfo=timezone.utc)
    except ValueError:
        return None


def _age(launched, now):
    t = _ts(launched)
    if t is None:
        return "at an unknown time"
    m = max(0, int((now - t).total_seconds() // 60))
    return f"{m} min ago" if m < 120 else f"{m // 60} h ago"


def _successor_status(succ, sessions_dir: Path) -> str:
    if not succ:
        return "successor session id unknown"
    try:
        files = list(sessions_dir.glob("*.json"))
    except OSError:
        files = []
    # a RESUMED successor leaves its old pid file behind: ANY live file for the id means alive
    for f in files:
        try:
            d = json.loads(f.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        if not isinstance(d, dict) or d.get("sessionId") != succ:
            continue
        pid = d.get("pid")
        if not isinstance(pid, int) or pid <= 0:  # kill(0|-n, 0) would probe a process GROUP
            continue
        try:
            os.kill(pid, 0)
        except OSError:
            continue
        return f"successor {succ[:8]} alive: {d.get('name') or 'unnamed'}"
    return f"successor {succ[:8]} ended"


def notice_for(payload, root: Path, sessions_dir: Path, now: datetime):
    """(notice text, takeover id) when this session was superseded and not yet told, else None.
    Pure: decides only, writes nothing."""
    sid = payload.get("session_id") if isinstance(payload, dict) else None
    if not isinstance(sid, str) or not sid or "/" in sid or sid.startswith("."):
        return None
    try:
        tk = (root / ".launched" / sid).read_text(encoding="utf-8").strip()
        if not tk or "/" in tk or tk.startswith("."):
            return None
        lj = json.loads((root / tk / "launch.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    if not isinstance(lj, dict) or lj.get("window") in (None, "", "none"):
        return None
    try:
        seen = (root / ".superseded-noticed" / sid).read_text(encoding="utf-8").strip()
    except OSError:
        seen = ""
    if seen == tk:
        return None
    succ = lj.get("successor_session_id")
    text = (f"⚠️ free-agents: this session ({sid[:8]}) hit a budget wall and was SUPERSEDED — "
            f"takeover {tk} launched a successor {_age(lj.get('launched_at'), now)} "
            f"({_successor_status(succ, sessions_dir)}). Before acting, check what the successor "
            f"already did — {root / tk / 'handoff.md'} and the repo's git log — and coordinate "
            f"with it (SendMessage if it is alive) so the two sessions do not drive the same work. "
            f"Shown once per successor.")
    return text, tk


def _mark(root: Path, sid: str, tk: str) -> None:
    d = root / ".superseded-noticed"
    d.mkdir(mode=0o700, parents=True, exist_ok=True)
    tmp = d / f".{sid}.tmp"
    fd = os.open(str(tmp), os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8") as fh:
        fh.write(tk + "\n")
    os.replace(tmp, d / sid)


def main(argv) -> int:
    if argv:
        if argv[0] in ("-h", "--help"):
            print((__doc__ or USAGE).strip())
            return 0
        print(f"superseded-notice.py: unknown argument: {argv[0]}\n{USAGE}", file=sys.stderr)
        return 2
    try:
        sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "bin"))
        import fa_capture  # the ONE takeover-root resolver
        root = fa_capture.default_root()
        payload = json.loads(sys.stdin.read() or "null")
        hit = notice_for(payload, root, Path.home() / ".claude" / "sessions",
                         datetime.now(timezone.utc))
        if hit is None:
            return 0
        text, tk = hit
        # ASCII JSON (any stdout encoding), printed BEFORE the marker: a failed print must not
        # burn the once-per-successor notice; a failed mark only repeats it next prompt
        sys.stdout.write(json.dumps({"hookSpecificOutput": {"hookEventName": "UserPromptSubmit",
                                                            "additionalContext": text},
                                     "systemMessage": text}) + "\n")
        sys.stdout.flush()
        _mark(root, payload["session_id"], tk)
    except Exception:  # fail-open: a notice is never worth a broken prompt
        return 0
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
