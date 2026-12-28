#!/usr/bin/env python3
"""Automatic broker setup and upgrade, run from hooks (plan 2026-12-28-broker-auto-setup-and-restart, Task 4).

The user's rule (2026-12-28): "users of free agents shouldn't have to run scripts through terminal to set up the
broker ... existing users should pick it up via update without manual steps". So the first session after an install
or an update calls `check()`, which decides with a few file reads and then starts any real work DETACHED:

  * no keep-alive agent yet (or its runner predates this version) -> `fa-broker install-agent`
    (only when Desktop 3P is set up with a usable paid Default: a broker that cannot start would crash-loop);
  * no broker profile written yet, or one pending -> `fa-broker install-profile --when-closed`
    (Desktop open = it stays pending; the runner retries at the next login: "next time Desktop is closed");
  * the running broker is older than this plugin -> `fa-broker-restart.sh --if-stale --wait-idle 600`
    (waits until no request is in flight: "Auto, when idle"), at most once per THROTTLE_S.

Never prints a key; never stops anything itself. FA_BROKER_AUTO=0 turns it all off. Library module: the hooks
`hooks/broker-setup.py` (SessionStart) and `hooks/broker-ensure-running.py` (UserPromptSubmit, staleness only) call it.
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
import time
from pathlib import Path
from typing import Callable, Optional, Sequence

ROOT = Path(__file__).resolve().parent.parent
BIN = ROOT / "bin"
THROTTLE_S = 600.0
Spawn = Callable[[Sequence[str], Path], None]


def _state_dir() -> Path:
    return Path(os.environ.get("FA_BROKER_STATE_DIR") or Path.home() / ".local/state/free-agents/broker")


def _library() -> Path:
    return Path(os.environ.get("FA_BROKER_CONFIG_LIBRARY")
                or Path.home() / "Library/Application Support/Claude-3p/configLibrary")


def own_version() -> Optional[str]:
    try:
        return (ROOT / "VERSION").read_text(encoding="utf-8").strip() or None
    except OSError:
        return None


def running_version(state: Path) -> Optional[str]:
    """The version the running broker was started from (runtime.json "version"); None = unknown (pre-0.105.39)."""
    try:
        v = json.loads((state / "runtime.json").read_text(encoding="utf-8")).get("version")
    except (OSError, ValueError, AttributeError):
        return None
    return v if isinstance(v, str) else None


def spawn_detached(argv: Sequence[str], log: Path) -> None:
    log.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    with open(log, "a") as out:
        subprocess.Popen(list(argv), stdin=subprocess.DEVNULL, stdout=out, stderr=out, start_new_session=True)


def _recent(marker: Path, now: float) -> bool:
    try:
        return now - marker.stat().st_mtime < THROTTLE_S
    except OSError:
        return False


def _touch(marker: Path, now: float) -> None:
    marker.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    marker.touch()
    os.utime(marker, (now, now))


def _paid_default_usable() -> bool:
    """Desktop 3P has a Default entry the broker can use (gateway URL + a credential helper). Heavier: runs only
    when the agent is not installed yet."""
    sys.path.insert(0, str(BIN))
    try:
        import fa_broker
        _, entry = fa_broker.load_default_entry(None)
        fa_broker.paid_gateway_url(entry)
        fa_broker._paid_helper(entry)
        return True
    except Exception:  # any refusal: not a setup the broker can serve, so do nothing
        return False


def _agent_needs_install() -> bool:
    sys.path.insert(0, str(BIN))
    import fa_broker_agent as ag
    try:
        return not ag.plist_path().is_file() or ag.runner_path().read_text(encoding="utf-8") != ag.RUNNER_TEMPLATE
    except OSError:
        return True


def check(*, spawn: Spawn = spawn_detached, now: Optional[float] = None, staleness_only: bool = False) -> str:
    """Decide and launch; '' when nothing was started, else one line for a systemMessage."""
    if os.environ.get("FA_BROKER_AUTO", "1") == "0" or not (BIN / "fa_broker.py").is_file():
        return ""  # opted out, or the portable build (no broker in it)
    now = time.time() if now is None else now
    state = _state_dir()
    marker = state / "auto-restart.at"
    if staleness_only and _recent(marker, now):
        return ""  # the per-prompt path: one stat while the last look is under THROTTLE_S old
    log = state / "auto-setup.log"
    fa_broker = str(BIN / "fa-broker")
    done: list[str] = []
    # agent + profile need Desktop 3P and a usable paid Default (else the agent crash-loops); the restart of an
    # already-running older broker below needs neither (M1 review)
    if not staleness_only and (_library() / "_meta.json").is_file() and (not _agent_needs_install() or _paid_default_usable()):
        if _agent_needs_install():
            spawn([fa_broker, "install-agent"], log)
            done.append("installed the broker's keep-alive agent")
        if not (state / "profile.json").is_file() or (state / "profile-pending").exists():
            spawn([fa_broker, "install-profile", "--when-closed"], log)
            done.append("queued the broker profile (added when Desktop is closed)")
    if not _recent(marker, now) and (state / "state.json").is_file():
        _touch(marker, now)  # looked: the next look is THROTTLE_S away, whatever it found
        mine, theirs = own_version(), running_version(state)
        if mine and theirs != mine:
            spawn(["/bin/bash", str(BIN / "fa-broker-restart.sh"), "--if-stale", "--wait-idle", "600"], log)
            done.append(f"restarting the broker on {mine} once it is idle (it runs {theirs or 'an older version'})")
    if not staleness_only:
        import fa_broker_paid
        moved = fa_broker_paid.take_tier_notice(state)  # "Newest, but tell me" (user 2026-12-28): once per move
        if moved:
            done.append(moved)
    return ("free-agents: " + "; ".join(done) + ".") if done else ""
