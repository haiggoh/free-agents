"""Codex provider commands for fa-broker. Never edit a client's configuration."""
from __future__ import annotations

import http.client
import json
from pathlib import Path
import sys

from fa_broker_codex import credential


def parser(sub):
    cmd = sub.add_parser("codex", help="free-only Codex provider",
                         description="Show, refresh or render the Codex provider. Env: FA_BROKER_STATE_DIR.")
    modes = cmd.add_subparsers(dest="operation", required=True)
    for op, help_text in (("status", "show the available model count"), ("refresh", "reload the CSL inventory"),
                          ("auth", "machine-only credential for the free provider"),
                          ("render", "write an additive TOML snippet to a new file")):
        child = modes.add_parser(op, help=help_text, description=help_text + ". Env: FA_BROKER_STATE_DIR.")
        if op == "render":
            child.add_argument("--out", required=True, type=Path)


def render(port, door):
    base = f"http://127.0.0.1:{port}/codex/v1"
    return f"""
[model_providers.free_agents]
name = "Free agents (CSL)"
base_url = "{base}"
wire_api = "responses"
model_catalog_url = "{base}/models"
supports_websockets = false

[model_providers.free_agents.auth]
command = {json.dumps(str(door), ensure_ascii=False)}
args = ["codex", "auth"]
refresh_interval_ms = 60000
"""


def run(args, directory, live):
    try:
        state = json.loads((directory / "state.json").read_text())
        if live(directory / "state.json") != (int(state["pid"]), state["proc_start"]):
            raise ValueError("broker is not running")
        port = int(state["port"])
        if not 1 <= port <= 65535:
            raise ValueError("invalid broker port")
        if args.operation == "render":
            door = Path(__file__).resolve().with_name("fa-broker")
            with args.out.open("x", encoding="utf-8") as f:
                f.write(render(port, door))
            return 0
        key_file = directory / "broker.key"
        if key_file.is_symlink() or key_file.stat().st_mode & 0o077:
            raise ValueError("broker key needs private file permissions")
        token = credential(key_file.read_text().strip())
        if args.operation == "auth":
            if sys.stdout.isatty():
                raise ValueError("auth is for the Codex credential pipe only")
            sys.stdout.write(token)
            return 0
        conn = http.client.HTTPConnection("127.0.0.1", port, timeout=75)
        try:
            refresh = args.operation == "refresh"
            conn.request("POST" if refresh else "GET", "/codex/v1/" + ("refresh" if refresh else "models"),
                         body=b"{}" if refresh else None, headers={"Authorization": "Bearer " + token})
            resp = conn.getresponse()
            if resp.status != 200:
                raise ValueError(f"broker HTTP {resp.status}, check broker version and configuration")
            doc = json.load(resp)
            print(json.dumps({"port": port, "eligible": len(doc["models"]),
                              "version": doc.get("version"), "excluded": doc.get("excluded", [])}))
        finally:
            conn.close()
        return 0
    except (KeyError, TypeError, ValueError, RuntimeError, OSError, http.client.HTTPException) as exc:
        print(f"fa-broker codex: {exc}", file=sys.stderr)
        return 1
