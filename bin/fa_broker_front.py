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
import math
import os
import signal
import socket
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

from fa_broker import ConfigError, handle_request, Binder, state_dir as broker_state_dir  # noqa: E402  (stdlib-safe: litellm import guarded)
from fa_broker_admission import count_tokens_reply  # noqa: E402
from fa_broker_ledger import record  # noqa: E402
import fa_broker_paid as fbp  # noqa: E402  (usage_from for the ledger tap)
import fa_broker_local  # noqa: E402  (local routes: loaded on first use, served here, never by LiteLLM)
from fa_broker_paid import PaidKey, PaidKeyError, forward_paid, paid_count_or_none  # noqa: E402
from fa_broker_routes import Route, load_routes, models_payload  # noqa: E402
from fa_broker_security import check_inbound, scrub_upstream_headers  # noqa: E402
import fa_tls  # noqa: E402  (one TLS client context for every remote HTTPS caller)

DEFAULT_PORT = 4135
MAX_BODY = 64 * 1024 * 1024
_HEALTH = "/health"
_MESSAGES = "/v1/messages"
_COUNT_TOKENS = "/v1/messages/count_tokens"
_MODELS = "/v1/models"

# How long the front waits for LiteLLM to answer a free-route request before 503-ing.
# Measured live 2026-12-27: a saturated NVIDIA lane completes through LiteLLM after ~90-150 s, and the old 8 s
# turned every one into an instant 503 while LiteLLM kept the abandoned upstream call alive. Free sessions allow a
# request 1800 s (remote-session.sh API_TIMEOUT_MS, user 12-27), and LiteLLM's own deployments are capped at the
# same value, so the front never gives up before LiteLLM does.
_LITELLM_TIMEOUT_DEFAULT_S = 1800.0


def _litellm_timeout() -> float:
    """Free-lane bound; FA_BROKER_LITELLM_TIMEOUT_S overrides it (an invalid override aborts)."""
    raw = os.environ.get("FA_BROKER_LITELLM_TIMEOUT_S")
    if raw is None:
        return _LITELLM_TIMEOUT_DEFAULT_S
    try:
        t = float(raw)
    except ValueError:
        raise ConfigError(f"FA_BROKER_LITELLM_TIMEOUT_S must be a number of seconds, got {raw!r}")
    if not math.isfinite(t) or t <= 0:  # float() takes nan/inf: inf = wait forever, nan breaks settimeout
        raise ConfigError(f"FA_BROKER_LITELLM_TIMEOUT_S must be a positive, finite number of seconds, got {raw!r}")
    return t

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

    def _read_body(self) -> tuple[bytes, int | None]:
        """(body, error_status). error_status is 413 (over limit) or 400 (bad content-length)."""
        raw_len = self.headers.get("content-length")
        try:
            length = int(raw_len) if raw_len is not None else 0
        except ValueError:
            return b"", 400  # a non-numeric content-length is a malformed request, not a 500
        if length < 0:
            return b"", 400  # a negative content-length would make rfile.read(-5) block until the
                             # client closes, hanging a handler thread forever; refuse it instead
        if length > MAX_BODY:
            return b"", 413
        return self.rfile.read(length), None

    def _lower_headers(self) -> dict:
        return {str(k).lower(): str(v) for k, v in self.headers.items()}

    # -- do_POST --------------------------------------------------------------

    def do_POST(self) -> None:  # noqa: N802  (http.server overrides camelCase)
        app: FrontApp = self.server.app  # type: ignore[attr-defined]
        app.enter()  # /health's in-flight count: fa-broker-restart.sh restarts only at 0
        try:
            self._post()
        finally:
            app.leave()

    def _post(self) -> None:
        path = self.path.split("?")[0]
        raw, body_error = self._read_body()
        headers = self._lower_headers()
        if body_error is not None:
            self._send_json(body_error, {"error": {"message": f"request body rejected ({body_error})"}})
            return
        app: FrontApp = self.server.app  # type: ignore[attr-defined]

        if path.startswith("/codex/"):
            from fa_broker_codex import handle
            handle(self, path, headers, raw, MAX_BODY)
            return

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
        route = app.routes.get(ctx.get("route"))
        if route is not None and route.upstream.startswith("local:"):
            self._proxy_local(path, headers, raw, ctx, route.upstream[len("local:"):])
        elif ctx["kind"] == "paid":
            self._forward_paid(path, headers, raw, ctx)
        else:
            self._reverse_proxy_free(path, headers, raw, ctx)

    # -- local: load on first use, then straight to the local server (streamed) ---------

    def _proxy_local(self, path: str, headers: dict, raw: bytes, ctx: dict, alias: str) -> None:
        app = self.server.app  # type: ignore[attr-defined]
        row = {**ctx, "served_by": f"local:{alias}"}
        try:
            if app.local_pool is None:
                raise fa_broker_local.LocalLoadError(f"{alias}: the broker was started without local routes")
            port, model = app.local_pool.port_for(alias)
            resp = fa_broker_local.forward(port, model, path, headers, raw, timeout=_litellm_timeout())
        except (fa_broker_local.LocalLoadError, OSError, urllib.error.URLError) as exc:
            # a failed or slow load is one route's problem: a fast, named 503; paid and remote free keep working
            record(app.ledger_path, ts=time.time(), in_tokens=None, out_tokens=None, status=503, **row)
            self._send_json(503, {"error": {"message": f"local model {alias} failed to load: {exc}"}})
            return
        status = resp.status
        try:
            self.send_response(resp.status)
            for k, v in resp.headers.items():
                if str(k).lower() in ("connection", "keep-alive", "transfer-encoding", "content-length"):
                    continue
                self.send_header(k, v)
            self.end_headers()
            while True:
                try:
                    chunk = resp.read(65536)
                except OSError:  # the local server stalled or died mid-body: headers are out, so stop and ledger it
                    status = 502
                    break
                if not chunk:
                    break
                self.wfile.write(chunk)
        except (BrokenPipeError, ConnectionResetError):
            status = 499  # the client went away: a truncated answer is not a success row
        except OSError:
            status = 502
        finally:
            resp.close()
            record(app.ledger_path, ts=time.time(), in_tokens=None, out_tokens=None, status=status, **row)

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
        status, tokens_in, tokens_out = res.status, None, None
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
                    except Exception:  # upstream timed out or died mid-body: headers are out, so stop and ledger it
                        status = 502
                        break
                    if len(head) < 8192:
                        head += chunk[:8192 - len(head)]
                    tail = (tail + chunk)[-8192:]
                    self.wfile.write(chunk)
            else:
                head = tail = res.body or b""
                self.wfile.write(res.body or b"")
            tokens_in, tokens_out = fbp.usage_from(head, tail)
        except (BrokenPipeError, ConnectionResetError):
            pass  # the client went away; the row is still the request's outcome
        except OSError:
            status = 502
        finally:
            try:
                record(app.ledger_path, ts=time.time(), in_tokens=tokens_in, out_tokens=tokens_out,
                       status=status, retry=res.retry, **ctx)
            finally:  # a failing ledger write must never leak the upstream response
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
                body = _drain_stream(res.stream)  # already runs its own event loop
            pf.loop.run(res.close())
            record(app.ledger_path, ts=time.time(), in_tokens=None, out_tokens=None,
                   status=res.status, retry=res.retry, **ctx)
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
            # LiteLLM down, or outlasted the bound while its upstream crawls: paid traffic keeps
            # working; free gets a clear, fast error that names which of the two happened.
            reason = getattr(exc, "reason", None)
            if isinstance(exc, socket.timeout) or isinstance(reason, socket.timeout):
                msg = (f"free lane slow: LiteLLM on 127.0.0.1:{pf.internal_port} did not answer "
                       f"within {_litellm_timeout():g}s (upstream saturated or paused); "
                       f"retry or pick another route")
            else:
                msg = (f"free lane unavailable: LiteLLM on 127.0.0.1:{pf.internal_port} "
                       f"is not running ({exc})")
            record(app.ledger_path, ts=time.time(), in_tokens=None, out_tokens=None, status=503, **ctx)
            self._send_json(503, {"error": {"message": msg}})
            return
        try:
            self.send_response(resp.status)
            for k, v in resp.headers.items():
                if str(k).lower() in ("connection", "keep-alive", "transfer-encoding", "content-length"):
                    continue
                self.send_header(k, v)
            self.end_headers()
            while True:
                chunk = getattr(resp, "read1", resp.read)(65536)  # deliver SSE before the socket closes
                if not chunk:
                    break
                self.wfile.write(chunk)
        except (BrokenPipeError, ConnectionResetError):
            pass  # the client went away; LiteLLM's hooks still ledger the outcome
        finally:
            resp.close()

    # -- GET /health (also /health/liveliness: start's readiness probe and any external check) --

    def do_GET(self) -> None:  # noqa: N802
        path = self.path.split("?")[0]
        if path.startswith("/codex/"):
            from fa_broker_codex import handle
            handle(self, path, self._lower_headers(), None, MAX_BODY)
            return
        if path in (_HEALTH, "/health/liveliness"):
            app: FrontApp = self.server.app  # type: ignore[attr-defined]
            self._send_json(200, {"status": "ok", "inflight": app.inflight, "version": app.version})
        elif path == _MODELS:  # Desktop's model discovery: same loopback/origin/key checks as /v1/messages
            app: FrontApp = self.server.app  # type: ignore[attr-defined]
            refused = check_inbound(self._lower_headers(), app.broker_key, 0, MAX_BODY)
            if refused is not None:
                self._send_json(refused[0], {"error": {"message": refused[1]}})
            else:
                self._send_json(200, models_payload(list(app.routes.values()), app.paid_models, app.paid_versions))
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


def _upstream_timeout() -> float:
    """Bound for blocking upstream calls (JoyIA paid, LiteLLM free): never hangs a request."""
    raw = os.environ.get("FA_BROKER_UPSTREAM_TIMEOUT_S", "30")
    try:
        t = float(raw)
    except ValueError:
        raise ConfigError(f"FA_BROKER_UPSTREAM_TIMEOUT_S must be a number of seconds, got {raw!r}")
    if not math.isfinite(t) or t <= 0:  # float() takes nan/inf: inf = wait forever, nan breaks settimeout
        raise ConfigError(f"FA_BROKER_UPSTREAM_TIMEOUT_S must be a positive, finite number of seconds, got {raw!r}")
    return t


async def stdlib_send(method: str, url: str, headers: Mapping[str, str], body: bytes):
    """POST `body` to `url` with `headers` via urllib on a thread (the shared LoopThread
    must never block). Returns an httpx-like response, including for 4xx/5xx (HTTPError
    carries the body we must forward byte-identical). JoyIA sits behind corporate TLS
    inspection, so the client context comes from fa_tls (verified 0.54.0 Task 0)."""
    req = urllib.request.Request(url, data=body, headers=dict(headers), method=method)
    ctx = fa_tls.client_context()
    try:
        resp = await asyncio.to_thread(
            urllib.request.urlopen, req, timeout=_upstream_timeout(), context=ctx,
        )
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
        ks = runtime.get("keyswitch_bin")  # a PATH; forward_paid awaits a rotator coroutine, exactly as fa_broker's hook builds it
        self.rotate = (lambda text: fbp.rotate_via_keyswitch(ks, text)) if ks else None
        self.lock = asyncio.Lock()
        self.internal_port = int(runtime["internal_port"])
        routes = runtime.get("routes") or []
        self.routes = {r["name"]: Route(name=r["name"], label=r.get("label") or r["name"], kind=r["kind"],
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
        _litellm_timeout(): never a hang."""
        url = f"http://127.0.0.1:{self.internal_port}{path}"
        req = urllib.request.Request(url, data=body, headers=dict(headers), method="POST")
        # fa_tls.context is passed for policy compliance (the TLS test scans every urlopen site);
        # for this loopback http URL urllib ignores it.
        try:
            return urllib.request.urlopen(
                req, timeout=_litellm_timeout(), context=fa_tls.client_context(),
            )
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
        self.paid_models = runtime.get("paid_models") or []  # an older runtime.json without it offers free routes only
        self.paid_versions = runtime.get("paid_versions")  # tier -> live label; None keeps Default's paid rows as they are
        self.version = runtime.get("version")  # the plugin version start ran from; None = an older runtime.json
        from fa_broker_codex import Sessions
        self.codex = Sessions()
        self.inflight = 0
        self._inflight_lock = threading.Lock()
        local = runtime.get("local")
        self.local_pool = fa_broker_local.LocalPool(local["hotswap"], float(local["load_s"])) if local else None

    def enter(self) -> None:
        with self._inflight_lock:
            self.inflight += 1

    def leave(self) -> None:
        with self._inflight_lock:
            self.inflight -= 1

    def close(self) -> None:
        self.paid_front.close()


def _load_runtime(state_dir: Path) -> dict:
    return json.loads((state_dir / "runtime.json").read_text(encoding="utf-8"))


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(
        prog="fa_broker_front",
        description="stdlib front for the Desktop broker: paid traffic straight to JoyIA, "
                    "free traffic reverse-proxied to LiteLLM on an internal port",
        epilog="environment: FA_BROKER_STATE_DIR (state dir), FA_BROKER_UPSTREAM_TIMEOUT_S "
               "(paid bound, default 30), FA_BROKER_LITELLM_TIMEOUT_S (free-lane bound, "
               "default 1800)",
    )
    ap.add_argument("--port", type=int, default=DEFAULT_PORT, help=f"broker port (default {DEFAULT_PORT})")
    ap.add_argument("--state-dir", default=None,
                    help="broker state dir (holds runtime.json + broker.key); default: FA_BROKER_STATE_DIR "
                    "or the broker's default state dir")
    ap.add_argument("--self-check", action="store_true",
                    help="assert the front imports no litellm, print a JSON line, and exit")
    args = ap.parse_args(argv)
    try:  # checked at start: per request, a bad value escaped the handler and dropped the connection
        _litellm_timeout()
    except ConfigError as exc:
        print(f"fa_broker_front: {exc}", file=sys.stderr)
        return 2

    assert_no_litellm()
    if args.self_check:
        print(json.dumps({"port": args.port, "litellm_imported": "litellm" in sys.modules}))
        return 0

    state_dir = Path(args.state_dir) if args.state_dir is not None else broker_state_dir()
    runtime = _load_runtime(state_dir)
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

