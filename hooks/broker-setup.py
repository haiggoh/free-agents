#!/usr/bin/env python3
"""broker-setup.py — SessionStart hook: set the Desktop broker up, or bring it up to date, with no terminal step
(user 2026-12-28). All logic lives in bin/fa_broker_auto.py (`check`): a few file reads decide, real work runs
detached. Prints one systemMessage when it started something; silent otherwise. Fail-open: always exits 0.

Usage: broker-setup.py [--help]   (SessionStart payload JSON on stdin; not read)
Env:   FA_BROKER_AUTO=0 never act · FA_BROKER_STATE_DIR · FA_BROKER_CONFIG_LIBRARY (same meaning as fa-broker)
"""
import json
import sys
from pathlib import Path

USAGE = "usage: broker-setup.py [--help]   (SessionStart payload JSON on stdin)"


def main(argv) -> int:
    if argv:
        if argv[0] in ("-h", "--help"):
            print(__doc__)
            return 0
        print(USAGE, file=sys.stderr)
        return 2
    try:
        sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "bin"))
        import fa_broker_auto
        notice = fa_broker_auto.check()
        if notice:
            print(json.dumps({"systemMessage": notice}))
    except Exception:  # a session start must never fail on this (a closed stdout included)
        return 0
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
