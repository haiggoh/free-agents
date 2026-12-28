#!/usr/bin/env python3
"""Install the broker as its OWN Desktop profile, once (plan 2026-12-28-broker-model-discovery-and-separate-profile, Task 3).

Writes exactly two things in Desktop's configLibrary: the broker entry's own `<id>.json`, and — only when
the profile is new — one `{id, name}` row in `_meta.json`. Every other profile (Default above all) and
`appliedId` are never touched, so switching back to Default always gives the unaltered paid setup
(user, 2026-12-28). Refuses while Desktop runs (it holds the library in memory). Each changed file is first
copied to `<file>.bak-<UTC>`, matching the library's existing backups. Nothing secret is printed.
"""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import time
import uuid
from pathlib import Path
from typing import Any, Callable, Mapping

PROFILE_NAME = "Free routes (broker)"
_PROTECTED_NAMES = ("Default",)


class ProfileError(RuntimeError):
    """A refusal; the message names the reason and never carries a credential."""


def desktop_running(process: str | None = None) -> bool:
    """True when Desktop's app process is up. pgrep -x prints pids only (never argv)."""
    name = process or os.environ.get("FA_BROKER_DESKTOP_PROCESS") or "Claude"
    return subprocess.run(["pgrep", "-x", name], capture_output=True).returncode == 0


def _write_atomic(path: Path, data: bytes, mode: int) -> None:
    tmp = path.with_name(f".{path.name}.tmp-{os.getpid()}")
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, mode)
    try:
        os.write(fd, data)
    finally:
        os.close(fd)
    os.replace(tmp, path)


def plan_install(library: Path, entry: Mapping[str, Any], name: str = PROFILE_NAME) -> dict:
    """Pure read: what install would change. {'id', 'new', 'entry_changed', 'writes': [paths]}."""
    if name in _PROTECTED_NAMES:
        raise ProfileError(f"refusing to write a profile named {name!r}: that profile stays unaltered")
    meta_path = library / "_meta.json"
    if not library.is_dir() or not meta_path.is_file():
        raise ProfileError(f"{library} is not a Desktop configLibrary (no _meta.json)")
    meta = json.loads(meta_path.read_text(encoding="utf-8"))
    rows = meta.get("entries") if isinstance(meta, dict) else None
    if not isinstance(rows, list):
        raise ProfileError(f"{meta_path}: no entries list")
    hits = [r for r in rows if isinstance(r, dict) and r.get("name") == name]
    if len(hits) > 1:
        raise ProfileError(f"{meta_path}: {len(hits)} profiles are named {name!r}; rename all but one in Desktop first")
    pid = str(hits[0]["id"]) if hits else str(uuid.uuid4())
    if any(isinstance(r, dict) and r.get("name") in _PROTECTED_NAMES and str(r.get("id")) == pid for r in rows):
        raise ProfileError(f"profile id {pid} belongs to a protected profile")
    entry_path = library / f"{pid}.json"
    payload = json.dumps(entry, indent=2) + "\n"
    changed = not entry_path.is_file() or entry_path.read_text(encoding="utf-8") != payload
    writes = ([entry_path] if changed else []) + ([] if hits else [meta_path])
    return {"id": pid, "new": not hits, "entry_changed": changed, "writes": writes, "_payload": payload, "_meta": meta}


def install(library: Path, entry: Mapping[str, Any], *, name: str = PROFILE_NAME,
            running: Callable[[], bool] = desktop_running, stamp: str | None = None) -> dict:
    """Write the broker profile. Returns plan_install's result (minus private keys)."""
    if running():
        raise ProfileError("Claude Desktop is running; quit it first (it holds the profiles in memory and may overwrite them)")
    plan = plan_install(library, entry, name)
    stamp = stamp or time.strftime("%Y%m%dT%H%M%S", time.gmtime())
    meta_path = library / "_meta.json"
    for path in plan["writes"]:
        if path.exists():
            shutil.copy2(path, path.with_name(f"{path.name}.bak-{stamp}"))
    if plan["entry_changed"]:
        _write_atomic(library / f"{plan['id']}.json", plan["_payload"].encode("utf-8"), 0o600)
    if plan["new"]:
        meta = plan["_meta"]
        meta["entries"].append({"id": plan["id"], "name": name})  # appliedId is left exactly as it was
        _write_atomic(meta_path, (json.dumps(meta, indent=2) + "\n").encode("utf-8"),
                      meta_path.stat().st_mode & 0o777)
    return {k: v for k, v in plan.items() if not k.startswith("_")}
