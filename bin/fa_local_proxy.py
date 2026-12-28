#!/usr/bin/env python3
"""fa_local_proxy.py — is this loopback ANTHROPIC_BASE_URL a proxy to a PAID gateway (the broker)?

The broker (0.105.34) publishes ${XDG_STATE_HOME:-~/.local/state}/llm-proxies/<port>.json while it
runs (schema 1: port, pid, proc_start, upstream.base_url, credential, free_models; never a key).
paid_proxy() returns that descriptor only while the process that wrote it is alive with the same
start time (dead, reused or zombie pid: None) and only for an http(s) upstream that is not itself
loopback. Every free-agents check that means "this session costs nothing" asks this first; checks
that mean "the endpoint is on this machine" must NOT (the broker is local).

Usage: fa_local_proxy.py <base_url>   print the live descriptor as JSON; exit 1 when there is none
Env: FA_PROXY_DESCRIPTOR_DIR   descriptor dir (the broker's own override; set but empty or not a
                               directory: named on stderr, read as no proxy, exit 2 from the CLI)
     XDG_STATE_HOME            default root of llm-proxies/
"""
import json
import os
import subprocess
import sys
from pathlib import Path
from urllib.parse import urlparse

def _is_loopback(host) -> bool:
    """Every spelling of this machine: localhost(.), 127/8, ::1, ::ffff:127.x, 0.0.0.0 / ::."""
    import ipaddress
    h = str(host or "").lower().rstrip(".").strip("[]")
    if h == "localhost":
        return True
    try:
        ip = ipaddress.ip_address(h)
    except ValueError:
        return False
    mapped = getattr(ip, "ipv4_mapped", None)
    return ip.is_loopback or ip.is_unspecified or bool(mapped and (mapped.is_loopback or mapped.is_unspecified))


class _BadDir(ValueError):
    pass


def _dir(env) -> Path:
    if "FA_PROXY_DESCRIPTOR_DIR" in env:  # set-but-invalid is named, never a silent fallback to the default
        raw = env["FA_PROXY_DESCRIPTOR_DIR"]
        if not isinstance(raw, str) or not raw.strip() or not Path(raw).is_dir():
            raise _BadDir(f"FA_PROXY_DESCRIPTOR_DIR={raw!r} is not a directory")
        return Path(raw)
    return Path(str(env.get("XDG_STATE_HOME") or (Path.home() / ".local/state"))) / "llm-proxies"


def _proc_start(pid: int):
    """The broker's recipe (fa_broker.proc_start), byte for byte; None for a zombie or a dead pid."""
    try:
        out = subprocess.run(["ps", "-o", "stat=,lstart=", "-p", str(pid)], capture_output=True, text=True,
                             timeout=5, env={**os.environ, "LC_ALL": "C"}).stdout.split()
    except (OSError, subprocess.SubprocessError):
        return None
    if len(out) < 2 or out[0].startswith("Z"):
        return None
    return "_".join(out[1:])


def _alive(pid: int) -> bool:
    try:
        os.kill(pid, 0)
    except PermissionError:  # another user's process: it exists
        return True
    except (OSError, OverflowError):
        return False
    return True


def _resolve(base_url, env):
    try:
        u = urlparse(base_url or "")
        host, port = (u.hostname or "").lower(), u.port
    except (ValueError, TypeError, AttributeError):
        return None
    if not _is_loopback(host) or not port:
        return None  # not a local proxy: never touch the disk
    try:
        d = json.loads((_dir(env) / f"{port}.json").read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        if isinstance(exc, _BadDir):
            raise
        return None
    if not isinstance(d, dict) or d.get("schema") != 1 or d.get("port") != port:
        return None
    pid = d.get("pid")
    if not isinstance(pid, int) or isinstance(pid, bool) or pid <= 0 or not _alive(pid):
        return None
    if not d.get("proc_start") or _proc_start(pid) != d.get("proc_start"):
        return None
    try:
        up = urlparse(str((d.get("upstream") or {}).get("base_url") or ""))
        up_host = (up.hostname or "").lower()
    except (ValueError, AttributeError):
        return None
    if up.scheme not in ("http", "https") or not up_host or _is_loopback(up_host):
        return None
    return d


def paid_proxy(base_url, env=None):
    """The live descriptor when base_url is a loopback proxy to a paid gateway, else None. Never raises."""
    env = os.environ if env is None else env
    try:
        return _resolve(base_url, env)
    except _BadDir as exc:
        print(f"fa_local_proxy: {exc}", file=sys.stderr)
        return None
    except Exception:  # a hook asks this on every prompt: any surprise reads as "no proxy", never a crash
        return None


def main(argv) -> int:
    if argv in (["-h"], ["--help"]):
        print((__doc__ or "").strip())
        return 0
    if len(argv) != 1 or argv[0].startswith("-"):
        print("usage: fa_local_proxy.py <base_url>  (--help for details)", file=sys.stderr)
        return 2
    try:
        d = _resolve(argv[0], os.environ)
    except _BadDir as exc:
        print(f"fa_local_proxy: {exc}", file=sys.stderr)
        return 2
    if d is None:
        return 1
    print(json.dumps(d, indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
