"""0.79.x: no test reaches the REAL joyia-keyswitch state or joyia's key store.

Measured 2026-12-11: budget-wall tests that did not stub keyswitch spawned the real
~/.local/bin/joyia-keyswitch, which wrote verdicts sess-a-2, sess-b-2, sess-rel-cwd-2, …
into the user's ~/.config/joyia-keyswitch/verdicts — and a `switch` verdict is written
only after `joyia keys default|link` succeeded, i.e. the tests repointed real joyia keys.
"""
import os
import subprocess
from pathlib import Path

REAL_KS_DIR = Path.home() / ".config" / "joyia-keyswitch"


def test_keyswitch_config_dir_is_sandboxed():
    d = os.environ.get("KEYSWITCH_CONFIG_DIR")
    assert d, "KEYSWITCH_CONFIG_DIR must be fenced for every test"
    assert Path(d).resolve() != REAL_KS_DIR.resolve()


def test_joyia_bin_is_a_refusing_stub():
    j = os.environ.get("JOYIA_BIN")
    assert j and os.access(j, os.X_OK), "JOYIA_BIN must be an executable stub"
    r = subprocess.run([j, "keys", "default", "Joyia-Code"], capture_output=True, text=True)
    assert r.returncode != 0 and r.stdout == ""
