"""Every "$VAR/<file>" path launch-claude-agent.sh runs must use a variable the script assigns.

2026-12-30 (headless revival live run): line 327 ran "$SCRIPT_DIR/effort_resolve.py", but this
launcher only defines LAUNCH_DIR. Under `set -u` the substitution died inside `$(... || true)`,
so the saved local effort default was silently ignored on every local launch (since 0514fe89).
"""
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
SCRIPT = ROOT / "bin" / "launch-claude-agent.sh"
# Set by the caller's environment, not by this script.
ENV_PROVIDED = {"HOME", "TMPDIR", "PWD", "CLAUDE_PLUGIN_ROOT", "XDG_STATE_HOME", "XDG_CONFIG_HOME"}


def test_every_path_variable_is_assigned():
    src = SCRIPT.read_text(encoding="utf-8")
    used = set(re.findall(r'"\$\{?([A-Z_][A-Z0-9_]*)\}?/[\w.-]+\.(?:py|sh)"', src))
    assigned = set(re.findall(r'^\s*(?:export\s+|local\s+)?([A-Z_][A-Z0-9_]*)=', src, re.M))
    assigned |= set(re.findall(r'\$\{([A-Z_][A-Z0-9_]*):?=', src))
    assert used, "found no \"$VAR/x.py\" paths: the pattern is broken, not the script clean"
    missing = sorted(used - assigned - ENV_PROVIDED)
    assert not missing, f"used as a path dir but never assigned: {missing}"
