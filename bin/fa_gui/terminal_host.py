#!/usr/bin/env python3
"""fa_gui/terminal_host.py — launch hand-off (nicegui plan Task 10).

`open_in_terminal(cmd, env, cwd)` opens an interactive session in a real terminal:
macOS writes a self-deleting launcher script under ~/.local/state/free-agents/launch/
(0700: env exported with shlex.quote, then `exec` of the command) and runs
`open -a Terminal <file>` — no Automation permission needed. Linux uses $FA_GUI_TERMINAL
or x-terminal-emulator / gnome-terminal / konsole / xterm -e.
`FA_GUI_TERMINAL_STUB=<file>` records the request as JSON instead of opening (tests).
A duplicate request for the same command within 2 s is refused — one Terminal session per
click while the first is in flight.
"""
from __future__ import annotations

import json
import os
import shlex
import subprocess
import sys
import time
import uuid
from dataclasses import dataclass
from pathlib import Path

_DUP_WINDOW_S = 2.0
_recent: dict[str, float] = {}


@dataclass
class HostResult:
    accepted: bool
    detail: str


def _launch_dir() -> Path:
    return Path(os.environ.get("XDG_STATE_HOME", str(Path.home() / ".local/state"))) / "free-agents" / "launch"


def _write_script(cmd: list[str], env: dict, cwd: Path) -> Path:
    """A 0700 launcher script: cd, export the env, self-delete, exec the command."""
    d = _launch_dir()
    d.mkdir(parents=True, exist_ok=True)
    path = d / f"{uuid.uuid4().hex}.sh"
    qpath = shlex.quote(str(path))
    body = "\n".join(
        ["#!/usr/bin/env bash", f"cd {shlex.quote(str(cwd))} || exit 1"]
        + [f"export {k}={shlex.quote(str(v))}" for k, v in sorted(env.items())]
        + [f"rm -f -- {qpath}",  # the file is consumed, not lingering (before exec: exec replaces the shell)
           f"exec {shlex.join([str(c) for c in cmd])}"]) + "\n"
    path.write_text(body)
    path.chmod(0o700)
    return path


def _which(name: str) -> str | None:
    for d in os.environ.get("PATH", "").split(os.pathsep):
        p = Path(d) / name
        if p.is_file() and os.access(p, os.X_OK):
            return str(p)
    return None


def _run_linux(script: str) -> subprocess.CompletedProcess:
    """Run the first available terminal emulator with `bash <script>` as its command."""
    term = os.environ.get("FA_GUI_TERMINAL") or ""
    last = subprocess.CompletedProcess([], 1, "", "no terminal emulator found (set FA_GUI_TERMINAL)")
    for candidate in ([term] if term else []) + ["x-terminal-emulator", "gnome-terminal", "konsole", "xterm"]:
        if not candidate:
            continue
        parts = candidate.split()
        argv0 = parts[0]
        if not _which(argv0):
            if term and candidate == term:
                return subprocess.CompletedProcess([candidate], 127, "", f"FA_GUI_TERMINAL={candidate} does not exist")
            continue
        sep = ["--"] if argv0 == "gnome-terminal" else ["-e"]
        r = subprocess.run([argv0, *parts[1:], *sep, "bash", script],
                           capture_output=True, text=True, timeout=30)
        if r.returncode == 0:
            return r
        last = r
    return last


def open_in_terminal(cmd: list[str], env: dict | None = None, cwd: Path | None = None) -> HostResult:
    """Open `cmd` in a terminal. Returns HostResult(accepted, detail); never raises."""
    try:
        if not cmd:
            return HostResult(False, "empty command")
        argv = [str(c) for c in cmd]
        key = shlex.join(argv)
        now = time.time()
        if now - _recent.get(key, -1e9) < _DUP_WINDOW_S:
            return HostResult(False, "duplicate launch refused (first is in flight)")
        _recent[key] = now
        stub = os.environ.get("FA_GUI_TERMINAL_STUB")
        if stub:
            Path(stub).write_text(json.dumps({"cmd": argv, "env": dict(env or {}),
                                               "cwd": str(cwd or Path.cwd())}))
            return HostResult(True, f"stub recorded {stub}")
        script = _write_script(argv, env or {}, cwd or Path.cwd())
        if sys.platform == "darwin":
            r = subprocess.run(["open", "-a", "Terminal", str(script)],
                               capture_output=True, text=True, timeout=30)
        else:
            r = _run_linux([str(script)])
        if r.returncode == 0:
            return HostResult(True, f"opened in terminal: {key}")
        return HostResult(False, f"terminal host failed rc={r.returncode}: {(r.stderr or '').strip()[:200]}")
    except Exception as exc:
        return HostResult(False, f"terminal host error: {exc}")
