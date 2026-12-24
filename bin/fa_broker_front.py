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
import threading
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
from fa_broker_admission import count_tokens_reply  # noqa: E402
from fa_broker_ledger import record  # noqa: E402
import fa_broker_paid as fbp  # noqa: E402  (usage_from for the ledger tap)
from fa_broker_paid import PaidKey, PaidKeyError, forward_paid, paid_count_or_none  # noqa: E402
from fa_broker_routes import Route, load_routes  # noqa: E402
from fa_broker_security import scrub_upstream_headers  # noqa: E402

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

        if action == "count_tokens":  # free route: answered (and ledgered) locally by handle_request
            self._send_json(200, result["body"])
            return

        ctx = result["ledger"]
        if path.endswith("/count_tokens"):  # paid count: JoyIA's answer or the local estimate
            self._paid_count_tokens(headers, raw, ctx)
            return
        if ctx["kind"] == "paid":
            self._forward_paid(path, headers, raw, ctx)
        else:
            self._reverse_proxy_free(path, headers, raw, ctx)

    # -- paid: straight to JoyIA (streamed) ------------------------------------

    def _forward_paid(self, path: str, headers: dict, raw: bytes, ctx: dict) -> None:
        app = self.server.app  # type: ignore[attr-defined]
        pf = app.paid_front
        try:
            res = pf.paid_result(path, headers, raw)
        except PaidKeyError as exc:  # helper failed past the stale window
            record(app.ledger_path, ts=time.time(), in_tokens=None, out_tokens=None, status=503, **ctx)
            self._send_json(503, {"error": {"message": f"paid key unavailable: {exc}"}})
            return
        except Exception as exc:
            record(app.ledger_path, ts=time.time(), in_tokens=None, out_tokens=None, status=502, **ctx)
            self._send_json(502, {"error": {"message": f"paid upstream unavailable: {exc.__class__.__name__}"}})
            return
        head, tail = b"", b""
        try:
            self.send_response(res.status)
            for k, v in res.headers.items():
                self.send_header(k, v)  # fbp already stripped hop-by-hop headers
            self.end_headers()
            if res.stream is not None:
                agen = res.stream
                while True:
                    try:
                        chunk = pf.loop.run(agen.__anext__())
                    except StopAsyncIteration:
                        break
                    if len(head) < 8192:
                        head += chunk[:8192 - len(head)]
                    tail = (tail + chunk)[-8192:]
                    self.wfile.write(chunk)
            else:
                head = tail = res.body or b""
                self.wfile.write(res.body or b"")
            tokens_in, tokens_out = fbp.usage_from(head, tail)
            record(app.ledger_path, ts=time.time(), in_tokens=tokens_in, out_tokens=tokens_out,
                   status=res.status, retry=res.retry, **ctx)
        except (BrokenPipeError, ConnectionResetError):
            record(app.ledger_path, ts=time.time(), in_tokens=None, out_tokens=None,
                   status=res.status, retry=res.retry, **ctx)  # the row is still the request's outcome
        finally:
            try:
                pf.loop.run(res.close())
            except Exception:
                pass

    # -- paid count_tokens: JoyIA's answer, or the local estimate (Desktop asks ~60x/run)

    def _paid_count_tokens(self, headers: dict, raw: bytes, ctx: dict) -> None:
        app = self.server.app  # type: ignore[attr-defined]
        pf = app.paid_front
        res = None
        try:
            res = pf.paid_count_or_none("/v1/messages/count_tokens", headers, raw)
        except Exception:
            res = None
        if res is not None:
            body = res.body
            if body is None and res.stream is not None:
                body = pf.loop.run(_drain_stream(res.stream))
            pf.loop.run(res.close())
            record(app.ledger_path, ts=time.time(), in_tokens=None, out_tokens=None,
                   status=200, retry=res.retry, **ctx)
            self._send(res.status, res.headers, body or b"")
            return
        reply = count_tokens_reply(_json_body(raw))
        record(app.ledger_path, ts=time.time(), in_tokens=reply["input_tokens"], out_tokens=None,
               status=200, **{**ctx, "served_by": "local-estimate"})
        self._send_json(200, reply)

    # -- free: reverse-proxy to LiteLLM ---------------------------------------

    def _reverse_proxy_free(self, path: str, headers: dict, raw: bytes, ctx: dict) -> None:
        app = self.server.app  # type: ignore[attr-defined]
        pf = app.paid_front
        # A bound session's paid-named request follows its binding: rewrite the model to the
        # free route's wire name so LiteLLM (which knows free routes only) serves it.
        try:
            body_obj = json.loads(raw)
        except ValueError:
            body_obj = None
        if isinstance(body_obj, dict) and body_obj.get("model") != ctx["route"]:
            body_obj["model"] = ctx["route"]
            raw = json.dumps(body_obj).encode()
        # LiteLLM authenticates with the broker key (its master-key layer); the client's
        # own credential never rides along. scrub_upstream_headers drops credentials,
        # host and forwarded headers; hop-by-hop and content-length are re-set here.
        fwd = scrub_upstream_headers(headers)
        for k in [k for k in fwd if str(k).lower() in
                  ("content-length", "connection", "keep-alive", "transfer-encoding", "accept-encoding")]:
            del fwd[k]
        fwd["x-api-key"] = app.broker_key
        fwd["accept-encoding"] = "identity"  # LiteLLM's answer must stay readable (not gzipped)
        fwd["content-length"] = str(len(raw))
        try:
            resp = pf.open_free(path, fwd, raw)
        except (OSError, urllib.error.URLError) as exc:
            # LiteLLM down: paid traffic keeps working; free gets a clear, fast error
            record(app.ledger_path, ts=time.time(), in_tokens=None, out_tokens=None, status=503, **ctx)
            self._send_json(503, {"error": {"message": f"free lane unavailable: LiteLLM on "
                                        f"127.0.0.1:{pf.internal_port} is not running ({exc})"}})
            return
        try:
            self.send_response(resp.status)
            for k, v in resp.headers.items():
                if str(k).lower() in ("connection", "keep-alive", "transfer-encoding", "content-length"):
                    continue
                self.send_header(k, v)
            self.end_headers()
            while True:
                chunk = resp.read(65536)  # streamed: free SSE reaches Desktop as it arrives
                if not chunk:
                    break
                self.wfile.write(chunk)
        except (BrokenPipeError, ConnectionResetError):
            pass  # the client went away; LiteLLM's hooks still ledger the outcome
        finally:
            resp.close()

    # -- GET /health (also /health/liveliness: start's readiness probe and any external check) --

    def do_GET(self) -> None:  # noqa: N802
        if self.path.split("?")[0] in (_HEALTH, "/health/liveliness"):
            self._send_json(200, {"status": "ok"})
        else:
            self._send_json(404, {"error": {"message": "not found"}})


def _drain_stream(stream) -> bytes:
    async def go():
        return b"".join([c async for c in stream])
    return asyncio.run(go())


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
    aiter_raw, aclose). `aiter_raw` reads the socket incrementally, so a paid SSE answer
    streams to Desktop as it arrives (byte-identical, which is what the paid wire requires);
    `aread` is used for refusals, which are read in full anyway."""

    _CHUNK = 65536

    def __init__(self, raw, status: int, headers: Mapping[str, str]):
        self._raw = raw
        self.status_code = int(status)
        self.headers = dict(headers)
        self._body: bytes | None = None

    async def aread(self) -> bytes:
        if self._body is None:
            self._body = await asyncio.to_thread(self._raw.read)
        return self._body

    async def aiter_raw(self):
        while True:
            chunk = await asyncio.to_thread(self._raw.read, self._CHUNK)
            if not chunk:
                break
            yield chunk

    async def aclose(self) -> None:
        await asyncio.to_thread(self._raw.close)


class LoopThread:
    """One persistent event loop on its own thread. Every paid coroutine in this process
    runs on IT, so the shared rotation asyncio.Lock binds to exactly one loop (a lock used
    from per-request loops would raise 'bound to a different event loop' on concurrent
    refusals), and handler threads can pull stream chunks one at a time."""

    def __init__(self):
        self.loop = asyncio.new_event_loop()
        self.thread = threading.Thread(target=self.loop.run_forever, daemon=True, name="fa-broker-front-loop")
        self.thread.start()

    def run(self, coro):
        """Run `coro` on the loop thread; block the caller until it is done."""
        return asyncio.run_coroutine_threadsafe(coro, self.loop).result()

    def stop(self) -> None:
        self.loop.call_soon_threadsafe(self.loop.stop)
        self.thread.join(timeout=5)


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
        self.loop = LoopThread()

    def _paid_coro(self, path: str, headers: dict, body: bytes):
        return forward_paid(
            stdlib_send, method="POST", url=self.paid_base + path,
            inbound_headers=headers, body=body, key=self.key,
            rotate=self.rotate, lock=self.lock,
        )

    def paid_result(self, path: str, headers: dict, body: bytes):
        """forward_paid on the shared loop thread. The PaidResult's stream stays open;
        the caller drains it chunk by chunk (also on this loop) and must close it."""
        return self.loop.run(self._paid_coro(path, headers, body))

    def paid_count_or_none(self, path: str, headers: dict, body: bytes):
        """JoyIA's count_tokens answer, or None when it cannot give one (Desktop asks
        ~60x per run: a failing count degrades to the local estimate, never an error)."""
        async def go():
            return await paid_count_or_none(lambda: self._paid_coro(path, headers, body))
        return self.loop.run(go())

    def close(self) -> None:
        self.loop.stop()

    def open_free(self, path: str, headers: dict, body: bytes):
        """POST to LiteLLM on the internal port; returns the raw urllib response (an
        HTTPError IS a response and is returned as such). Raises OSError/URLError when
        LiteLLM is down — the caller turns that into the 503 JSON. Bounded by
        _LITELLM_TIMEOUT_S: never a hang."""
        url = f"http://127.0.0.1:{self.internal_port}{path}"
        req = urllib.request.Request(url, data=body, headers=dict(headers), method="POST")
        try:
            return urllib.request.urlopen(req, timeout=_LITELLM_TIMEOUT_S)
        except urllib.error.HTTPError as exc:
            return exc


class FrontApp:
    """Holds the front's shared per-process state (one instance per server)."""

    def __init__(self, runtime: dict, broker_key: str, ledger_path: Path, strict_free: bool):
        self.paid_front = PaidFront(runtime, broker_key)
        self.routes = self.paid_front.routes
        self.binder = self.paid_front.binder
        self.ledger_path = ledger_path
        self.strict_free = strict_free
        self.broker_key = broker_key

    def close(self) -> None:
        self.paid_front.close()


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
        # shutdown() blocks until serve_forever exits; the signal handler runs in the
        # serve_forever thread itself, so stopping from here would deadlock.
        threading.Thread(target=server.shutdown, daemon=True).start()
    signal.signal(signal.SIGTERM, _shutdown)
    signal.signal(signal.SIGINT, _shutdown)
    try:
        server.serve_forever()
    finally:
        server.server_close()
        app.close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

