#!/usr/bin/env python3
"""fa_lineage.py — takeover lineage journal: who walled, who was launched, who drives.

One append-only JSONL journal per lineage at <takeover root>/lineage/<root-sid>.jsonl.
It is INFORMATION, never a lock: the guarantee lives in the launch gate (fa-takeover auto),
which folds this journal with driver(). Every line is written with ONE os.write on an
O_APPEND fd (< PIPE_BUF), so concurrent writers never interleave; a truncated or garbage
line is skipped on read and never blocks a launch.

Usage: fa_lineage.py [--help] | show ROOT_SID   (prints the ## Lineage section, read-only)
Env:   FA_TAKEOVER_DIR (takeover root override; invalid aborts loudly), XDG_STATE_HOME, HOME
       (session liveness: $HOME/.claude/sessions/*.json)
"""
from __future__ import annotations

import json
import os
import re
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

USAGE = "usage: fa_lineage.py [--help] | show ROOT_SID"
MAX_LINE_BYTES = 4000  # < PIPE_BUF (4096 on macOS): one write stays atomic under O_APPEND
_WALL_HINT = re.compile(r"\(sk-\.\.\.([A-Za-z0-9]{4})\)")


def _now_z() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds").replace("+00:00", "Z")


def journal_path(root, lineage_root: str) -> Path:
    return Path(root) / "lineage" / f"{lineage_root}.jsonl"


def append(root, lineage_root: str, event: dict) -> dict:
    """Append one event (adds "ts" when absent). One os.write; file 0600, dir 0700.
    An encoded line over MAX_LINE_BYTES raises ValueError (nothing written)."""
    ev = dict(event)
    ev.setdefault("ts", _now_z())
    data = (json.dumps(ev, ensure_ascii=True, sort_keys=True) + "\n").encode("ascii")
    if len(data) > MAX_LINE_BYTES:
        raise ValueError(f"lineage event too large ({len(data)} bytes > {MAX_LINE_BYTES})")
    p = journal_path(root, lineage_root)
    p.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    os.chmod(p.parent, 0o700)
    fd = os.open(str(p), os.O_WRONLY | os.O_APPEND | os.O_CREAT, 0o600)
    try:
        os.write(fd, data)
    finally:
        os.close(fd)
    return ev


def read(root, lineage_root: str) -> list:
    """Every parseable dict line in order; garbage/truncated lines skipped; missing file -> []."""
    try:
        raw = journal_path(root, lineage_root).read_bytes()
    except OSError:
        return []
    out = []
    for line in raw.decode("utf-8", "replace").splitlines():
        try:
            ev = json.loads(line)
        except ValueError:
            continue
        if isinstance(ev, dict):
            out.append(ev)
    return out


def driver(events):
    """Fold: launch -> successor; recovered -> sid; the first wall sets the walled sid when
    nothing earlier did. Nothing else moves it."""
    d = None
    for ev in events:
        k = ev.get("kind")
        if k == "launch" and ev.get("successor"):
            d = ev["successor"]
        elif k == "recovered" and ev.get("sid"):
            d = ev["sid"]
        elif k == "wall" and d is None and ev.get("sid"):
            d = ev["sid"]
    return d


def gate(events, walled_sid: str, is_alive):
    """The launch decision: ("deliver", driver) iff the lineage's driver is a sid other than the
    walled one AND is alive; else ("launch", None). A closed successor never blocks a launch."""
    d = driver(events)
    if d and d != walled_sid and is_alive(d):
        return "deliver", d
    return "launch", None


def members(events) -> list:
    """Every sid named by wall / launch / recovered, first-seen order."""
    seen = []
    for ev in events:
        k = ev.get("kind")
        sid = ev.get("successor") if k == "launch" else ev.get("sid") if k in ("wall", "recovered") else None
        if isinstance(sid, str) and sid and sid not in seen:
            seen.append(sid)
    return seen


def lineage_root_for(root, source_sid: str) -> str:
    """The lineage a session belongs to: the journal whose `launch` names it as successor,
    else its own id (it is a root)."""
    try:
        files = sorted((Path(root) / "lineage").glob("*.jsonl"))
    except OSError:
        files = []
    for f in files:
        for ev in read(root, f.stem):
            if ev.get("kind") == "launch" and ev.get("successor") == source_sid:
                return f.stem
    return source_sid


def key_hint(token: str) -> str:
    """Last 4 characters of a token — never more (cost-tracker key_identity rule)."""
    return token[-4:] if isinstance(token, str) and len(token) >= 8 else ""


def wall_key_hint(wall_text: str) -> str:
    m = _WALL_HINT.search(wall_text or "")
    return m.group(1) if m else ""


def reset_passed(wall_ts: datetime, now: datetime, propagation_min: int = 10) -> bool:
    """now >= the first 00:00 UTC strictly after the wall + propagation_min."""
    w = wall_ts.astimezone(timezone.utc)
    midnight = datetime(w.year, w.month, w.day, tzinfo=timezone.utc) + timedelta(days=1)
    return now.astimezone(timezone.utc) >= midnight + timedelta(minutes=propagation_min)


def classify_revival(own_hint: str, wall_hint: str, wall_ts, now) -> str:
    if reset_passed(wall_ts, now) or (own_hint and wall_hint and own_hint != wall_hint):
        return "true_recovery"
    return "short_revival"


def live_name(sid, sessions_dir: Path):
    """Name of a live session with this id, else None (copied from 0.74.5's _live_name, the ONE
    liveness rule): ANY live pid file for the id means alive; pid <= 0 never counts."""
    if not sid:
        return None
    try:
        files = list(Path(sessions_dir).glob("*.json"))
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


def render_lineage_section(events, is_alive) -> str:
    """Markdown `## Lineage`: one row per member, then one line per event."""
    drv = driver(events)
    parent, role, last_wall = {}, {}, None
    for ev in events:
        k = ev.get("kind")
        if k == "wall" and ev.get("sid"):
            last_wall = ev["sid"]
            role.setdefault(ev["sid"], "source")
        elif k == "launch" and ev.get("successor"):
            role.setdefault(ev["successor"], "successor")
            parent.setdefault(ev["successor"], last_wall)
    rows = ["## Lineage", "",
            "Every session below belongs to ONE takeover lineage. Only the driver should drive the work.",
            "", "| session | role | parent | state | |", "|---|---|---|---|---|"]
    for sid in members(events):
        par = parent.get(sid)
        rows.append(f"| {sid[:8]} | {role.get(sid, 'source')} | {par[:8] if par else '-'} | "
                    f"{'alive' if is_alive(sid) else 'ended'} | {'<- driver' if sid == drv else ''} |")
    rows += ["", "History:"]
    for ev in events:
        rest = ", ".join(f"{k}={str(v)[:8] if k in ('sid', 'successor', 'to', 'by') else v}"
                         for k, v in sorted(ev.items()) if k not in ("kind", "ts", "line"))
        rows.append(f"- {ev.get('ts', '?')} {ev.get('kind', '?')} {rest}".rstrip())
    return "\n".join(rows) + "\n"


def main(argv) -> int:
    if not argv or argv[0] in ("-h", "--help"):
        if argv:
            print((__doc__ or USAGE).strip())
            return 0
        print(USAGE, file=sys.stderr)
        return 2
    if argv[0] != "show" or len(argv) != 2:
        print(f"fa_lineage.py: unknown arguments: {' '.join(argv)}\n{USAGE}", file=sys.stderr)
        return 2
    sys.path.insert(0, str(Path(__file__).resolve().parent))
    import fa_capture
    try:
        root = fa_capture.default_root()
    except ValueError as e:
        print(f"fa_lineage.py: {e}", file=sys.stderr)
        return 2
    sessions = Path(os.environ.get("HOME") or Path.home()) / ".claude" / "sessions"
    print(render_lineage_section(read(root, argv[1]), lambda s: live_name(s, sessions) is not None), end="")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
