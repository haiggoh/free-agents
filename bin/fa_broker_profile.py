#!/usr/bin/env python3
"""Install the broker as its OWN Desktop profile, once (plan 2026-12-28-broker-model-discovery-and-separate-profile, Task 3).

Writes exactly two things in Desktop's configLibrary: the broker entry's own `<id>.json`, and — only when
the profile is new — one `{id, name}` row in `_meta.json`. Every other profile (Default above all) and
`appliedId` are never touched, so switching back to Default always gives the unaltered paid setup
(user, 2026-12-28). Refuses while Desktop runs (it holds the library in memory). Each changed file is first
copied to `<file>.bak-<UTC>`, matching the library's existing backups. Nothing secret is printed.
"""

from __future__ import annotations

import fcntl
import json
import os
import re
import shutil
import tempfile
import subprocess
import time
import uuid
from pathlib import Path
from typing import Any, Callable, Mapping

PROFILE_NAME = "Free routes (broker)"
_PROTECTED_NAMES = ("Default",)
# a profile id becomes a file name: only a bare id (Desktop's are UUIDs) — never a path, a dot-name or "Default"
_SAFE_ID = re.compile(r"^[A-Za-z0-9][A-Za-z0-9-]{0,127}$")
# Desktop's main executable as `ps -o comm` shows it (measured 2026-12-28: `pgrep -x Claude` does NOT match it)
_DESKTOP_EXE = "Claude.app/Contents/MacOS/Claude"


class ProfileError(RuntimeError):
    """A refusal; the message names the reason and never carries a credential."""


def desktop_running(process: str | None = None) -> bool:
    """True when Desktop's app process is up: a `ps -axo comm=` executable path equal to, or ending in
    "/" + the name (FA_BROKER_DESKTOP_PROCESS, default Claude.app/Contents/MacOS/Claude). comm = the
    executable only, never arguments. A ps that cannot run counts as running (fail closed)."""
    name = process or os.environ.get("FA_BROKER_DESKTOP_PROCESS") or _DESKTOP_EXE
    try:
        out = subprocess.run(["ps", "-axo", "comm="], capture_output=True, text=True, timeout=10)
    except (OSError, subprocess.TimeoutExpired):
        return True
    if out.returncode != 0:
        return True
    return any(c == name or c.endswith("/" + name) for c in (line.strip() for line in out.stdout.splitlines()))


def _write_atomic(path: Path, data: bytes, mode: int) -> None:
    """Full write + fsync, then rename; the temp file (it may hold the broker key) never outlives a failure."""
    tmp = path.with_name(f".{path.name}.tmp-{os.getpid()}")
    try:
        fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC | os.O_EXCL, mode)
        try:
            view = memoryview(data)
            while view:
                view = view[os.write(fd, view):]
            os.fsync(fd)
        finally:
            os.close(fd)
        os.replace(tmp, path)
    finally:
        tmp.unlink(missing_ok=True)


def _backup(path: Path, stamp: str) -> None:
    """Copy to <file>.bak-<stamp>; never overwrite an earlier backup (a second run in the same second gets -2, -3...)."""
    dest, n = path.with_name(f"{path.name}.bak-{stamp}"), 1
    while dest.exists():
        n += 1
        dest = path.with_name(f"{path.name}.bak-{stamp}-{n}")
    shutil.copy2(path, dest)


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
    pid = str(hits[0].get("id", "")) if hits else str(uuid.uuid4())
    if not _SAFE_ID.match(pid) or pid in _PROTECTED_NAMES:
        raise ProfileError(f"{meta_path}: the {name!r} row has an unusable id {pid!r}; fix or remove that row in Desktop first")
    if any(isinstance(r, dict) and r.get("name") in _PROTECTED_NAMES and str(r.get("id")) == pid for r in rows):
        raise ProfileError(f"profile id {pid} belongs to a protected profile")
    entry_path = library / f"{pid}.json"
    if entry_path.parent != library or entry_path.is_symlink():
        raise ProfileError(f"{entry_path} is not a plain file inside {library}")
    payload = json.dumps(entry, indent=2) + "\n"
    changed = not entry_path.is_file() or entry_path.read_text(encoding="utf-8") != payload
    writes = ([entry_path] if changed else []) + ([] if hits else [meta_path])
    return {"id": pid, "new": not hits, "entry_changed": changed, "writes": writes, "_payload": payload, "_meta": meta}


_RUNNING = "Claude Desktop is running; quit it first (it holds the profiles in memory and may overwrite them)"


def install(library: Path, entry: Mapping[str, Any], *, name: str = PROFILE_NAME,
            running: Callable[[], bool] = desktop_running, stamp: str | None = None,
            lock_dir: Path | None = None) -> dict:
    """Write the broker profile. Returns plan_install's result (minus private keys).
    One install at a time (an flock in lock_dir, default the temp dir, never inside the library); the
    library is read under that lock, and Desktop is re-checked right before each write."""
    lock_path = Path(lock_dir or tempfile.gettempdir()) / "fa-broker-install-profile.lock"
    with open(lock_path, "a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        if running():
            raise ProfileError(_RUNNING)
        plan = plan_install(library, entry, name)
        stamp = stamp or time.strftime("%Y%m%dT%H%M%S", time.gmtime())
        meta_path = library / "_meta.json"
        for path in plan["writes"]:
            if path.exists():
                _backup(path, stamp)
        if plan["entry_changed"]:
            if running():
                raise ProfileError(_RUNNING + " (it started during the install; nothing was written)")
            _write_atomic(library / f"{plan['id']}.json", plan["_payload"].encode("utf-8"), 0o600)
        if plan["new"]:
            if running():
                raise ProfileError(_RUNNING + f" (it started during the install; {plan['id']}.json was written "
                                              "but not listed — rerun once Desktop is closed)")
            meta = plan["_meta"]
            meta["entries"].append({"id": plan["id"], "name": name})  # appliedId is left exactly as it was
            _write_atomic(meta_path, (json.dumps(meta, indent=2) + "\n").encode("utf-8"),
                          meta_path.stat().st_mode & 0o777)
    return {k: v for k, v in plan.items() if not k.startswith("_")}
