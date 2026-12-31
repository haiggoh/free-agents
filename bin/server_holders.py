#!/usr/bin/env python3
"""server_holders.py — declared lifetimes ("holders") for local model servers.

Every route that starts or reuses a local model server registers a HOLDER for its port with a
declared lifetime; the server is stopped gracefully when its last LIVE holder releases (design:
docs/superpowers/specs/2026-12-06-local-server-holders-design.md).

  kinds   session  a full local session (launcher pid)   — released when the launcher exits
          once     a one-off dispatch (dispatcher pid)    — released right after the reply
          run      a dispatch that keeps the server for the rest of a Claude session
          keep     a deliberate keep with a reason and an expiry (la-evict.sh --keep)

A holder is LIVE while its owner pid is alive AND the process start time matches the recorded one
(pids recycle) AND it has not expired. A server is stopped only by the pid in its
server_<port>.meta, only while that pid is still the port's listener, and only when no Claude
session is attached to the port.

Usage:
  server_holders.py status [PORT]
  server_holders.py add PORT KIND OWNER_PID [--session ID] [--reason TEXT] [--for SECONDS]
  server_holders.py release PORT HOLDER_ID [--stop]
  server_holders.py release-id HOLDER_ID [--stop]   release by ID alone (port found by scan)
  server_holders.py release-session SESSION_ID [--stop]
  server_holders.py stop PORT [--settle SECONDS]   stop the server if nobody holds it
  server_holders.py reclaim            drop dead holders; stop servers left with none
  server_holders.py unkeep PORT         remove all `keep` holders of a port (la-evict.sh --unkeep)
  server_holders.py sweep [--idle-hours H]   dispatch-only idle sweep (default 6h); never touches
                                        session/keep holders or the LiteLLM proxy band
  server_holders.py --help
Env: FA_HOTSWAP_META_DIR (meta dir; set-but-missing aborts), FA_SERVER_LIFECYCLE=0 (stop nothing),
     FA_HOLDERS_NOW (epoch seconds; test clock for sweep), LA_EVICT_LOG_DIR (server logs behind the
     idle signal), LA_DISPATCH_IDLE_HOURS (la-evict.sh --reap passes this to sweep).
"""
import json
import os
import re
import signal
import subprocess
import sys
import time
import uuid
from pathlib import Path

KINDS = ("session", "once", "run", "keep")


def meta_dir() -> Path:
    env = os.environ.get("FA_HOTSWAP_META_DIR")
    if env:
        p = Path(env)
        if not p.is_dir():
            raise RuntimeError(f"FA_HOTSWAP_META_DIR is set but not a directory: {env}")
        return p
    return Path.home() / ".claude" / "logs" / "local-agents-configs"


def holder_dir(port) -> Path:
    return meta_dir() / "holders" / str(int(port))


def _start_time(pid: int):
    try:
        out = subprocess.run(["ps", "-o", "lstart=", "-p", str(int(pid))], capture_output=True,
                             text=True, timeout=10, env={**os.environ, "LC_ALL": "C"}).stdout
    except (OSError, subprocess.SubprocessError, ValueError):
        return None
    return " ".join(out.split()) or None


def _alive(pid) -> bool:
    try:
        os.kill(int(pid), 0)
        return True
    except (OSError, ValueError, TypeError):
        return False


def add(port, kind, owner_pid, *, session_id=None, reason=None, expires_at=None) -> str:
    if kind not in KINDS:
        raise ValueError(f"unknown holder kind {kind!r} (one of {', '.join(KINDS)})")
    d = holder_dir(port)
    d.mkdir(parents=True, exist_ok=True)
    hid = f"{kind}-{int(owner_pid)}-{uuid.uuid4().hex[:8]}"
    rec = {"id": hid, "port": int(port), "kind": kind, "owner_pid": int(owner_pid),
           "owner_start": _start_time(owner_pid), "session_id": session_id, "reason": reason,
           "expires_at": expires_at, "created_at": time.time()}
    tmp = d / f".{hid}.tmp"
    tmp.write_text(json.dumps(rec), encoding="utf-8")
    os.replace(tmp, d / f"{hid}.json")
    return hid


def _records(port):
    out = []
    for f in sorted(holder_dir(port).glob("*.json")):
        try:
            out.append((f, json.loads(f.read_text(encoding="utf-8"))))
        except (OSError, ValueError):
            continue
    return out


def _is_live(rec) -> bool:
    if rec.get("expires_at") is not None and time.time() >= float(rec["expires_at"]):
        return False
    if rec.get("kind") == "keep":
        return rec.get("expires_at") is not None     # its creator exits at once: expiry decides
    pid = rec.get("owner_pid")
    if not _alive(pid):
        return False
    return rec.get("owner_start") is None or _start_time(pid) == rec.get("owner_start")


def live(port) -> list:
    return [t[1] for t in _records(port) if _is_live(t[1])]


def release(port, holder_id) -> int:
    """Remove one holder; return how many LIVE holders the port still has."""
    try:
        (holder_dir(port) / f"{holder_id}.json").unlink()
    except FileNotFoundError:
        pass
    return len(live(port))


def release_id(holder_id, *, stop=False):
    """Release a holder by ID alone (the dispatcher's failure path knows the HOLDER_ID line but
    maybe not the port): find its port by scanning holder dirs. With stop=True, settle-and-stop
    the port detached when no live holder remains. Returns the port, or None."""
    root = meta_dir() / "holders"
    if not root.is_dir():
        return None
    for d in sorted(root.glob("*")):
        if not d.name.isdigit():
            continue
        if (d / f"{holder_id}.json").exists():
            port = int(d.name)
            left = release(port, holder_id)
            if stop and not left:
                stop_detached(port)
            return port
    return None


def release_session(session_id) -> list:
    """Release every `run` holder of a Claude session; return the ports left with no live holder."""
    emptied = []
    root = meta_dir() / "holders"
    for d in sorted(root.glob("*")) if root.is_dir() else []:
        if not d.name.isdigit():
            continue
        hit = False
        for f, rec in _records(d.name):
            if rec.get("kind") == "run" and rec.get("session_id") == session_id:
                f.unlink(missing_ok=True)
                hit = True
        if hit and not live(d.name):
            emptied.append(int(d.name))
    return emptied


def _meta_pid(port):
    try:
        text = (meta_dir() / f"server_{int(port)}.meta").read_text(encoding="utf-8")
    except OSError:
        return None
    m = re.search(r"^pid=(\d+)\s*$", text, re.MULTILINE)
    return int(m.group(1)) if m else None


def _listener_pid(port):
    try:
        out = subprocess.run(["lsof", "-nP", f"-iTCP:{int(port)}", "-sTCP:LISTEN", "-t"],
                             capture_output=True, text=True, timeout=10).stdout.split()
    except (OSError, subprocess.SubprocessError):
        return None
    return int(out[0]) if out else None


_BASE_URL_PORT = re.compile(r"^ANTHROPIC_BASE_URL=https?://(?:localhost|127\.0\.0\.1|\[::1\]):(\d+)")


def _attached(port) -> bool:
    """A live `claude` process has ANTHROPIC_BASE_URL on this port (la-evict.sh semantics).
    Only the port number is extracted — the environment is never printed."""
    try:
        pids = subprocess.run(["pgrep", "-x", "claude"], capture_output=True, text=True,
                              timeout=10).stdout.split()
    except (OSError, subprocess.SubprocessError):
        return True                      # cannot tell: treat as attached (never stop blind)
    for pid in pids:
        try:
            env = subprocess.run(["ps", "-Eww", "-p", pid], capture_output=True, text=True,
                                 timeout=10).stdout
        except (OSError, subprocess.SubprocessError):
            return True
        for word in env.split():
            m = _BASE_URL_PORT.match(word)
            if m and int(m.group(1)) == int(port):
                return True
    return False


def claude_ancestor_pid(pid=None):
    """The nearest `claude` process above `pid` (default: this process) — the owner of a
    session-lifetime holder; None when there is none (a dispatch run outside Claude Code)."""
    pid = os.getpid() if pid is None else int(pid)
    for _ in range(64):
        try:
            out = subprocess.run(["ps", "-o", "ppid=,comm=", "-p", str(pid)], capture_output=True,
                                 text=True, timeout=10, env={**os.environ, "LC_ALL": "C"}).stdout.split(None, 1)
        except (OSError, subprocess.SubprocessError):
            return None
        if len(out) < 2:
            return None
        ppid, comm = int(out[0]), os.path.basename(out[1].strip())
        if comm == "claude" and pid != os.getpid():
            return pid
        if ppid <= 1:
            return None
        pid = ppid
    return None


def lifecycle_enabled() -> bool:
    """FA_SERVER_LIFECYCLE=0, or the csl switch OFF, records holders but stops nothing."""
    if os.environ.get("FA_SERVER_LIFECYCLE", "").strip() == "0":
        return False
    try:
        sys.path.insert(0, os.path.dirname(os.path.realpath(__file__)))
        import session_menu_state as sms
        return sms.load(sms.config_dir()).local_registry.get("server_lifecycle", True) is not False
    except Exception:
        return True


def _proxy_band():
    """The LiteLLM proxy band hull: the shipped default 4141-4190 widened by the configured band,
    never narrower. sweep() refuses every port in it (same rule la-evict.sh enforces in shell)."""
    try:
        lo = int(os.environ.get("LA_REMOTE_PROXY_PORT_MIN") or 4141)
    except ValueError:
        lo = 4141
    try:
        hi = int(os.environ.get("LA_REMOTE_PROXY_PORT_MAX") or 4190)
    except ValueError:
        hi = 4190
    return min(lo, 4141), max(hi, 4190)


def _now() -> float:
    """Clock seam for tests: FA_HOLDERS_NOW (epoch seconds) overrides time.time() in sweep."""
    v = os.environ.get("FA_HOLDERS_NOW", "")
    try:
        return float(v) if v else time.time()
    except ValueError:
        return time.time()


def _stop_server(port, *, listener_pid=None, grace_s=10) -> bool:
    """SIGTERM the port's recorded pid (bounded wait, then SIGKILL) iff that pid is still the
    port's listener. Shared by EVERY stop path (stop_if_unheld, sweep, release --stop), so the
    LiteLLM proxy band hull is refused here, at the single choke point. The listener probe is
    injectable for tests."""
    lo, hi = _proxy_band()
    if lo <= int(port) <= hi:
        return False
    pid = _meta_pid(port)
    listener_pid = listener_pid or _listener_pid
    if pid is None or listener_pid(port) != pid or not _alive(pid):
        return False
    try:
        os.kill(pid, signal.SIGTERM)
        for _ in range(int(grace_s * 10)):
            if not _alive(pid) or _reaped(pid):
                return True
            time.sleep(0.1)
        os.kill(pid, signal.SIGKILL)
    except OSError:
        pass
    return True


def stop_if_unheld(port, *, attached=None, listener_pid=None, grace_s=10, settle_s=0.0) -> bool:
    """Stop the port's server iff it has no live holder, no attached session, and its recorded
    pid is still the listener. SIGTERM, bounded wait, then SIGKILL. True when it was stopped.
    settle_s > 0 waits that long and checks again before stopping, so a concurrent dispatch that
    just chose to REUSE this server (and registers its holder a moment later) wins the race.
    Probes default to the module's _attached/_listener_pid, resolved at call time (test seam)."""
    attached = attached or _attached

    def unheld():
        return lifecycle_enabled() and not live(port) and not attached(port)
    if not unheld():
        return False
    if settle_s > 0:
        time.sleep(settle_s)
        if not unheld():
            return False
    return _stop_server(port, listener_pid=listener_pid, grace_s=grace_s)


def _reaped(pid) -> bool:
    """A child of THIS process (tests) is a zombie until waited: count a zombie as stopped."""
    try:
        out = subprocess.run(["ps", "-o", "stat=", "-p", str(pid)], capture_output=True,
                             text=True, timeout=10).stdout.strip()
    except (OSError, subprocess.SubprocessError):
        return False
    return out.startswith("Z") or out == ""


def stop_detached(port, settle_s=3.0) -> None:
    """Hand the settle-and-stop to a detached child, so the caller (a dispatch returning its
    answer, a session exiting) never waits out the settle window."""
    subprocess.Popen([sys.executable, os.path.realpath(__file__), "stop", str(int(port)),
                      "--settle", str(settle_s)], stdin=subprocess.DEVNULL,
                     stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, start_new_session=True)


def reclaim(**stop_kw) -> list:
    """Drop holders whose owner is gone; stop servers left with no live holder. Returns ports stopped."""
    stopped = []
    root = meta_dir() / "holders"
    for d in sorted(root.glob("*")) if root.is_dir() else []:
        if not d.name.isdigit():
            continue
        for f, rec in _records(d.name):
            if not _is_live(rec):
                f.unlink(missing_ok=True)
        if not live(d.name) and stop_if_unheld(d.name, **stop_kw):
            stopped.append(int(d.name))
    return stopped


def unkeep(port) -> int:
    """Remove every `keep` holder of a port (la-evict.sh --unkeep); return how many went."""
    n = 0
    for f, rec in _records(port):
        if rec.get("kind") == "keep":
            f.unlink(missing_ok=True)
            n += 1
    return n


def _log_mtime(log_dir, port) -> float:
    """Newest mtime among this port's server logs — the best available 'last request' signal
    (backends log completed requests; the port number must not match inside a longer one)."""
    d = Path(log_dir)
    if not d.is_dir():
        return 0.0
    pat = re.compile(r"(^|[^0-9])%d([^0-9]|$)" % int(port))
    best = 0.0
    for f in d.glob("*.log"):
        if pat.search(f.name):
            try:
                best = max(best, f.stat().st_mtime)
            except OSError:
                pass
    return best


def sweep(idle_hours=6.0, *, now=None, attached=None, listener_pid=None, log_dir=None,
          grace_s=10) -> list:
    """Dispatch-only idle sweep (design Fallbacks.2): stop a server when every live holder is
    `once`/`run` — or it has no holder record at all (`unowned`) — AND it has been idle for
    >= idle_hours. A server with any `session` or `keep` holder is NEVER swept, the LiteLLM
    proxy band is never touched, and the csl switch OFF (lifecycle_enabled) sweeps nothing.
    Returns the ports stopped."""
    if not lifecycle_enabled():
        return []
    now = _now() if now is None else float(now)
    lo, hi = _proxy_band()
    log_dir = log_dir or os.environ.get("LA_EVICT_LOG_DIR") or str(Path.home() / ".claude" / "logs")
    root = meta_dir()
    ports = set()
    hd = root / "holders"
    if hd.is_dir():
        ports.update(int(d.name) for d in hd.glob("*") if d.name.isdigit())
    for m in root.glob("server_*.meta"):
        tail = m.stem.split("_", 1)[1]
        if tail.isdigit():
            ports.add(int(tail))
    stopped = []
    for port in sorted(ports):
        if lo <= port <= hi:
            continue
        live_h = live(port)
        if any(r.get("kind") in ("session", "keep") for r in live_h):
            continue
        last = _log_mtime(log_dir, port)
        for f in holder_dir(port).glob("*.json"):
            try:
                last = max(last, f.stat().st_mtime)
            except OSError:
                pass
        try:
            last = max(last, (root / f"server_{port}.meta").stat().st_mtime)
        except OSError:
            pass
        for r in live_h:
            last = max(last, float(r.get("created_at") or 0.0))
        if now - last < idle_hours * 3600:
            continue
        if (attached or _attached)(port):
            continue
        if _stop_server(port, listener_pid=listener_pid, grace_s=grace_s):
            stopped.append(port)
    return stopped


def main(argv=None) -> int:
    argv = sys.argv[1:] if argv is None else list(argv)
    if not argv or argv[0] in ("-h", "--help"):
        print((__doc__ or "").strip())
        return 0 if argv else 2
    cmd, rest = argv[0], argv[1:]
    stop = "--stop" in rest
    rest = [a for a in rest if a != "--stop"]
    try:
        if cmd == "status":
            ports = [rest[0]] if rest else sorted((p.name for p in (meta_dir() / "holders").glob("*")
                                                   if p.name.isdigit()), key=int)
            for port in ports:
                for rec in live(port):
                    exp = rec.get("expires_at")
                    print(f":{port} {rec['kind']:<7} owner={rec['owner_pid']} "
                          f"age={int(time.time() - rec['created_at'])}s"
                          + (f" reason={rec['reason']!r}" if rec.get("reason") else "")
                          + (f" expires_in={int(exp - time.time())}s" if exp else ""))
            return 0
        if cmd == "add":
            port, kind, owner = rest[0], rest[1], rest[2]
            opts = dict(zip(rest[3::2], rest[4::2]))
            unknown = set(opts) - {"--session", "--reason", "--for"}
            if unknown:
                raise ValueError(f"unknown option(s): {', '.join(sorted(unknown))}")
            dur = opts.get("--for")
            if kind == "keep" and not dur:
                # M5 QC finding 2: a keep without expiry must be refused loudly here too —
                # la-evict.sh --keep already refuses it; the API must not allow a different answer.
                raise ValueError("a `keep` holder needs --for SECONDS — without an expiry it would never end")
            print(add(port, kind, int(owner), session_id=opts.get("--session"),
                      reason=opts.get("--reason"),
                      expires_at=time.time() + float(dur) if dur else None))
            return 0
        if cmd == "release":
            left = release(rest[0], rest[1])
            if stop and not left:
                stop_detached(rest[0])        # settle + re-check off the caller's exit path
            return 0
        if cmd == "release-id":
            port = release_id(rest[0], stop=stop)
            print(f"released {rest[0]}" + (f" on :{port}" if port is not None else " (not found)"))
            return 0
        if cmd == "release-session":
            for port in release_session(rest[0]):
                if stop:
                    stop_detached(port)
            return 0
        if cmd == "stop":
            settle = float(rest[rest.index("--settle") + 1]) if "--settle" in rest else 0.0
            stop_if_unheld(int(rest[0]), settle_s=settle)
            return 0
        if cmd == "reclaim":
            for port in reclaim():
                print(f"stopped :{port} (no live holder)")
            return 0
        if cmd == "unkeep":
            n = unkeep(rest[0])
            print(f"removed {n} keep holder(s) on :{rest[0]}")
            return 0
        if cmd == "sweep":
            idle = 6.0
            if "--idle-hours" in rest:
                idle = float(rest[rest.index("--idle-hours") + 1])
            for port in sweep(idle_hours=idle):
                print(f"stopped :{port} (dispatch-only, idle >= {idle:g}h)")
            return 0
    except (IndexError, ValueError, RuntimeError) as exc:
        print(f"server_holders.py: {exc or 'missing argument'} (see --help)", file=sys.stderr)
        return 2
    print(f"server_holders.py: unknown command {cmd!r} (see --help)", file=sys.stderr)
    return 2


if __name__ == "__main__":
    sys.exit(main())
