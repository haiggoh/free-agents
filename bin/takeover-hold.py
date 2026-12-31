#!/usr/bin/env python3
"""takeover-hold.py — hold a budget-wall takeover until the wall looks premature.

A wall whose key is still in use by ANOTHER session today is more likely an early stop
(a retry loop, an aborted request) than a real budget wall. Launching immediately wastes
a successor; waiting forever starves a real wall. So the package is held and released when
either no snapshotted session's spend rises for FA_HOLD_QUIET_S, or FA_HOLD_CAP_S elapses
from the FIRST wall of this hold — whichever comes first. A newer wall of the same source
during the hold releases ITS package with the cap unchanged; a `cancelled` event (Task 4:
the source truly recovered) ends the hold with no release.

`run_hold` is the seam: now / sleep / release are injected, so the tests never sleep and
never open a window. `release_hold` is shared with budget-wall-capture's backstop.

Usage: takeover-hold.py --hold LINEAGE_ROOT TAKEOVER_ID   (stdio -> <root>/hold.log)
       takeover-hold.py --await-ack LINEAGE_ROOT DELTA_ID  (0.75.0 Task 6: wait FA_DELTA_ACK_S
       for ack{delta_id}; none -> superseded{by:"pending"} + force-launch of the newest package)
Env:   FA_TAKEOVER_DIR (takeover root; invalid aborts loudly),
       FA_COST_LEDGER_DIR (default ~/.claude/cost-ledger; set-but-relative aborts loudly),
       FA_HOLD_POLL_S (default 30), FA_HOLD_QUIET_S (300), FA_HOLD_CAP_S (600) — positive
       integers; a SET but invalid value aborts loudly (exit 2), never a silent default.
"""
from __future__ import annotations

import subprocess
import sys
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import fa_capture
import fa_lineage as fl

USAGE = ("usage: takeover-hold.py --hold LINEAGE_ROOT TAKEOVER_ID\n"
         "       takeover-hold.py --await-ack LINEAGE_ROOT DELTA_ID\n"
         "  --hold: polls the cost ledger and releases the hold when the other sessions go quiet\n"
         "(FA_HOLD_QUIET_S) or the cap elapses from the first wall (FA_HOLD_CAP_S).\n"
         "  --await-ack: waits FA_DELTA_ACK_S for ack{delta_id}; none -> superseded + force-launch.\n"
         "Env: FA_TAKEOVER_DIR, FA_COST_LEDGER_DIR, FA_HOLD_POLL_S, FA_HOLD_QUIET_S, FA_HOLD_CAP_S,\n"
         "     FA_DELTA_ACK_S")


def utcnow() -> datetime:
    return datetime.now(timezone.utc)


def tunables() -> dict:
    """The hold's tunables (fa_lineage owns the parsing so every caller validates alike)."""
    return fl.hold_tunables()


def _today(at: datetime) -> str:
    return at.strftime("%Y-%m-%d")


def _target(root, lineage, tk) -> str:
    """The newest walled package: a wall that arrived during the hold supersedes the held one,
    with the hold's cap unchanged (ruling 6)."""
    return fl.newest_tk(fl.read(root, lineage)) or tk


def _observe(ledger_dir, today, snapshot, seen) -> bool:
    """Compare the ledger against the LAST SEEN cumulative per snapshotted session: True when
    any rose (still spending -> the quiet clock restarts), updating `seen` in place.
    A bad/unreadable ledger is no evidence, never a crash (the detached watcher must survive)."""
    try:
        ledger = fl.read_ledger(ledger_dir, today)
    except ValueError:
        return False
    rose = False
    for sid in snapshot:
        cur = ledger.get(sid)
        if cur is None:
            continue  # the session wrote nothing today (or rolled over): not activity
        if cur[0] > seen.get(sid, snapshot[sid]):
            rose = True
        seen[sid] = cur[0]
    return rose


def release_hold(root, lineage, tk, why, target=None, *, run=None):
    """The ONE release: journal `released{tk, why}` then `fa-takeover auto <target> --released`.

    target defaults to the newest walled package (a newer wall during the hold releases ITS
    package). The watcher calls this with why="quiet"/"cap"; the SessionStart backstop with
    why="backstop", so a hold never depends on this process having survived.
    """
    target = target or fl.newest_tk(fl.read(root, lineage)) or tk
    fl.append(root, lineage, {"kind": "released", "tk": tk, "why": why, "launched": target})
    try:
        (run or subprocess.run)(
            [sys.executable, str(Path(__file__).resolve().parent / "fa-takeover"),
             "auto", target, "--released"], capture_output=True, text=True, timeout=60)
    except Exception:
        pass  # fail-open: the journal holds the decision; the next wall retries the launch
    return target


def run_hold(root, lineage, tk, *, now=None, sleep=None, release=None):
    """Poll until the hold ends; returns why ("quiet"/"cap"), "cancelled", or "no-hold"."""
    now = now or utcnow
    sleep = sleep or time.sleep
    release = release or release_hold
    t = tunables()
    events = fl.read(root, lineage)
    hold = next((e for e in reversed(events)
                 if e.get("kind") == "held" and e.get("tk") == tk), None)
    if hold is None:
        return "no-hold"
    cap_at = fl.parse_ts(hold.get("cap_at")) or now()
    snapshot = hold.get("snapshot") or {}
    seen = dict(snapshot)  # the hold-time baseline; updated every poll
    ledger_root = fl.ledger_dir()
    last_active = now()
    while True:
        sleep(t["poll"])
        at = now()
        if any(e.get("kind") == "cancelled" and e.get("tk") == tk
               for e in fl.read(root, lineage)):
            return "cancelled"
        if _observe(ledger_root, _today(at), snapshot, seen):
            last_active = at  # still in use: the quiet clock restarts from now
        if at >= cap_at:
            release(root, lineage, tk, "cap", _target(root, lineage, tk))
            return "cap"
        if (at - last_active).total_seconds() >= t["quiet"]:
            release(root, lineage, tk, "quiet", _target(root, lineage, tk))
            return "quiet"


def run_await_ack(root, lineage, delta_id, *, now=None, sleep=None, run=None):
    """0.75.0 Task 6: wait FA_DELTA_ACK_S for ack{delta_id}. None -> ack the pending
    deltas to it (ack-on-supersede), append superseded{to, by:"pending"} and run
    `fa-takeover auto <newest tk> --released --force-launch` (S2). Returns "acked" | "timeout"."""
    now = now or utcnow
    sleep = sleep or time.sleep
    t = tunables()
    deadline = now() + timedelta(seconds=t["ack"])
    while now() < deadline:
        sleep(t["poll"])
        if any(e.get("kind") == "ack" and e.get("delta_id") == delta_id
               for e in fl.read(root, lineage)):
            return "acked"
    events = fl.read(root, lineage)
    to = next((e.get("to") for e in reversed(events)
               if e.get("kind") == "delta" and e.get("delta_id") == delta_id), None)
    if to:
        fl.append(root, lineage, {"kind": "superseded", "sid": to, "by": "pending"})
        fl.ack_pending_deltas(root, lineage, to)
    tk = fl.newest_tk(events) or ""
    (run or subprocess.run)([sys.executable, str(Path(__file__).resolve().parent / "fa-takeover"),
                             "auto", tk, "--released", "--force-launch"],
                            capture_output=True, text=True, timeout=60)
    return "timeout"


def main(argv) -> int:
    argv = list(argv)
    if argv and argv[0] in ("-h", "--help"):
        print((__doc__ or USAGE).strip())
        return 0
    # Arguments BEFORE any side effect: probing this tool must not claim a hold or spawn.
    if len(argv) == 3 and argv[0] == "--hold":
        mode, a, b = "hold", argv[1], argv[2]
    elif len(argv) == 3 and argv[0] == "--await-ack":
        mode, a, b = "await-ack", argv[1], argv[2]
    else:
        print(f"takeover-hold.py: unknown arguments: {' '.join(argv)}\n{USAGE}", file=sys.stderr)
        return 2
    try:
        fl.hold_tunables()
        fl.ledger_dir()
    except ValueError as e:
        print(f"takeover-hold.py: {e}\n{USAGE}", file=sys.stderr)
        return 2
    try:
        root = fa_capture.default_root()
    except ValueError as e:
        print(f"takeover-hold.py: {e}\n{USAGE}", file=sys.stderr)
        return 2
    root.mkdir(parents=True, exist_ok=True)  # a detached watcher must not die on a missing dir
    log = open(root / "hold.log", "a", encoding="utf-8")
    try:
        if mode == "hold":
            run_hold(root, a, b)       # the outcome is journalled; the exit code carries nothing
        else:
            run_await_ack(root, a, b)
    finally:
        log.close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))