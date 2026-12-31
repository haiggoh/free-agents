#!/usr/bin/env python3
"""Zero-spend Anthropic-Messages stand-in for the broker e2e (moved from the U7 probe fixture).

Usage: fake_anthropic_upstream.py PORT LOG [--status-on-validation CODE]

Binds 127.0.0.1 only. Appends one JSON line per request to LOG: path, model, stream,
max_tokens, header NAMES, and booleans only — never a header or credential VALUE:
  auth_present      an Authorization or x-api-key header was sent
  auth_is_expected  that credential equals $FAKE_EXPECT_KEY, or the CURRENT content of the file $FAKE_EXPECT_KEY_FILE
                    (re-read on every request, so a test can rotate the key under a running broker)
  cred_hash         first 12 hex of sha256(credential) — lets a test tell WHICH key arrived without ever writing it
  beta              the anthropic-beta header value (a feature flag, not a secret)
  refused           this credential is listed in the file $FAKE_REFUSE_KEYS_FILE (one credential per line, re-read on
                    every request): the request was answered 422 "Budget has been exceeded!" like the real gateway
  forbidden_seen    $FAKE_FORBID occurs anywhere in a header value or the body
Answers /v1/messages as one JSON message (stream false, with usage.input_tokens, what Desktop's
model-switch validation reads) or as an SSE stream; count_tokens as {"input_tokens": 10}.
--status-on-validation CODE answers every max_tokens==1 request with that HTTP status (429/5xx
drills for Review Focus 2).

Env: FAKE_INPUT_TOKENS (default 10), FAKE_EXPECT_KEY, FAKE_EXPECT_KEY_FILE, FAKE_REFUSE_KEYS_FILE, FAKE_FORBID.
"""
import argparse
import hashlib
import json
import os
from http.server import BaseHTTPRequestHandler, HTTPServer

ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
ap.add_argument("port", type=int)
ap.add_argument("log")
ap.add_argument("--status-on-validation", type=int, default=0)
ARGS = ap.parse_args()
INPUT_TOKENS = int(os.environ.get("FAKE_INPUT_TOKENS", "10"))
EXPECT = os.environ.get("FAKE_EXPECT_KEY", "")
FORBID = os.environ.get("FAKE_FORBID", "")
EXPECT_FILE = os.environ.get("FAKE_EXPECT_KEY_FILE", "")
REFUSE_FILE = os.environ.get("FAKE_REFUSE_KEYS_FILE", "")


def expected_key() -> str:
    return open(EXPECT_FILE).read().strip() if EXPECT_FILE else EXPECT


def refused_keys() -> set:
    try:
        return {ln.strip() for ln in open(REFUSE_FILE).read().splitlines() if ln.strip()} if REFUSE_FILE else set()
    except OSError:
        return set()


def ev(name, data):
    return f"event: {name}\ndata: {json.dumps(data)}\n\n".encode()


class H(BaseHTTPRequestHandler):
    def log_message(self, *a):
        pass

    def _send_json(self, status, obj):
        out = json.dumps(obj).encode()
        self.send_response(status)
        self.send_header("content-type", "application/json")
        self.send_header("content-length", str(len(out)))
        self.end_headers()
        self.wfile.write(out)

    def do_POST(self):
        body = self.rfile.read(int(self.headers.get("content-length", 0)) or 0)
        try:
            req = json.loads(body or b"{}")
        except ValueError:
            req = {}
        cred = self.headers.get("x-api-key") or (self.headers.get("authorization") or "").removeprefix("Bearer ")
        blob = body.decode("utf-8", "replace") + "".join(v for _, v in self.headers.items())
        row = {
            "path": self.path,
            "model": req.get("model"),
            "stream": req.get("stream"),
            "max_tokens": req.get("max_tokens"),
            "n_tools": len(req.get("tools") or []),
            "header_names": sorted(k.lower() for k in self.headers.keys()),
            "auth_present": bool(cred),
            "auth_is_expected": bool(expected_key()) and cred == expected_key(),
            "cred_hash": hashlib.sha256(cred.encode()).hexdigest()[:12] if cred else None,
            "beta": self.headers.get("anthropic-beta"),
            "refused": bool(cred) and cred in refused_keys(),
            "forbidden_seen": bool(FORBID) and FORBID in blob,
            "bookkeeping_seen": "fa_broker" in blob,  # the broker's own ledger stash must never reach an upstream
            "session_id": self.headers.get("x-claude-code-session-id"),
            "body_len": len(body),
        }
        with open(ARGS.log, "a") as f:
            f.write(json.dumps(row) + "\n")
        if row["refused"]:  # the real wall: 422 BEFORE any body byte, nothing served
            return self._send_json(422, {"type": "error", "error": {"type": "budget_exceeded", "message":
                                   "Budget has been exceeded! Key=Joyia-CodeX (sk-...abcd) Current cost: 40.01, Max budget: 40.0"}})
        if "count_tokens" in self.path:
            return self._send_json(200, {"input_tokens": 10})
        if ARGS.status_on_validation and req.get("max_tokens") == 1:
            return self._send_json(ARGS.status_on_validation, {"type": "error", "error": {"type": "overloaded_error", "message": "drill"}})
        m = req.get("model") or "x"
        usage = {"input_tokens": INPUT_TOKENS, "output_tokens": 1}
        if not req.get("stream"):
            return self._send_json(200, {"id": "msg_fake", "type": "message", "role": "assistant", "model": m,
                                         "content": [{"type": "text", "text": "ok"}], "stop_reason": "end_turn",
                                         "stop_sequence": None, "usage": usage})
        self.send_response(200)
        self.send_header("content-type", "text/event-stream")
        self.end_headers()
        self.wfile.write(ev("message_start", {"type": "message_start", "message": {
            "id": "msg_fake", "type": "message", "role": "assistant", "model": m, "content": [],
            "stop_reason": None, "usage": usage}}))
        self.wfile.write(ev("content_block_start", {"type": "content_block_start", "index": 0,
                                                    "content_block": {"type": "text", "text": ""}}))
        self.wfile.write(ev("content_block_delta", {"type": "content_block_delta", "index": 0,
                                                    "delta": {"type": "text_delta", "text": "ok"}}))
        self.wfile.write(ev("content_block_stop", {"type": "content_block_stop", "index": 0}))
        self.wfile.write(ev("message_delta", {"type": "message_delta", "delta": {"stop_reason": "end_turn"}, "usage": usage}))
        self.wfile.write(ev("message_stop", {"type": "message_stop"}))




def _lifeline(parent: int) -> None:
    """Exit once the process that started us is gone: a killed test run skips its teardown, and an
    orphan would otherwise hold its port forever (2026-12-29: 22 of them, 3-9 days old)."""
    import threading
    import time

    if parent == 1:  # started already orphaned: nobody to serve
        os._exit(0)

    def watch() -> None:
        while os.getppid() == parent:
            time.sleep(0.5)
        os._exit(0)
    threading.Thread(target=watch, daemon=True).start()


_lifeline(os.getppid())
HTTPServer(("127.0.0.1", ARGS.port), H).serve_forever()
