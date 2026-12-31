#!/usr/bin/env python3
"""local_only_policy.py — the ONE place that decides when free-agents stays local-only.

User decision 2026-12-06: a configured provider key is the trust decision, so remote providers are
used freely by default. Local-only behaviour comes ONLY from two opt-in csl toggles (both OFF by
default), stored in the session-menu settings' local_registry section:

  agents_local_only          "Local sessions: ONLY local agents + handovers"
  cloud_dispatch_local_only  "Cloud sessions: ONLY local dispatches"

A session's kind comes from its ANTHROPIC_BASE_URL: a localhost URL on the LiteLLM proxy band
(LA_REMOTE_PROXY_PORT_MIN..MAX, default 4141-4190) is a REMOTE free-API session, any other
localhost URL a LOCAL model session, everything else CLOUD.

Usage: local_only_policy.py [--help]   prints the current session's kind and both decisions.
Env: ANTHROPIC_BASE_URL, LA_REMOTE_PROXY_PORT_MIN/MAX, FREE_AGENTS_CONFIG_DIR (settings dir).
"""
import os
import sys
from urllib.parse import urlparse

LOCAL_HOSTS = ("localhost", "127.0.0.1", "::1", "0.0.0.0")
BAND_DEFAULT = (4141, 4190)
LOCAL_KEY = "agents_local_only"
CLOUD_KEY = "cloud_dispatch_local_only"


def proxy_band(env) -> tuple:
    """(min, max) of the LiteLLM proxy band; a set-but-invalid bound aborts loudly."""
    bounds = []
    for name, default in zip(("LA_REMOTE_PROXY_PORT_MIN", "LA_REMOTE_PROXY_PORT_MAX"), BAND_DEFAULT):
        raw = env.get(name) or ""
        if raw and not raw.isdigit():
            raise ValueError(f"{name}={raw!r} is not a port number")
        bounds.append(int(raw) if raw else default)
    return bounds[0], bounds[1]


def session_kind(env) -> str:
    """'local' | 'remote' | 'cloud' for the session whose environment is `env`."""
    try:
        u = urlparse(env.get("ANTHROPIC_BASE_URL", "") or "")
        host, port = (u.hostname or ""), u.port
    except ValueError:
        return "cloud"
    if host not in LOCAL_HOSTS:
        return "cloud"
    here = os.path.dirname(os.path.realpath(__file__))
    if here not in sys.path:
        sys.path.insert(0, here)
    import fa_local_proxy  # sibling module
    if fa_local_proxy.paid_proxy(env.get("ANTHROPIC_BASE_URL", ""), env) is not None:
        return "cloud"  # 0.105.36: a loopback proxy to a paid gateway (the broker) is a cloud session
    lo, hi = proxy_band(env)
    return "remote" if port is not None and lo <= port <= hi else "local"


def _toggles() -> dict:
    """The local_registry section; unreadable settings read as all-OFF (the shipped default)."""
    try:
        import session_menu_state as sms
        return dict(sms.load(sms.config_dir()).local_registry)
    except Exception:
        return {}


def dispatch_local_only(env) -> bool:
    """True when dispatches from this session must use local lanes only."""
    kind = session_kind(env)
    t = _toggles()
    return (kind == "local" and bool(t.get(LOCAL_KEY))) or \
           (kind == "cloud" and bool(t.get(CLOUD_KEY)))


def handover_local_only(env) -> bool:
    """True when handovers/successor sessions launched from this session must be local."""
    return session_kind(env) == "local" and bool(_toggles().get(LOCAL_KEY))


def main(argv=None) -> int:
    argv = sys.argv[1:] if argv is None else argv
    if argv and argv[0] in ("-h", "--help"):
        print((__doc__ or "").strip())
        return 0
    if argv:
        print(f"local_only_policy.py: unknown argument {argv[0]!r} (see --help)", file=sys.stderr)
        return 2
    env = dict(os.environ)
    print(f"session kind: {session_kind(env)}")
    print(f"dispatch local-only: {'ON' if dispatch_local_only(env) else 'OFF'}")
    print(f"handover local-only: {'ON' if handover_local_only(env) else 'OFF'}")
    return 0


if __name__ == "__main__":
    sys.path.insert(0, os.path.dirname(os.path.realpath(__file__)))
    sys.exit(main())
