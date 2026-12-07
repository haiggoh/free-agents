#!/usr/bin/env python3
"""superseded-notice.py — UserPromptSubmit hook: keep a revived source and its takeover
successor from driving the same work, in BOTH directions.

Source side (0.74.5): tell a budget-walled session that was REVIVED after its successor launched
that it has been superseded, once per successor. Measured 2026-12-06: session 87ea7ac0 walled
08:07:49Z, successor launched 08:08:00Z, a background-task notification revived the source at
08:15:21Z and the two drove the same branch for 47 minutes. UserPromptSubmit also fires on
notification turns, which is that revival route. Warn-only (user decision 2026-12-06): no
automatic action.

Successor side (0.74.6): when THIS session is the launched successor of a package and its source
has recovered after the wall (a real reply after the last budget-wall record) and is alive now,
tell the successor to STAND DOWN, once per wall episode.

Source side reads <takeover root>/.launched/<session_id> (claim -> takeover id) and that
package's launch.json; a launch with window "none" (aborted/refused) means no successor exists.
Dedupe: <root>/.superseded-noticed/<session_id> holds the last noticed takeover id.
Successor side scans tk-*/launch.json for successor_session_id == me (skipping SUPERSEDED and
window "none" packages) and the source's transcript via fa_transcript.recovered_after_wall.
Dedupe: <root>/.stand-down-noticed/<succ_sid> holds the last noticed wall line.
Fail-open: every error path exits 0 and prints nothing.

Usage: superseded-notice.py [--help]   (hook payload JSON on stdin)
Env:   FA_TAKEOVER_DIR (takeover root override; invalid => silent), XDG_STATE_HOME, HOME
       (session liveness is read from $HOME/.claude/sessions/*.json)
"""
import json
import os
import sys
from datetime import datetime, timezone
from pathlib import Path

USAGE = "usage: superseded-notice.py [--help]   (UserPromptSubmit payload JSON on stdin)"

# Host-only: bin/ exists only in the full plugin, not in portable/ (this hook is not registered
# there). A failed import must fail open, never break the prompt.
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "bin"))
try:
    import fa_capture  # the ONE takeover-root resolver
    import fa_transcript
except Exception:
    fa_capture = None
    fa_transcript = None


def _bin_mods():
    """(fa_capture, fa_transcript), narrowed non-None; raises when bin/ is unavailable (portable)."""
    if fa_capture is None or fa_transcript is None:
        raise RuntimeError("fa bin modules unavailable (portable copy has no bin/)")
    return fa_capture, fa_transcript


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


def _live_name(sid, sessions_dir: Path):
    """Name of a live session with this id, else None. A RESUMED session leaves its old pid file
    behind: ANY live file for the id means alive. pid <= 0 never counts (kill(0, 0) probes the
    caller's whole process GROUP and succeeds)."""
    if not sid:
        return None
    try:
        files = list(sessions_dir.glob("*.json"))
    except OSError:
        files = []
    for f in files:
        try:
            d = json.loads(f.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        if not isinstance(d, dict) or d.get("sessionId") != sid:
            continue
        pid = d.get("pid")
        if not isinstance(pid, int) or pid <= 0:
            continue
        try:
            os.kill(pid, 0)
        except OSError:
            continue
        return d.get("name") or "unnamed"
    return None


def _successor_status(succ, sessions_dir: Path) -> str:
    if not succ:
        return "successor session id unknown"
    name = _live_name(succ, sessions_dir)
    return f"successor {succ[:8]} alive: {name}" if name else f"successor {succ[:8]} ended"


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


def my_takeover(root: Path, sid: str):
    """(tk, manifest) of the newest launched, non-superseded package whose launch.json names sid
    as its successor, else None. Pure: decides only, writes nothing."""
    best, best_t = None, None
    fc, _ft = _bin_mods()
    for d in sorted(root.glob("tk-*")):
        if not d.is_dir() or fc.superseded_by(root, d.name):
            continue
        try:
            lj = json.loads((d / "launch.json").read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        if not isinstance(lj, dict) or lj.get("successor_session_id") != sid:
            continue
        if lj.get("window") in (None, "", "none"):  # aborted/refused launch: no successor exists
            continue
        t = _ts(lj.get("launched_at"))
        if best is None or (t is not None and (best_t is None or t > best_t)):
            best, best_t = d.name, t
    if best is None:
        return None
    try:
        m = json.loads((root / best / "manifest.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    return best, m if isinstance(m, dict) else {}


def standdown_for(payload, root: Path, sessions_dir: Path):
    """(text, tk, wall_line) when THIS session is the launched successor of a package whose source
    recovered after its budget wall and is alive now — and was not yet told, else None. Pure."""
    sid = payload.get("session_id") if isinstance(payload, dict) else None
    if not isinstance(sid, str) or not sid or "/" in sid or sid.startswith("."):
        return None
    found = my_takeover(root, sid)
    if found is None:
        return None
    tk, manifest = found
    src = manifest.get("source")
    src = src if isinstance(src, dict) else {}
    src_sid, tp = src.get("session_id"), src.get("transcript_path")
    if not isinstance(src_sid, str) or not src_sid or not isinstance(tp, str) or not tp:
        return None
    _fc, ft = _bin_mods()
    recovered, wall_line = ft.recovered_after_wall(tp)
    if not recovered or wall_line is None:
        return None
    name = _live_name(src_sid, sessions_dir)
    if name is None:  # source walled again or ended: the successor keeps the work
        return None
    try:
        seen = (root / ".stand-down-noticed" / sid).read_text(encoding="utf-8").strip()
    except OSError:
        seen = ""
    if seen == str(wall_line):
        return None
    text = (f"⚠️ free-agents: your takeover {tk} — the source session {src_sid[:8]} was revived "
            f"after its budget wall and is answering again (alive: {name}). STAND DOWN: finish only "
            f"the in-flight step, commit+push it, append ONE stand-down line (branches+shas, running "
            f"delegates, watchers, next action) to {root / tk / 'handoff.md'}, start nothing new. "
            f"Shown once per wall episode.")
    return text, tk, str(wall_line)


def _mark(root: Path, subdir: str, name: str, content: str) -> None:
    d = root / subdir
    d.mkdir(mode=0o700, parents=True, exist_ok=True)
    tmp = d / f".{name}.tmp"
    fd = os.open(str(tmp), os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8") as fh:
        fh.write(content + "\n")
    os.replace(tmp, d / name)


def main(argv) -> int:
    if argv:
        if argv[0] in ("-h", "--help"):
            print((__doc__ or USAGE).strip())
            return 0
        print(f"superseded-notice.py: unknown argument: {argv[0]}\n{USAGE}", file=sys.stderr)
        return 2
    try:
        fc, _ft = _bin_mods()
        root = fc.default_root()
        payload = json.loads(sys.stdin.read() or "null")
        sessions = Path.home() / ".claude" / "sessions"
        hit = notice_for(payload, root, sessions, datetime.now(timezone.utc))
        if hit is not None:
            text, tk = hit
            subdir, name, content = ".superseded-noticed", payload["session_id"], tk
        else:
            sd = standdown_for(payload, root, sessions)
            if sd is None:
                return 0
            text, tk, wall = sd
            subdir, name, content = ".stand-down-noticed", payload["session_id"], wall
        # ASCII JSON (any stdout encoding), printed BEFORE the marker: a failed print must not
        # burn the once-only notice; a failed mark only repeats it next prompt
        sys.stdout.write(json.dumps({"hookSpecificOutput": {"hookEventName": "UserPromptSubmit",
                                                            "additionalContext": text},
                                     "systemMessage": text}) + "\n")
        sys.stdout.flush()
        _mark(root, subdir, name, content)
    except Exception:  # fail-open: a notice is never worth a broken prompt
        return 0
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
