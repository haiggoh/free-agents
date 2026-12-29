#!/usr/bin/env python3
"""broker-ensure-running.py — UserPromptSubmit hook: if the Desktop broker's PAID front is down, start it again
before the typed request reaches it (S1 guard (b), user 2026-12-23 "both is good"; the keep-alive agent is guard (a)).

Work per prompt: ONE read of the broker's state.json and ONE 100 ms connect to its port — no file scans. When the
front does not answer and the broker was not stopped on purpose (`fa-broker stop` removes state.json / marks it
stopping), it launches `fa_broker.py start` DETACHED and returns at once; `start` respawns only the front and keeps a
live LiteLLM. A restart already in flight (marker < 30 s old) is not started twice. Prints one systemMessage when
it restarts; silent otherwise. Fail-open: every error path exits 0 and prints nothing.

Usage: broker-ensure-running.py [--help]   (UserPromptSubmit payload JSON on stdin; not read)
Env:   FA_BROKER_STATE_DIR  the broker state dir (default ~/.local/state/free-agents/broker), same as fa-broker
       FA_BROKER_ENSURE     0 = never act (default 1)
"""
import json
import os
import socket
import subprocess
import sys
import time
from pathlib import Path

USAGE = "usage: broker-ensure-running.py [--help]   (UserPromptSubmit payload JSON on stdin)"
INFLIGHT_S = 30.0
BROKER = Path(__file__).resolve().parent.parent / "bin" / "fa_broker.py"


def _state_dir() -> Path:
    return Path(os.environ.get("FA_BROKER_STATE_DIR") or Path.home() / ".local/state/free-agents/broker")


def _answers(port: int) -> bool:
    with socket.socket() as s:
        s.settimeout(0.1)
        return s.connect_ex(("127.0.0.1", port)) == 0


def ensure() -> str:
    """'' when nothing was done, else the notice for the restart it launched."""
    if os.environ.get("FA_BROKER_ENSURE", "1") == "0" or not BROKER.is_file():
        return ""  # opted out, or the portable build (no bin/, so no broker to start)
    state = _state_dir()
    try:
        rec = json.loads((state / "state.json").read_text(encoding="utf-8"))
        port = int(rec["port"])
    except (OSError, ValueError, KeyError, TypeError):
        return ""  # no broker in use, or a record we cannot judge: never guess
    if rec.get("stopping") or "litellm" not in rec or _answers(port):
        return ""  # stopped on purpose, a pre-split record, or healthy
    marker = state / "ensure-running.at"
    try:
        if time.time() - float(marker.read_text()) < INFLIGHT_S:
            return ""
    except (OSError, ValueError):
        pass
    marker.write_text(str(time.time()))
    subprocess.Popen([sys.executable, str(BROKER), "start"], stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                     stderr=subprocess.DEVNULL, start_new_session=True)
    return f"free-agents: the broker's paid front on port {port} was down; restarting it (LiteLLM kept)."


def main(argv) -> int:
    if argv:
        if argv[0] in ("-h", "--help"):
            print(__doc__)
            return 0
        print(USAGE, file=sys.stderr)
        return 2
    try:
        notice = ensure()
        if not notice:  # a broker older than this plugin: restart it once idle (throttled to one look per 10 min)
            sys.path.insert(0, str(BROKER.parent))
            import fa_broker_auto
            notice = fa_broker_auto.check(staleness_only=True)
    except Exception:  # fail-open: a prompt must never be blocked by this check
        return 0
    if notice:
        print(json.dumps({"systemMessage": notice}))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
