#!/usr/bin/env python3
"""superseded-notice.py — UserPromptSubmit hook: keep a revived source and its takeover
successor from driving the same work, in BOTH directions.

Source side, journal path (0.75.0 Task 4): at a turn of session sid, find its wall in the
lineage journal (lineage_root_for(root, sid); newest wall with sid == sid, fallback a wall whose
uuid appears in this transcript — a resumed/forked transcript carries it verbatim). Once per
wall (.revival-classified/<sid> = wall uuid), classify the revival (own key hint vs the wall's,
plus the 00:00 UTC reset): short revival journals `revived` and, with a live successor, shows
the 0.74.5 superseded text plus the `fa-takeover takeback <sid8>` command; true recovery journals
`recovered` (and cancels an open hold) and says the session drives again — the successor learns
it from the journal on its own next turn. The old .launched/notice_for path still runs for
packages with no journal wall (0.74.5 and older).

Successor side (0.75.0 Task 4, replaces the 0.74.6 transcript trigger): a lineage member that
is not the journal's driver, with a driver-moving recovered/launch event newer than its last
notice (.stand-down-noticed/<sid> = that event's ts), is shown the stand-down request (recovered)
or the superseded notice (a newer launch).

Warn-only (user decision 2026-12-06): no automatic action; notices are suggestions, never
orders. Fail-open: every error path exits 0 and prints nothing.

Usage: superseded-notice.py [--help]   (hook payload JSON on stdin)
Env:   FA_TAKEOVER_DIR (takeover root override; invalid => silent), XDG_STATE_HOME, HOME
       (session liveness is read from $HOME/.claude/sessions/*.json),
       ANTHROPIC_AUTH_TOKEN / ANTHROPIC_API_KEY (own key hint: last 4 chars only, never more)
"""
import json
import os
import sys
from datetime import datetime, timezone
from pathlib import Path
from types import ModuleType

USAGE = "usage: superseded-notice.py [--help]   (UserPromptSubmit payload JSON on stdin)"

# Host-only: bin/ exists only in the full plugin, not in portable/ (this hook is not registered
# there). A failed import must fail open, never break the prompt.
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "bin"))
try:
    import fa_capture  # the ONE takeover-root resolver
    import fa_lineage
    import fa_transcript
except Exception:
    fa_capture = None
    fa_lineage = None
    fa_transcript = None


def _bin_mods() -> tuple[ModuleType, ModuleType, ModuleType]:
    """(fa_capture, fa_lineage, fa_transcript), narrowed non-None; raises when bin/ is
    unavailable (portable)."""
    if fa_capture is None or fa_lineage is None or fa_transcript is None:
        raise RuntimeError("fa bin modules unavailable (portable copy has no bin/)")
    return fa_capture, fa_lineage, fa_transcript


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
    """Thin alias: the ONE liveness rule lives in fa_lineage.live_name (integrator ruling 2) —
    any live pid file for the id means alive (a resumed session leaves its old file behind);
    pid <= 0 never counts. Kept under the old name so existing callers/tests keep working."""
    return _bin_mods()[1].live_name(sid, sessions_dir)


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


def _find_wall_and_lineage(root: Path, sid: str, transcript_path):
    """(lineage, events, wall): the session's lineage journal and its wall — the newest wall
    with sid == sid; fallback (§4.1a.1) a wall whose uuid appears in THIS transcript (a
    resumed/forked transcript carries it verbatim), scanning every journal. wall None when the
    session has no wall on record."""
    _fc, fl, ft = _bin_mods()
    lineage = fl.lineage_root_for(root, sid)
    events = fl.read(root, lineage)
    walls = [e for e in events if e.get("kind") == "wall" and e.get("sid") == sid]
    if walls:
        return lineage, events, walls[-1]
    if transcript_path:
        try:
            records, _malformed = ft.load_records(transcript_path)
            uuids = {rec.get("uuid") for _ln, rec in records if rec.get("uuid")}
            for f in sorted((root / "lineage").glob("*.jsonl")):
                for e in fl.read(root, f.stem):
                    if e.get("kind") == "wall" and e.get("uuid") in uuids:
                        return f.stem, fl.read(root, f.stem), e
        except Exception:
            pass
    return lineage, events, None


def _open_holds(events) -> list:
    """tk of every `held` event with no later released/cancelled for that tk."""
    held, closed = [], set()
    for e in events:
        k = e.get("kind")
        if k == "held" and e.get("tk"):
            held.append(e["tk"])
        elif k in ("released", "cancelled") and e.get("tk"):
            closed.add(e["tk"])
    return [t for t in held if t not in closed]


def _last_launch(events):
    for e in reversed(events):
        if e.get("kind") == "launch" and e.get("successor"):
            return e
    return None


def revival_notice(payload, root: Path, sessions_dir: Path, now: datetime):
    """Source side (Task 4): classify this turn's revival against the journal wall, once per
    wall. Returns None when the session has NO journal wall (old packages -> the 0.74.5
    .launched path); else (lineage, text, events_to_append, wall_key, launch_ts) — text is
    None when the wall was already classified or there is nothing to say. Decides only."""
    sid = payload.get("session_id") if isinstance(payload, dict) else None
    if not isinstance(sid, str) or not sid or "/" in sid or sid.startswith("."):
        return None
    lineage, events, wall = _find_wall_and_lineage(root, sid, payload.get("transcript_path"))
    if wall is None:
        return None
    wall_key = str(wall.get("uuid") or wall.get("ts") or "")
    try:
        seen = (root / ".revival-classified" / sid).read_text(encoding="utf-8").strip()
    except OSError:
        seen = ""
    if seen == wall_key:
        last_l = _last_launch(events)
        return lineage, None, [], wall_key, (last_l.get("ts") if last_l else None)
    fl = _bin_mods()[1]
    own = fl.key_hint(os.environ.get("ANTHROPIC_AUTH_TOKEN")
                      or os.environ.get("ANTHROPIC_API_KEY") or "")
    wts = _ts(wall.get("ts"))
    kind = fl.classify_revival(own, wall.get("key_hint") or "", wts, now) \
        if wts is not None else "short_revival"
    last_l = _last_launch(events)
    succ = last_l["successor"] if last_l else None
    succ_name = fl.live_name(succ, sessions_dir) if succ else None
    holds = _open_holds(events)
    parts, to_append = [], []
    if kind == "true_recovery":
        why = "new key" if (own and wall.get("key_hint") and own != wall["key_hint"]) else "budget reset"
        to_append.append({"kind": "recovered", "sid": sid, "why": why})
        for tk in holds:
            to_append.append({"kind": "cancelled", "tk": tk, "why": "recovered"})
        text = f"This session is working again ({why}) and is the driver again."
        if succ and succ_name:
            # Task 6: deliver(root, lineage, succ, "standdown", text) here
            text += f" Its successor {succ[:8]} was asked to stand down."
        parts.append("⚠️ free-agents: " + text)
    else:
        to_append.append({"kind": "revived", "sid": sid, "class": "short"})
        if last_l is not None and succ_name:
            parts.append(
                f"⚠️ free-agents: this session ({sid[:8]}) hit a budget wall and was SUPERSEDED — "
                f"takeover {last_l.get('tk')} launched a successor {last_l['successor'][:8]} "
                f"({_age(last_l.get('ts'), now)}), which is alive ({succ_name}). Before acting, "
                f"check what the successor already did — {root / str(last_l.get('tk')) / 'handoff.md'} "
                f"and the repo's git log — and coordinate with it (SendMessage if it is alive) so the "
                f"two sessions do not drive the same work. If this resume was deliberate, you can "
                f"take control back with: fa-takeover takeback {sid[:8]}.")
        if holds:
            parts.append("Your budget key is nearly used up (an early stop happened). "
                         "Committing your work now would be a good idea.")
        if own == "":
            parts.append("(The key this session uses could not be read.)")
    text = " ".join(parts) if parts else None
    return lineage, text, to_append, wall_key, (last_l.get("ts") if last_l else None)


def successor_notice(payload, root: Path, sessions_dir: Path, now: datetime):
    """Successor side (Task 4, journal-only — replaces slice-1's transcript trigger): when THIS
    session is a lineage member but not the driver, and the driver-moving recovered/launch event
    is newer than this session's last notice, return (text, event_ts), else None. The stand-down
    reaches the successor through the journal (integrator ruling 1). Decides only."""
    sid = payload.get("session_id") if isinstance(payload, dict) else None
    if not isinstance(sid, str) or not sid or "/" in sid or sid.startswith("."):
        return None
    fl = _bin_mods()[1]
    lineage = fl.lineage_root_for(root, sid)
    events = fl.read(root, lineage)
    if sid not in fl.members(events):
        return None
    drv = fl.driver(events)
    if not drv or drv == sid:
        return None
    moving = None
    for e in events:
        if e.get("kind") == "launch" and e.get("successor") == drv:
            moving = e
        elif e.get("kind") == "recovered" and e.get("sid") == drv:
            moving = e
    if moving is None:
        return None
    ts = str(moving.get("ts") or "")
    try:
        seen = (root / ".stand-down-noticed" / sid).read_text(encoding="utf-8").strip()
    except OSError:
        seen = ""
    if seen == ts:
        return None
    if moving.get("kind") == "recovered":
        why = moving.get("why") or "recovered"
        text = (f"⚠️ free-agents: Your source session {drv[:8]} is working again ({why}). "
                f"Please stop driving the branch: keep your work committed, then wait for instructions.")
    else:
        succ = moving.get("successor") or drv
        name = fl.live_name(succ, sessions_dir)
        state = f"alive: {name}" if name else "ended"
        text = (f"⚠️ free-agents: this session ({sid[:8]}) is superseded — a newer session {succ[:8]} "
                f"({state}) now drives the takeover lineage (takeover {moving.get('tk')}, "
                f"{_age(moving.get('ts'), now)}). Before acting, check what it already did — "
                f"{root / str(moving.get('tk')) / 'handoff.md'} and the repo's git log — and "
                f"coordinate with it so the two sessions do not drive the same work.")
    return text, ts


def _emit(text: str) -> None:
    """ASCII JSON on stdout, printed BEFORE any marker/journal write: a failed print must not
    burn the once-only notice."""
    sys.stdout.write(json.dumps({"hookSpecificOutput": {"hookEventName": "UserPromptSubmit",
                                                        "additionalContext": text},
                                 "systemMessage": text}) + "\n")
    sys.stdout.flush()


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
        fc, fl, _ft = _bin_mods()
        root = fc.default_root()
        payload = json.loads(sys.stdin.read() or "null")
        sessions = Path.home() / ".claude" / "sessions"
        now = datetime.now(timezone.utc)
        sid = payload.get("session_id") if isinstance(payload, dict) else None
        if not isinstance(sid, str) or not sid:
            return 0
        # one notice per turn; the journal path wins — the 0.74.5 .launched path runs only
        # when the session has no journal wall (old packages)
        hit = revival_notice(payload, root, sessions, now)
        if hit is not None:
            lineage, text, to_append, wall_key, launch_ts = hit
            if text:
                _emit(text)  # printed BEFORE the journal write and the markers
            for ev in to_append:
                fl.append(root, lineage, ev)
            _mark(root, ".revival-classified", sid, wall_key)
            if text and launch_ts:
                _mark(root, ".stand-down-noticed", sid, launch_ts)
            if text:
                return 0
        else:
            old = notice_for(payload, root, sessions, now)
            if old is not None:
                text, tk = old
                _emit(text)
                _mark(root, ".superseded-noticed", sid, tk)
                return 0
        sd = successor_notice(payload, root, sessions, now)
        if sd is not None:
            text, ts = sd
            _emit(text)
            _mark(root, ".stand-down-noticed", sid, ts)
    except Exception:  # fail-open: a notice is never worth a broken prompt
        return 0
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
