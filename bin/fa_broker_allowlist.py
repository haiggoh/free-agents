"""Keep Desktop's `availableModels` allow-list in step with the broker's free routes.

Claude Desktop greys out every model a user's `availableModels` (in settings.json) does not name,
so a user with an allow-list could see the broker's free rows but not pick them (user 2026-12-29:
"Broker setup adds them"). The broker owns exactly the entries named `claude-free-<hex>`: at every
start it adds the ones it serves and drops its own stale ones. The user's other entries are kept
as they are and in their order. No allow-list means nothing is restricted, so nothing is written.

Env: FA_BROKER_ALLOWLIST=0 never touches settings.json · CLAUDE_CONFIG_DIR (Claude Code's own).
"""
from __future__ import annotations

import json
import os
import shutil
import time
from pathlib import Path
from typing import Iterable, Mapping, Optional

OWN_PREFIX = "claude-free-"


def settings_path(env: Mapping[str, str]) -> Path:
    base = env.get("CLAUDE_CONFIG_DIR") or os.path.expanduser("~/.claude")
    return Path(base) / "settings.json"


def sync(path: Path, free_ids: Iterable[str], env: Mapping[str, str]) -> Optional[str]:
    """Rewrite availableModels when it needs a change; return one line saying what changed, else None.
    Never raises: a broken or missing settings file is left exactly as it is."""
    if env.get("FA_BROKER_ALLOWLIST", "1") == "0":
        return None
    try:
        raw = path.read_text(encoding="utf-8")
        data = json.loads(raw)
    except (OSError, ValueError):
        return None
    current = data.get("availableModels") if isinstance(data, dict) else None
    if not isinstance(current, list):
        return None  # no allow-list: Desktop restricts nothing
    keep = [m for m in current if not (isinstance(m, str) and m.startswith(OWN_PREFIX))]
    wanted = keep + sorted(set(free_ids))
    if wanted == current:
        return None
    try:
        stamp = time.strftime("%Y%m%dT%H%M%SZ", time.gmtime())
        shutil.copy2(path, path.with_name(f"{path.name}.bak-{stamp}"))  # a visible way back, first
        data["availableModels"] = wanted
        tmp = path.with_name(f".{path.name}.fa-broker-tmp")
        tmp.write_text(json.dumps(data, indent=2) + "\n", encoding="utf-8")
        os.chmod(tmp, path.stat().st_mode & 0o777)
        os.replace(tmp, path)
    except OSError:
        return None
    added = len([m for m in wanted if m not in current])
    removed = len([m for m in current if m not in wanted])
    return (f"availableModels in {path}: added {added}, removed {removed} broker free route(s) "
            f"(backup {path.name}.bak-{stamp}; FA_BROKER_ALLOWLIST=0 turns this off)")
