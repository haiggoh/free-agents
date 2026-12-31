#!/usr/bin/env python3
"""local-fallback-config.py — read one field from config/local-fallback.json (0.93.0).

The single reader for the local last-resort fallback config: session-fallbacks.py
builds the chain tail from it, remote-session.sh reads base_url through this helper,
and la_proxy_hooks.py reads the port and up-script path. One source, no copies.

Usage:
  local-fallback-config.py --field member|model_id|display|provider|base_url|port|host|up_script|state_dir|ram_alias|log
  local-fallback-config.py --help

Environment:
  LA_LOCAL_FALLBACK_CONFIG  config path override. Set but missing/corrupt = exit 3
                            naming the path (an explicit override never falls through
                            silently). Unset and the default file missing = empty
                            output, exit 0 (fail-open, same contract as
                            session-fallbacks.py's broken-models list).
"""
from __future__ import annotations  # spawners run this under /usr/bin/python3 (3.9)

import argparse
import json
import os
import sys
from pathlib import Path

FIELDS_TOP = ("member", "model_id", "display", "provider", "up_script", "state_dir",
              "ram_alias", "log")
FIELDS_SERVER = ("host", "port", "base_url")


def config_path() -> Path:
    override = os.environ.get("LA_LOCAL_FALLBACK_CONFIG")
    if override:
        return Path(override)
    return Path(__file__).resolve().parent.parent / "config" / "local-fallback.json"


def load_config() -> dict | None:
    """The parsed config; None when the default file is absent or unreadable (fail-open).
    A set-but-unreadable LA_LOCAL_FALLBACK_CONFIG raises ValueError naming it."""
    f = config_path()
    try:
        cfg = json.loads(f.read_text())
    except (OSError, ValueError) as exc:
        if os.environ.get("LA_LOCAL_FALLBACK_CONFIG"):
            raise ValueError(f"LA_LOCAL_FALLBACK_CONFIG='{f}' is unreadable ({exc})") from exc
        return None
    return cfg if isinstance(cfg, dict) else None


_LOOPBACK = ("127.0.0.1", "localhost", "::1")


def shared_server_for(alias: str, timeout: float = 2.0) -> tuple[int, str] | None:
    """(port, model_id) of the LIVE shared local server when it already serves `alias`'s weights,
    else None. Requests only: callers send work to it and never start, stop or reconfigure it
    (user 2026-12-28: reuse the live server instead of loading a second copy). Only a loopback
    host counts, so a private local prompt never leaves the machine."""
    try:
        cfg = load_config()
    except ValueError:
        return None
    if not cfg or not alias or cfg.get("ram_alias") != alias:
        return None
    server = cfg.get("server")
    if not isinstance(server, dict):
        return None
    host, port, model_id = server.get("host"), server.get("port"), cfg.get("model_id")
    if not isinstance(host, str) or host not in _LOOPBACK or not isinstance(port, int) \
            or not isinstance(model_id, str) or not model_id:
        return None
    import urllib.request
    try:
        # never the env/system proxy: a loopback probe sent to a proxy fails and the live server is missed
        opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
        with opener.open(f"http://{host}:{port}/v1/models", timeout=timeout) as resp:
            ids = {m.get("id") for m in json.load(resp).get("data", []) if isinstance(m, dict)}
    except Exception:  # down, slow, not OpenAI-shaped: start nothing new here, the caller falls back
        return None
    return (port, model_id) if model_id in ids else None


def field_value(cfg: dict, field: str):
    if field in FIELDS_SERVER:
        return (cfg.get("server") or {}).get(field, "")
    return cfg.get(field, "")


def main() -> int:
    p = argparse.ArgumentParser(
        description="Read one field from the local fallback config (0.93.0)")
    p.add_argument("--field", required=True, choices=FIELDS_TOP + FIELDS_SERVER)
    args = p.parse_args()
    f = config_path()
    overridden = bool(os.environ.get("LA_LOCAL_FALLBACK_CONFIG"))
    try:
        cfg = json.loads(f.read_text())
    except (OSError, ValueError) as exc:
        if overridden:
            print(f"local-fallback-config: LA_LOCAL_FALLBACK_CONFIG='{f}' is unreadable "
                  f"({exc}); an explicit override never falls through silently",
                  file=sys.stderr)
            return 3
        return 0  # default path simply absent: fail-open, empty output
    print(field_value(cfg, args.field))
    return 0


if __name__ == "__main__":
    sys.exit(main())
