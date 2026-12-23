#!/usr/bin/env python3
"""The broker's PAID front: a stdlib HTTP server that owns the broker port (4135 by default).

It decides paid vs free through `handle_request` (unchanged from fa_broker.py) and:
  * paid requests go straight to JoyIA through `fa_broker_paid.forward_paid`
    (per-request 60 s key cache, rotate-and-retry once on a budget refusal);
  * free requests are reverse-proxied to LiteLLM on an internal loopback port,
    answered with a clear 503 JSON error when LiteLLM is down.

Deliberately stdlib-only: it imports fa_broker_paid and fa_broker_security (both stdlib)
and imports fa_broker only for handle_request/Binder — fa_broker's litellm import is
guarded behind `CustomLogger`, so importing it here can never pull litellm in. The
front therefore keeps serving paid Desktop traffic even when LiteLLM is dead.
"""

from __future__ import annotations

import argparse
import asyncio
import json
import os
import signal
import sys
import time
import urllib.error
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any, Mapping

BIN = Path(__file__).resolve().parent
if __package__ in (None, ""):
    sys.path.insert(0, str(BIN))

from fa_broker import handle_request, Binder  # noqa: E402  (stdlib-safe: litellm import guarded)
from fa_broker_ledger import record  # noqa: E402
from fa_broker_paid import PaidKey, PaidKeyError, forward_paid  # noqa: E402
from fa_broker_routes import Route, load_routes  # noqa: E402

DEFAULT_PORT = 4135
MAX_BODY = 64 * 1024 * 1024
_HEALTH = "/health"
_MESSAGES = "/v1/messages"
_COUNT_TOKENS = "/v1/messages/count_tokens"

# How long the front waits for LiteLLM to answer a free-route request before 503-ing.
_LITELLM_TIMEOUT_S = 8.0

LITELLM_NOT_RUNNING = "litellm-not-running"


class FrontHandler(BaseHTTPRequestHandler):
    """One request: decide paid vs free, then carry it."""

    server_version = "fa-broker-front/0.102.0"

    def log_message(self, *a):
        pass  # keep stderr clean; the proxy log already records what matters

    # -- tiny response helpers ------------------------------------------------

    def _send(self, status: int, headers: Mapping[str, str], body: bytes) -> None:
        self.send_response(status)
        for k, v in headers.items():
            kl = str(k).lower()
            if kl in ("content-length",):
                continue
            self.send_header(k, v)
        self.send_header("content-length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def _send_json(self, status: int, obj: Any) -> None:
        body = (json.dumps(obj) + "\n").encode()
        self._send(status, {"content-type": "application/json"}, body)

    # -- request body ---------------------------------------------------------

    def _read_body(self) -> bytes:
        length = int(self.headers.get("content-length") or 0)
        if length > MAX_BODY:
            return b""
        return self.rfile.read(length)

    def _lower_headers(self) -> dict:
        return {str(k).lower(): str(v) for k, v in self.headers.items()}

    # -- do_POST --------------------------------------------------------------

    def do_POST(self) -> None:  # noqa: N802  (http.server overrides camelCase)
        path = self.path.split("?")[0]
        raw = self._read_body()
        headers = self._lower_headers()
        app: FrontApp = self.server.app  # type: ignore[attr-defined]

        result = handle_request(
            headers, _json_body(raw), path,
            routes=app.routes, binder=app.binder, strict_free=app.strict_free,
            broker_key=app.broker_key, ledger_path=app.ledger_path,
        )
        action = result["action"]

        if action == "refuse":
            self._send_json(result["status"], {"error": {"message": result["body"]["error"]["message"]}})
            return

        if action == "count_tokens":  # free route, answered locally
            self._send_json(200, result["body"])
            return

        if action == "forward":
            ctx = result["ledger"]
            if ctx["kind"] == "paid":
                self._forward_paid(path, headers, raw, ctx)
            else:
                self._reverse_proxy_free(path, headers, raw, ctx)
            return

        self._send_json(500, {"error": {"message": f"unknown broker action: {action}"}})

    # -- paid: straight to JoyIA ----------------------------------------------

    def _forward_paid(self, path: str, headers: dict, raw: bytes, ctx: dict) -> None:
        app = self.server.app  # type: ignore[attr-defined]
        try:
            status, out_headers, body, retry = app.paid_front.forward_paid(
                "POST", path, headers, raw
            )
        except PaidKeyError as exc:  # helper failed past the stale window
            record(app.ledger_path, ts=time.time(), session_id=ctx["session_id"], model=ctx["model"],
                   route=ctx["route"], kind="paid", served_by=app.paid_front.paid_base,
                   in_tokens=None, out_tokens=None, status=503, retry="gave-up:helper")
            self._send_json(503, {"error": {"message": f"paid key unavailable: {exc}"}})
            return
        record(app.ledger_path, ts=time.time(), session_id=ctx["session_id"], model=ctx["model"],
               route=ctx["route"], kind="paid", served_by=app.paid_front.paid_base,
               in_tokens=None, out_tokens=None, status=status, retry=retry)
        self._send(status, out_headers, body)

    # -- free: reverse-proxy to LiteLLM ---------------------------------------

    def _reverse_proxy_free(self, path: str, headers: dict, raw: bytes, ctx: dict) -> None:
        app = self.server.app  # type: ignore[attr-defined]
        # A bound session's paid-named request follows its binding: rewrite the model to the
        # free route's wire name so LiteLLM (which knows free routes only) serves it.
        try:
            body_obj = json.loads(raw)
        except ValueError:
            body_obj = None
        if isinstance(body_obj, dict) and body_obj.get("model") != ctx["route"]:
            body_obj["model"] = ctx["route"]
            raw = json.dumps(body_obj).encode()
        status, out_headers, body = app.paid_front.reverse_proxy_free(path, headers, raw)
        if status >= 500:
            record(app.ledger_path, ts=time.time(), session_id=ctx["session_id"], model=ctx["model"],
                   route=ctx["route"], kind="free", served_by=f"http://127.0.0.1:{app.paid_front.internal_port}",
                   in_tokens=None, out_tokens=None, status=status, retry=None)
        self._send(status, out_headers, body)

    # -- GET /health ----------------------------------------------------------

    def do_GET(self) -> None:  # noqa: N802
        if self.path.split("?")[0] == _HEALTH:
            self._send_json(200, {"status": "ok"})
        else:
            self._send_json(404, {"error": {"message": "not found"}})


def app_ledger(handler: FrontHandler) -> Path:
    return handler.server.app.ledger_path  # type: ignore[attr-defined]


def _json_body(raw: bytes) -> Any:
    try:
        return json.loads(raw or b"{}")
    except ValueError:
        return {}



def assert_no_litellm() -> None:
    """Fail loudly if litellm leaked into this process: the front must never import it."""
    if "litellm" in sys.modules:
        raise RuntimeError("fa_broker_front imported litellm; the paid front must stay stdlib-only")


class _StdlibResponse:
    """urllib-based stand-in for an httpx streamed response (status_code, headers, aread,
    aiter_raw, aclose). Reads the whole body once; streaming callers get it as one chunk.
    That is byte-identical, which is what the paid wire requires."""

    def __init__(self, raw, status: int, headers: Mapping[str, str]):
        self._raw = raw
        self.status_code = status
        self.headers = dict(headers)
        self._body: bytes | None = None

    async def aread(self) -> bytes:
        if self._body is None:
            self._body = await asyncio.to_thread(self._raw.read)
        return self._body

    async def aiter_raw(self):
        yield await self.aread()

    async def aclose(self) -> None:
        await asyncio.to_thread(self._raw.close)


async def stdlib_send(method: str, url: str, headers: Mapping[str, str], body: bytes):
    """POST `body` to `url` with `headers` via urllib. Returns an httpx-like response,
    including for 4xx/5xx (HTTPError carries the body we must forward byte-identical)."""
    req = urllib.request.Request(url, data=body, headers=dict(headers), method=method)
    try:
        resp = urllib.request.urlopen(req)
    except urllib.error.HTTPError as exc:  # a refusal (422) is still a response we forward
        resp = exc
    return _StdlibResponse(resp, resp.status, resp.headers)


class PaidFront:
    """The paid lane's per-process state: key cache, rotation lock, base URL, routes."""

    def __init__(self, runtime: dict, broker_key: str):
        self.broker_key = broker_key
        self.paid_base = str(runtime["paid_base_url"]).rstrip("/")
        helper = runtime["helper"]
        self.key = PaidKey(helper, float(runtime["key_ttl_s"]))
        self.rotate = runtime.get("keyswitch_bin")
        self.lock = asyncio.Lock()
        self.internal_port = int(runtime["internal_port"])
        routes = runtime.get("routes") or []
        self.routes = {r["name"]: Route(name=r["name"], label=r["name"], kind=r["kind"],
                                        upstream=r.get("upstream", r["name"]),
                                        window=r.get("window"))
                       for r in routes}
        aux = runtime.get("aux_free_route")
        self.binder = Binder(aux_free_route=self.routes.get(aux) if aux else None)

    def forward_paid(self, method: str, path: str, headers: dict, body: bytes):
        """Run one forward_paid coroutine on a fresh event loop; drain the stream."""
        async def go():
            res = await forward_paid(
                stdlib_send, method=method, url=self.paid_base + path,
                inbound_headers=headers, body=body, key=self.key,
                rotate=self.rotate, lock=self.lock,
            )
            if res.stream is not None:
                body_out = b"".join([c async for c in res.stream])
            else:
                body_out = res.body or b""
            await res.close()
            return res.status, dict(res.headers), body_out, res.retry
        return asyncio.run(go())

    def reverse_proxy_free(self, path: str, headers: dict, body: bytes):
        """Reverse-proxy a free-route request to LiteLLM on the internal port.

        Returns (status, headers, body_bytes). A connection error -> 503 JSON naming the
        free lane, never a hang (timeout-bounded).
        """
        url = f"http://127.0.0.1:{self.internal_port}{path}"
        try:
            req = urllib.request.Request(url, data=body, headers=dict(headers), method="POST")
            with urllib.request.urlopen(req, timeout=_LITELLM_TIMEOUT_S) as resp:
                return resp.status, dict(resp.headers), resp.read()
        except urllib.error.HTTPError as exc:
            try:
                body_bytes = exc.read()
            except Exception:  # pragma: no cover - defensive
                body_bytes = b""
            return exc.code, dict(exc.headers), body_bytes
        except (OSError, urllib.error.URLError) as exc:
            payload = json.dumps({"error": {"message": f"free lane unavailable: LiteLLM on "
                                   f"127.0.0.1:{self.internal_port} is not running ({exc})"}}).encode()
            return 503, {"content-type": "application/json"}, payload


class FrontApp:
    """Holds the front's shared per-process state (one instance per server)."""

    def __init__(self, runtime: dict, broker_key: str, ledger_path: Path, strict_free: bool):
        self.paid_front = PaidFront(runtime, broker_key)
        self.routes = self.paid_front.routes
        self.binder = self.paid_front.binder
        self.ledger_path = ledger_path
        self.strict_free = strict_free
        self.broker_key = broker_key


def _load_runtime(state_dir: Path) -> dict:
    return json.loads((state_dir / "runtime.json").read_text(encoding="utf-8"))


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(
        prog="fa_broker_front",
        description="stdlib front for the Desktop broker: paid traffic straight to JoyIA, "
                    "free traffic reverse-proxied to LiteLLM on an internal port",
    )
    ap.add_argument("--port", type=int, default=DEFAULT_PORT, help=f"broker port (default {DEFAULT_PORT})")
    ap.add_argument("--state-dir", default=None, help="broker state dir (holds runtime.json + broker.key)")
    ap.add_argument("--self-check", action="store_true",
                    help="assert the front imports no litellm, print a JSON line, and exit")
    args = ap.parse_args(argv)

    assert_no_litellm()
    if args.self_check:
        print(json.dumps({"port": args.port, "litellm_imported": "litellm" in sys.modules}))
        return 0

    runtime = _load_runtime(Path(args.state_dir))
    key_file = Path(runtime["key_file"])
    broker_key = key_file.read_text(encoding="utf-8").strip()
    ledger_path = Path(runtime["ledger"])
    app = FrontApp(runtime, broker_key, ledger_path, bool(runtime.get("strict_free")))

    server = ThreadingHTTPServer(("127.0.0.1", args.port), FrontHandler)
    server.app = app  # type: ignore[attr-defined]
    print(json.dumps({"status": "front-listening", "port": args.port, "pid": os.getpid()}), flush=True)

    def _shutdown(*_):
        server.shutdown()
    signal.signal(signal.SIGTERM, _shutdown)
    signal.signal(signal.SIGINT, _shutdown)
    try:
        server.serve_forever()
    finally:
        server.server_close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

