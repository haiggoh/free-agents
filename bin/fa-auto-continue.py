#!/usr/bin/env python3
"""fa-auto-continue — wake a walled session after keyswitch switched its key.

`budget-wall-capture.py` spawns `fa-auto-continue.py run …` (detached) when joyia-keyswitch answers
`swapped` for a budget wall. It waits out the key helper's TTL, then sends the walled session ONE
"continue" message through a one-shot headless FREE-lane messenger session (`remote-session.sh
<lane> … -p`, which calls SendMessage), so the walled turn resumes on the new key without anyone
typing. User decision 2026-12-24 ("Build auto-continue"); measured the same night: a running Desktop
session continued in the same process on its next input after a swap (748a88f9, 00:35Z).

It sends nothing when: this wall id was already handled (one claim per wall), the verdict file is not
`swapped`, the walled session has answered since the wall (a real assistant record after it), or the
session is no longer alive. Delivery is PROVEN by the message's nonce landing in the walled
transcript, never by a lane's exit code. When every lane fails it posts one notice and logs MISSED.

Usage: fa-auto-continue.py run --session SID --wall-id WALL_ID --transcript PATH
       fa-auto-continue.py --help
Exit:  0 sent / nothing to do, 1 every lane failed, 2 usage or invalid override.
Env:   FA_AUTO_CONTINUE_DELAY_S   wait before sending (default 75 = helper TTL 60 s + margin; 0-600)
       FA_AUTO_CONTINUE_CONFIRM_S how long to wait for the nonce in the transcript per lane (default
                                  60; 1-600)
       FA_AUTO_CONTINUE_LANES     comma-separated free lanes, tried in order (default
                                  nvidia-glm53,gemini-3.8-flash)
       FA_AUTO_CONTINUE_LAUNCHER  messenger launcher (default bin/remote-session.sh; must be executable)
       FA_AUTO_CONTINUE=0         no continue message (the watchdog may still run)
       FA_SWAP_WATCHDOG=0         no watchdog (default 1): with no real reply FA_SWAP_WATCHDOG_S
                                  (default 300; 0-7200) after the wall, the kept spool is replayed
                                  as a takeover (budget-wall-capture.py --watchdog-replay)
       FA_SWAP_WATCHDOG_REPLAY    replay command override (must be executable; tests)
       KEYSWITCH_CONFIG_DIR, FA_TAKEOVER_DIR, FA_NOTIFY_SINK, HOME (session records)
Every override that is SET but invalid aborts with exit 2 naming it.
"""
from __future__ import annotations

import argparse
import json
import os
import secrets
import subprocess
import sys
import tempfile
import time
from datetime import datetime, timezone
from pathlib import Path

BIN = Path(__file__).resolve().parent
sys.path.insert(0, str(BIN))

DEFAULT_LANES = "nvidia-glm53,gemini-3.8-flash"
LANE_TIMEOUT_S = 300  # one messenger run (measured 61 s on GLM 5.3, 2026-12-24)


class Invalid(ValueError):
    pass


def _num_env(name: str, default: float, lo: float, hi: float) -> float:
    raw = os.environ.get(name)
    if raw is None or raw == "":
        return default
    try:
        val = float(raw)
    except ValueError:
        raise Invalid(f"{name}={raw!r} is not a number of seconds") from None
    if not lo <= val <= hi:
        raise Invalid(f"{name}={raw!r} must be between {lo:g} and {hi:g}")
    return val


def _settings() -> dict:
    lanes_raw = os.environ.get("FA_AUTO_CONTINUE_LANES")
    lanes = [x.strip() for x in (lanes_raw if lanes_raw is not None else DEFAULT_LANES).split(",")
             if x.strip()]
    if not lanes:
        raise Invalid(f"FA_AUTO_CONTINUE_LANES={lanes_raw!r} names no lane")
    launcher = os.environ.get("FA_AUTO_CONTINUE_LAUNCHER") or str(BIN / "remote-session.sh")
    if not (os.path.isfile(launcher) and os.access(launcher, os.X_OK)):
        raise Invalid(f"FA_AUTO_CONTINUE_LAUNCHER={launcher!r} is not an executable file")
    flags = {}
    for name in ("FA_AUTO_CONTINUE", "FA_SWAP_WATCHDOG"):
        raw = os.environ.get(name) or "1"
        if raw not in ("0", "1"):
            raise Invalid(f"{name}={raw!r} must be 0 or 1")
        flags[name] = raw == "1"
    replay_raw = os.environ.get("FA_SWAP_WATCHDOG_REPLAY")
    if replay_raw and not (os.path.isfile(replay_raw) and os.access(replay_raw, os.X_OK)):
        raise Invalid(f"FA_SWAP_WATCHDOG_REPLAY={replay_raw!r} is not an executable file")
    replay = ([replay_raw] if replay_raw
              else [sys.executable, str(BIN / "budget-wall-capture.py"), "--watchdog-replay"])
    return {"delay": _num_env("FA_AUTO_CONTINUE_DELAY_S", 75.0, 0, 600),
            "confirm": _num_env("FA_AUTO_CONTINUE_CONFIRM_S", 60.0, 1, 600),
            "watchdog_s": _num_env("FA_SWAP_WATCHDOG_S", 300.0, 0, 7200),
            "continue": flags["FA_AUTO_CONTINUE"], "watchdog": flags["FA_SWAP_WATCHDOG"],
            "replay": replay, "lanes": lanes, "launcher": launcher}


def _root() -> Path:
    import fa_capture
    return Path(fa_capture.default_root()) / "auto-continue"


def _log(root: Path, msg: str) -> None:
    root.mkdir(parents=True, exist_ok=True)
    ts = datetime.now(timezone.utc).isoformat(timespec="seconds").replace("+00:00", "Z")
    with open(root / "auto-continue.log", "a", encoding="utf-8") as fh:
        fh.write(f"{ts} {msg}\n")


def _claim(root: Path, wall_id: str) -> bool:
    d = root / "claims"
    d.mkdir(parents=True, exist_ok=True)
    try:
        os.close(os.open(d / wall_id.replace("/", "_"), os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600))
        return True
    except FileExistsError:
        return False


def _verdict(wall_id: str) -> dict:
    cfg = os.environ.get("KEYSWITCH_CONFIG_DIR") or str(Path.home() / ".config" / "joyia-keyswitch")
    try:
        d = json.loads((Path(cfg) / "verdicts" / wall_id).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return d if isinstance(d, dict) else {}


def _address(sid: str):
    """`uds:<socket>` (else the display name) of the LIVE session with this id, else None."""
    for f in (Path.home() / ".claude" / "sessions").glob("*.json"):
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
        sock = d.get("messagingSocketPath")
        return f"uds:{sock}" if sock else (d.get("name") or None)
    return None


def _answered(transcript: str, wall_id: str = "") -> bool:
    import fa_transcript
    tail = wall_id.rsplit("-", 1)[-1]  # wall ids are <session>-<wall line> (or -stop): judge OUR wall
    return bool(fa_transcript.recovered_after_wall(transcript, int(tail) if tail.isdigit() else None)[0])


def _delivered(transcript: str, nonce: str) -> bool:
    try:
        return f"auto-continue {nonce}" in Path(transcript).read_text(encoding="utf-8", errors="replace")
    except OSError:
        return False


def _brief(to: str, key: str, nonce: str) -> str:
    text = (f"Your budget wall is healed: the key-rotation helper switched the key to {key}. Continue the task "
            f"you were doing when the wall hit, from where it stopped. [auto-continue {nonce}]")
    return ("You are a one-shot messenger. Do exactly this and nothing else:\n"
            f'1. Call the SendMessage tool once with to = "{to}" and message = "{text}"\n'
            "2. Print the SendMessage tool result verbatim as your final answer. Run no other tool.\n")


def _send_once(st: dict, lane: str, to: str, key: str, transcript: str) -> bool:
    nonce = secrets.token_hex(6)
    with tempfile.TemporaryDirectory(prefix="fa-auto-continue-") as tmp:
        prompt = Path(tmp) / "brief.md"
        prompt.write_text(_brief(to, key, nonce), encoding="utf-8")
        try:
            subprocess.run([st["launcher"], lane, "--result-file", str(Path(tmp) / "result.json"),
                            "--prompt-file", str(prompt), "--", "-p", "--output-format", "json"],
                           cwd=tmp, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                           stderr=subprocess.DEVNULL, timeout=LANE_TIMEOUT_S, check=False)
        except (OSError, subprocess.TimeoutExpired):
            pass  # judged below by the nonce, like any other failure
        deadline = time.monotonic() + st["confirm"]
        while True:
            if _delivered(transcript, nonce):
                return True
            if time.monotonic() >= deadline:
                return False
            time.sleep(0.5)


def run(sid: str, wall_id: str, transcript: str) -> int:
    st = _settings()  # validate overrides BEFORE claiming, so a bad config does not burn the wall
    root = _root()
    t0 = time.monotonic()
    if not _claim(root, wall_id):
        _log(root, f"{wall_id}: already handled — nothing sent")
        return 0
    # QC D1: the claim comes first (it is the dedupe); this line shows a claim whose run died mid-wait
    _log(root, f"{wall_id}: claimed — waiting {st['delay']:g} s for the key helper")
    time.sleep(st["delay"])
    verdict = _verdict(wall_id)
    if verdict.get("verdict") != "swapped":
        _log(root, f"{wall_id}: verdict {verdict.get('verdict')!r} is not 'swapped' — nothing sent")
        return 0
    key = str(verdict.get("key") or "?")
    rc, sent_at = _continue(st, root, sid, wall_id, transcript, key) if st["continue"] else (0, None)
    if st["watchdog"]:
        # review 2026-12-28 P2-4: a delivered continue is a fresh attempt — the session gets the full
        # window from the moment it was woken, else a late delivery meant an instant takeover on top
        rc = max(rc, _watchdog(st, root, sid, wall_id, transcript, key, t0 if sent_at is None else sent_at))
    return rc


def _continue(st: dict, root: Path, sid: str, wall_id: str, transcript: str, key: str) -> tuple[int, float | None]:
    """(exit code, monotonic time of the last delivery attempt, or None when no lane ran). A MISSED
    attempt counts too: its message can land after the confirm window and wake the session, which
    then needs the full watchdog window (QC 2026-12-28)."""
    tried_at = None
    # Loop guard (2026-12-24): a continue that reached a process still holding the OLD key walls
    # again under a new wall id but the same verdict key — one attempt per session per new key.
    if not _claim(root, f"key-{sid}-{key}"):
        _log(root, f"{wall_id}: a continue for key {key} was already sent to session {sid[:8]} — nothing sent")
        return 0, None
    for lane in st["lanes"]:
        if _answered(transcript, wall_id):
            _log(root, f"{wall_id}: the session answered after its wall — nothing sent")
            return 0, None
        to = _address(sid)
        if to is None:
            _log(root, f"{wall_id}: session {sid[:8]} is not alive — nothing sent")
            return 0, None
        if _send_once(st, lane, to, key, transcript):
            _log(root, f"{wall_id}: SENT continue via {lane}")
            return 0, time.monotonic()
        tried_at = time.monotonic()
        _log(root, f"{wall_id}: lane {lane} did not deliver")
    _log(root, f"{wall_id}: MISSED — no lane delivered the continue message")
    import fa_notify
    fa_notify.notify("free-agents: auto-continue missed",
                     f"Key switched, but no free lane could wake session {sid[:8]} — send it any "
                     f"message to continue.", caller="fa-auto-continue")
    return 1, tried_at


def _watchdog(st: dict, root: Path, sid: str, wall_id: str, transcript: str, key: str, t0: float) -> int:
    """User 2026-12-24 "Build the watchdog": no real reply within FA_SWAP_WATCHDOG_S of the wall (or of a
    delivered continue, whichever is later) =
    the swap did not reach the running process (measured: it can keep the old key for hours) ->
    the takeover an unswapped wall would have got, through budget-wall-capture's own path."""
    left = st["watchdog_s"] - (time.monotonic() - t0)
    if left > 0:
        time.sleep(left)
    kept = root / "watch" / f"{wall_id}.json"
    why = None
    if _answered(transcript, wall_id):
        why = "the session recovered, no takeover"
    elif _address(sid) is None:
        why = f"session {sid[:8]} is gone, no takeover"
    elif not _claim(root, f"watchdog-{sid}-{key}"):
        why = f"already fired for session {sid[:8]} on key {key}"
    if why:
        _log(root, f"{wall_id}: watchdog — {why}")
        kept.unlink(missing_ok=True)  # the kept payload holds the last assistant message
        return 0
    import fa_notify
    if not kept.is_file():
        _log(root, f"{wall_id}: WATCHDOG MISSED — no kept spool at {kept}")
        fa_notify.notify("free-agents: swapped wall watchdog",
                         f"Session {sid[:8]} made no reply after its key switch and no takeover could "
                         f"be launched (no kept spool) — type a message in it to continue.",
                         caller="fa-auto-continue")
        return 1
    try:
        r = subprocess.run(st["replay"] + [str(kept)], stdin=subprocess.DEVNULL,
                           stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=600, check=False)
        rc = r.returncode
    except (OSError, subprocess.TimeoutExpired) as e:
        rc = repr(e)
    _log(root, f"{wall_id}: WATCHDOG FIRED — no reply {st['watchdog_s']:g} s after the switch to {key}; "
               f"takeover replay exit {rc}")
    fa_notify.notify("free-agents: swapped wall watchdog",
                     f"Session {sid[:8]} made no reply after its key switch to {key} — a takeover "
                     f"successor was requested (replay exit {rc}).", caller="fa-auto-continue")
    return 0 if rc == 0 else 1


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(prog="fa-auto-continue.py", description=__doc__.split("\n\n")[0],
                                 epilog=__doc__.split("Usage:")[1], formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    r = sub.add_parser("run", help="wait, re-check, then send one continue message")
    r.add_argument("--session", required=True)
    r.add_argument("--wall-id", required=True)
    r.add_argument("--transcript", required=True)
    args = ap.parse_args(argv)
    try:
        return run(args.session, args.wall_id, args.transcript)
    except Invalid as e:
        print(f"fa-auto-continue: {e}", file=sys.stderr)
        # QC D6: detached, stderr goes nowhere — leave the error where the user can find it
        try:
            _log(_root(), f"{args.wall_id}: CONFIG ERROR {e} — nothing sent")
            import fa_notify
            fa_notify.notify("free-agents: auto-continue misconfigured",
                             f"{e} — session {args.session[:8]} was not woken; send it any message.",
                             caller="fa-auto-continue")
        except Exception as e2:  # the config error itself is already on stderr
            print(f"fa-auto-continue: could not record the config error: {e2!r}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
