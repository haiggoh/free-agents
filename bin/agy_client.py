#!/usr/bin/env python3
"""agy_client.py — helpers for the Google agy login lane (Plan A Task 1).

Parses `agy usage` output and agy's JSON dispatch envelope, and redacts every Google sign-in URL
(the eligibility error carries one with a token; nothing we keep may contain it — Plan A Review
Focus 1). The lane only ever RUNS the agy binary; it never reads agy's own credential files.

Usage: agy_client.py [--help]   prints the module purpose and the AGY_BIN override.
Env: AGY_BIN (path to an agy binary; set-but-missing aborts, never falls back to PATH).
"""
from __future__ import annotations

import fcntl
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Mapping

SIGNIN_URL_RE = re.compile(r"https://accounts\.google\.com/\S*")
SIGNIN_REPLACEMENT = "<sign-in link removed>"
DETAIL_CAP = 2000


class AgyError(RuntimeError):
    """agy failed; the message is already redacted."""


@dataclass
class UsageStatus:
    state: str  # "ready"|"not_signed_in"|"not_eligible"|"not_installed"|"unreachable"
    remaining_pct: int | None
    reset: str | None
    detail: str


def redact(text: str) -> str:
    """Remove every Google sign-in URL (they may carry a token)."""
    return SIGNIN_URL_RE.sub(SIGNIN_REPLACEMENT, text or "")


def agy_bin(env: Mapping[str, str]) -> str | None:
    """The agy binary to run: AGY_BIN when set (missing file aborts, named), else PATH."""
    raw = env.get("AGY_BIN") or ""
    if raw:
        path = os.path.expanduser(raw)
        if not os.path.isfile(path):
            raise ValueError(f"AGY_BIN={raw!r} is not a file")
        return path
    path_env = env.get("PATH") or ""
    if not path_env:
        return None
    return shutil.which("agy", path=path_env)


def parse_usage(stdout: str, stderr: str, rc: int) -> UsageStatus:
    """Classify one `agy usage` run; detail is redacted and capped."""
    combined = f"{stdout or ''}\n{stderr or ''}"
    detail = redact(combined).strip()[:DETAIL_CAP]
    if rc == 0:
        for line in (stdout or "").splitlines():
            if "Weekly Limit Remaining" not in line:
                continue
            parts = line.split("\t")
            pct = next((p.strip() for p in parts if p.strip().endswith("%")), "")
            reset = next((p.strip() for p in parts
                          if re.match(r"\d{4}-\d{2}-\d{2}T", p.strip())), None)
            try:
                remaining = int(pct.rstrip("%"))
            except ValueError:
                remaining = None
            if remaining is None:
                break
            return UsageStatus("ready", remaining, reset, detail)
        return UsageStatus("unreachable", None, None,
                           detail or "agy usage output not recognised")
    low = combined.lower()
    if "eligibility check failed" in low:
        return UsageStatus("not_eligible", None, None, detail)
    if "sign in" in low or "login" in low or "not signed" in low:
        return UsageStatus("not_signed_in", None, None, detail)
    return UsageStatus("unreachable", None, None, detail or "agy usage failed")


def usage(env: Mapping[str, str], timeout_s: float = 20.0) -> UsageStatus:
    """Run `<agy> usage` from a fresh empty temp dir; timeout/OSError → unreachable."""
    try:
        binary = agy_bin(env)
    except ValueError:
        raise
    if binary is None:
        return UsageStatus("not_installed", None, None,
                           "agy not found (brew install --cask antigravity-cli)")
    try:
        with tempfile.TemporaryDirectory() as td:
            proc = subprocess.run([binary, "usage"], cwd=td, env=dict(env),
                                  capture_output=True, text=True, timeout=timeout_s)
    except subprocess.TimeoutExpired:
        return UsageStatus("unreachable", None, None,
                           f"agy usage timed out after {timeout_s:.0f}s")
    except OSError as exc:
        return UsageStatus("unreachable", None, None, redact(str(exc))[:DETAIL_CAP])
    return parse_usage(proc.stdout, proc.stderr, proc.returncode)


def _state_path(env: Mapping[str, str]) -> Path:
    base = env.get("FA_STATE_DIR") or "~/.local/state/free-agents"
    return Path(os.path.expanduser(base)) / "agy-usage.json"


def usage_cached(env: Mapping[str, str], ttl_s: float = 600.0,
                 negative_ttl_s: float = 120.0) -> UsageStatus:
    """usage() behind a file cache in $FA_STATE_DIR/agy-usage.json (fcntl-locked, the
    quota_ledger pattern). Ready results live ttl_s; not-ready results negative_ttl_s, so a
    hung or failing check does not re-probe on every ladder call. The re-probe runs INSIDE
    the lock, so concurrent ladders serialise on one live check."""
    path = _state_path(env)
    path.parent.mkdir(parents=True, exist_ok=True)
    fd = os.open(path, os.O_RDWR | os.O_CREAT, 0o600)
    try:
        fcntl.flock(fd, fcntl.LOCK_EX)
        now = time.time()  # after the lock wait: another process's probe may have held it (P3-12)
        os.lseek(fd, 0, os.SEEK_SET)
        chunks = []
        while True:
            chunk = os.read(fd, 65536)
            if not chunk:
                break
            chunks.append(chunk)
        try:
            st = json.loads(b"".join(chunks)) if chunks else {}
        except ValueError:
            st = {}
        cached = st.get("status")
        if isinstance(cached, dict) and {"state", "remaining_pct", "reset",
                                         "detail"} <= set(cached):
            ttl = ttl_s if cached.get("state") == "ready" else negative_ttl_s
            if now - float(st.get("cached_at", 0)) < ttl:
                return UsageStatus(cached["state"], cached["remaining_pct"],
                                   cached["reset"], cached["detail"])
        fresh = usage(env)
        blob = {"cached_at": time.time(), "status": {"state": fresh.state,
                                             "remaining_pct": fresh.remaining_pct,
                                             "reset": fresh.reset, "detail": fresh.detail}}
        os.lseek(fd, 0, os.SEEK_SET)
        os.ftruncate(fd, 0)
        os.write(fd, json.dumps(blob).encode())
        return fresh
    finally:
        fcntl.flock(fd, fcntl.LOCK_UN)
        os.close(fd)


def login_argv(env: Mapping[str, str]) -> tuple:
    """The sign-in command, on the SAME agy that usage() checks (AGY_BIN, else PATH); a set
    but missing AGY_BIN raises ValueError (explicit overrides fail loudly)."""
    return (agy_bin(env) or "agy", "login")


def forget_cached(env: Mapping[str, str]) -> None:
    """Drop the cached usage answer, so the next usage_cached() re-checks (after a sign-in)."""
    try:
        _state_path(env).unlink()
    except FileNotFoundError:
        pass


def parse_envelope(text: str) -> str:
    """The answer text from agy's JSON envelope; anything else raises AgyError (redacted)."""
    try:
        obj = json.loads(text or "")
    except ValueError:
        raise AgyError(redact((text or "")[:DETAIL_CAP])) from None
    if isinstance(obj, dict) and obj.get("status") == "SUCCESS":
        answer = obj.get("response")
        if isinstance(answer, str) and answer.strip():
            return redact(answer)   # M1 review: the kept answer may carry a sign-in URL too
        raise AgyError("agy envelope says SUCCESS but carries no response text")
    raise AgyError(redact(json.dumps(obj)[:DETAIL_CAP]))


def main(argv=None) -> int:
    argv = sys.argv[1:] if argv is None else argv
    if argv and argv[0] in ("-h", "--help"):
        print((__doc__ or "").strip())
        return 0
    if argv:
        print(f"agy_client.py: unknown argument {argv[0]!r} (see --help)", file=sys.stderr)
        return 2
    print("agy_client.py: library module; agy-dispatch.py runs dispatches. "
          "AGY_BIN overrides the agy binary (set-but-missing aborts).")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
