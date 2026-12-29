#!/usr/bin/env python3
"""The broker's PAID LANE: a byte-faithful passthrough to JoyIA with a per-request key and
rotate-and-retry on a budget refusal (plan 2026-12-19, Increment C; fixes defect D8).

Why it exists. Desktop on the broker entry sends ALL its traffic to the broker. For paid models
LiteLLM was the wrong carrier on three counts, measured by probe P-B1 (2026-12-20): it dropped
`x-claude-code-session-id`, `x-app` and other headers of Default's wire; it fixed the JoyIA key at
process start (D8: after the first keyswitch flip every paid request used a dead key); and a
LiteLLM hook cannot retry a request. This module is the paid carrier instead:

  * `PaidKey` asks the credential helper PER REQUEST (60 s cache; the last good key serves up to
    10 min if the helper fails), so a keyswitch flip reaches running sessions within a minute;
  * `upstream_headers` sends Default's wire except host and credential, with exactly ONE
    credential under the scheme the request arrived with (what Desktop would have sent directly);
  * `forward_paid` streams the answer through untouched; when the gateway answers 422 "Budget has
    been exceeded" it asks `joyia-keyswitch refused --app desktop` to rotate (under a lock, so
    concurrent refusals rotate once) and retries ONCE — Desktop never sees the wall. Anything
    else (keyswitch cannot rotate, a second refusal, a non-budget 422) returns the ORIGINAL
    answer byte-identical, so the existing StopFailure -> takeover chain still works.

No HTTP library is imported here: the caller injects `send`, whose responses look like an httpx
streamed response (`status_code`, `headers`, `aread()`, `aiter_raw()`, `aclose()`). The key value is
never logged, never in an error message, never in a ledger row.
"""

from __future__ import annotations

import argparse
import asyncio
import os
import re
import subprocess
import sys
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any, AsyncIterator, Awaitable, Callable, Mapping, Optional

BIN = Path(__file__).resolve().parent
if __package__ in (None, ""):
    sys.path.insert(0, str(BIN))

from fa_broker_security import scrub_upstream_headers  # noqa: E402

BUDGET_MARKER = "Budget has been exceeded"
KEY_STALE_MAX_S = 600.0       # the last good key may serve this long when the helper fails
HELPER_TIMEOUT_S = 15.0
KEYSWITCH_TIMEOUT_S = 8.0
# recomputed by the HTTP client for the new request; everything else of Default's wire is kept
_HOP_BY_HOP = frozenset({"connection", "keep-alive", "proxy-authenticate", "proxy-authorization", "te",
                         "trailer", "trailers", "transfer-encoding", "upgrade", "content-length"})


class PaidKeyError(RuntimeError):
    """The helper could not produce a key. The message never contains the helper's output."""


def _run_helper(argv: list) -> str:
    try:
        proc = subprocess.run(argv, capture_output=True, text=True, timeout=HELPER_TIMEOUT_S)
    except (OSError, subprocess.TimeoutExpired) as exc:
        raise PaidKeyError(f"credential helper could not run ({exc.__class__.__name__})") from None
    key = proc.stdout.strip()
    if proc.returncode != 0 or not key:
        raise PaidKeyError(f"credential helper failed (exit {proc.returncode}) or printed nothing")
    return key


class PaidKey:
    """The JoyIA key for Desktop, from `<helper> desktop`, cached for `ttl_s` seconds (D8)."""

    def __init__(self, helper_argv: list, ttl_s: float, *, clock: Callable[[], float] = time.monotonic,
                 run: Callable[[list], str] = _run_helper):
        self._argv, self._ttl, self._clock, self._run = list(helper_argv), float(ttl_s), clock, run
        self._key: Optional[str] = None
        self._good_at = float("-inf")
        self._fresh_until = float("-inf")

    def get(self) -> str:
        now = self._clock()
        if self._key is not None and now < self._fresh_until:
            return self._key
        try:
            key = self._run(self._argv)
        except PaidKeyError:
            if self._key is not None and now - self._good_at < KEY_STALE_MAX_S:
                return self._key  # stale-while-error beats failing every request
            raise
        self._key, self._good_at, self._fresh_until = key, now, now + self._ttl
        return key

    def invalidate(self) -> None:
        self._fresh_until = float("-inf")

    def __repr__(self) -> str:  # never the value
        return f"PaidKey(ttl={self._ttl:g}s, have_key={self._key is not None})"


def upstream_headers(inbound: Mapping[str, str], key: str) -> dict:
    """Default's wire minus host and credentials, plus ONE credential in the scheme it arrived with."""
    bearer = any(str(k).lower() == "authorization" and str(v).lower().startswith("bearer ")
                 for k, v in inbound.items())
    out = {k: v for k, v in scrub_upstream_headers(inbound).items() if str(k).lower() not in _HOP_BY_HOP}
    # httpx would add `gzip, deflate` itself: a compressed stream hides its usage from the ledger tap, and the
    # shipped LiteLLM path sent none either. Identity is always acceptable to the client.
    for k in [k for k in out if str(k).lower() == "accept-encoding"]:
        del out[k]
    out["accept-encoding"] = "identity"
    if bearer:
        out["authorization"] = f"Bearer {key}"
    else:
        out["x-api-key"] = key
    return out


@dataclass
class PaidResult:
    status: int
    headers: dict
    body: Optional[bytes]                      # set when the answer was read (an error); else None
    stream: Optional[AsyncIterator[bytes]]     # set for a streamed success
    retry: str                                 # none | rotated | already-rotated | gave-up:<why>
    close: Callable[[], Awaitable[None]]


Sender = Callable[[str, str, dict, bytes], Awaitable[Any]]
Rotator = Callable[[str], Awaitable[int]]


def _response_headers(resp) -> dict:
    return {k: v for k, v in dict(resp.headers).items() if str(k).lower() not in _HOP_BY_HOP}


async def _noop() -> None:
    return None


def _streamed(resp, retry: str) -> PaidResult:
    return PaidResult(resp.status_code, _response_headers(resp), None, resp.aiter_raw(), retry, resp.aclose)


async def _read_result(resp, retry: str, raw: Optional[bytes] = None) -> PaidResult:
    data = raw if raw is not None else await resp.aread()
    await resp.aclose()
    return PaidResult(resp.status_code, _response_headers(resp), data, None, retry, _noop)


def _is_budget_refusal(status: int, raw: bytes) -> bool:
    return status == 422 and BUDGET_MARKER in raw.decode("utf-8", "replace")


async def forward_paid(send: Sender, *, url: str, inbound_headers: Mapping[str, str], body: bytes, key: PaidKey,
                       rotate: Optional[Rotator], lock: asyncio.Lock, method: str = "POST") -> PaidResult:
    used = await asyncio.to_thread(key.get)
    resp = await send(method, url, upstream_headers(inbound_headers, used), body)
    if resp.status_code != 422:
        return _streamed(resp, "none")
    raw = await resp.aread()
    if not _is_budget_refusal(resp.status_code, raw):
        return await _read_result(resp, "none", raw)
    note = "gave-up:no-rotator"
    fresh = used
    try:
        async with lock:  # concurrent refusals rotate once: the second waiter finds the key already moved
            current = await asyncio.to_thread(key.get)
            if current != used:
                note, fresh = "already-rotated", current
            elif rotate is not None:
                rc = await rotate(raw.decode("utf-8", "replace"))
                if rc == 0:
                    key.invalidate()
                    fresh = await asyncio.to_thread(key.get)
                    note = "rotated" if fresh != used else "gave-up:same-key"
                else:
                    note = f"gave-up:{rc}"
    except BaseException:  # a key fetch that raises, or a cancelled request: never strand the refused response
        await asyncio.shield(resp.aclose())
        raise
    if note not in ("rotated", "already-rotated"):
        return await _read_result(resp, note, raw)  # the ORIGINAL refusal, byte-identical
    await resp.aclose()
    retry_resp = await send(method, url, upstream_headers(inbound_headers, fresh), body)
    if retry_resp.status_code == 422:  # refused again: no second rotation, hand it back as it is
        return await _read_result(retry_resp, note)
    return _streamed(retry_resp, note)


_IN_TOKENS = re.compile(rb'"input_tokens"\s*:\s*(\d+)')
_OUT_TOKENS = re.compile(rb'"output_tokens"\s*:\s*(\d+)')
_TAP_BYTES = 8192


def usage_from(head: bytes, tail: bytes) -> tuple:
    """(input_tokens, output_tokens) of a response from its first and last bytes: an SSE stream announces the input
    tokens in `message_start` (the head) and the final output tokens in `message_delta` (the tail); a plain JSON
    message carries both. None when absent — never a guess."""
    first_in = _IN_TOKENS.search(head)
    outs = _OUT_TOKENS.findall(tail) or _OUT_TOKENS.findall(head)
    return (int(first_in.group(1)) if first_in else None, int(outs[-1]) if outs else None)


async def tapped(stream: AsyncIterator[bytes], on_done: Callable[[bytes, bytes], None],
                 close: Optional[Callable[[], Awaitable[None]]] = None) -> AsyncIterator[bytes]:
    """Yield `stream` byte-for-byte while remembering its first and last 8 KB; call `on_done(head, tail)` exactly
    once when it ends — also when the client disconnects (the generator is closed) or the upstream breaks — and
    close the upstream response. A client disconnect makes Starlette cancel the response task and skip its
    background callback, so THIS finally is the only place that reliably releases the connection (found by the
    independent security review, 2026-12-20)."""
    head, tail = b"", b""
    try:
        async for chunk in stream:
            if len(head) < _TAP_BYTES:
                head += chunk[:_TAP_BYTES - len(head)]
            tail = (tail + chunk)[-_TAP_BYTES:]
            yield chunk
    finally:
        try:
            on_done(head, tail)
        finally:
            if close is not None:
                await asyncio.shield(close())  # shielded: a second cancellation must not strand the connection


async def paid_count_or_none(forward: Callable[[], Awaitable["PaidResult"]]) -> Optional["PaidResult"]:
    """The paid count_tokens answer, or None when JoyIA cannot give one (any exception, any non-200). Desktop asks
    ~60x per run, so a failing count is worse than an estimate: the caller answers from its local estimate."""
    try:
        res = await forward()
    except Exception:
        return None
    if res.status == 200:
        return res
    await res.close()
    return None


async def rotate_via_keyswitch(keyswitch_bin: str, refusal_text: str, *, timeout_s: float = KEYSWITCH_TIMEOUT_S) -> int:
    """`joyia-keyswitch refused --app desktop` with the refusal on stdin. Returns its exit code,
    124 when it did not answer in time (killed), 127 when it could not run."""
    try:
        proc = await asyncio.create_subprocess_exec(
            keyswitch_bin, "refused", "--app", "desktop", stdin=asyncio.subprocess.PIPE,
            stdout=asyncio.subprocess.DEVNULL, stderr=asyncio.subprocess.DEVNULL)
    except OSError:
        return 127
    try:
        await asyncio.wait_for(proc.communicate(refusal_text.encode("utf-8")), timeout=timeout_s)
    except asyncio.TimeoutError:
        proc.kill()
        await proc.wait()
        return 124
    return proc.returncode if proc.returncode is not None else 1


def main(argv: list | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.parse_args(argv)
    return 0


# -- newest paid version per tier (plan 2026-12-28 Task 6; user: "Tier aliases + live labels") ---------------------

PAID_TIER_ALIASES = {"sonnet": "claude-sonnet", "haiku": "claude-haiku", "opus": "claude-opus"}
_VERSIONED = re.compile(r"claude-(sonnet|haiku|opus)-(\d+)-(\d+)")


def make_fetch(base_url: str, timeout_s: float = 3.0) -> Callable[[str, str], Any]:
    """GET <base><path> with the paid key in the headers only; returns parsed JSON (raises on any failure)."""
    import json as _json
    import urllib.request
    import fa_tls

    def fetch(path: str, key: str) -> Any:
        req = urllib.request.Request(base_url.rstrip("/") + path, headers={
            "x-api-key": key, "authorization": f"Bearer {key}", "anthropic-version": "2023-06-01"})
        with urllib.request.urlopen(req, timeout=timeout_s, context=fa_tls.client_context()) as r:
            return _json.loads(r.read())
    return fetch


def discover_paid_versions(key: str, *, fetch: Callable[[str, str], Any]) -> Optional[dict]:
    """{tier: {target, label, supports_1m}} for each tier alias the gateway maps to a versioned Claude model, or None
    when the gateway cannot be read. Reads ONLY the model id from each row's litellm_params (rows may carry keys)."""
    try:
        info, models = fetch("/model/info", key), fetch("/v1/models", key)
        rows, listed = info["data"], models["data"]
        if not isinstance(rows, list) or not isinstance(listed, list):
            return None
    except Exception:  # unreachable, refused, malformed: the caller keeps the static routes
        return None
    max_in = {m.get("id"): m.get("max_input_tokens") for m in listed if isinstance(m, dict)}
    out: dict = {}
    for tier, alias in PAID_TIER_ALIASES.items():
        row = next((r for r in rows if isinstance(r, dict) and r.get("model_name") == alias), None)
        model = str(((row or {}).get("litellm_params") or {}).get("model") or "")
        m = _VERSIONED.search(model)
        if m is None or m.group(1) != tier:
            continue
        window = max_in.get(alias)
        out[tier] = {"target": f"claude-{tier}-{m.group(2)}-{m.group(3)}",
                     "label": f"Claude {tier.capitalize()} {m.group(2)}.{m.group(3)}",
                     "supports_1m": isinstance(window, int) and window >= 1_000_000}
    return out or None


def note_tier_moves(state_dir: Path, versions: Optional[dict]) -> list:
    """Compare with the last recorded targets (state/paid-versions.json); record the new ones; queue one notice
    line per tier that moved (state/paid-notice.txt). The first look records without announcing."""
    import json as _json
    if not versions:
        return []
    rec_path, notice_path = state_dir / "paid-versions.json", state_dir / "paid-notice.txt"
    try:
        before = _json.loads(rec_path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        before = None
    if not isinstance(before, dict):
        before = {}  # first look (or an unreadable record): record only, announce nothing
    moved = []
    for tier, v in versions.items():
        old = before.get(tier)
        if isinstance(old, dict) and old.get("target") != v["target"]:
            moved.append(f"{tier} now serves {v['label']} (was {old.get('label') or old.get('target')})")
    tmp = rec_path.with_suffix(".tmp")  # atomic: a torn record would re-baseline and swallow a move (M1 review)
    tmp.write_text(_json.dumps(versions) + "\n", encoding="utf-8")
    os.replace(tmp, rec_path)
    if moved:
        with open(notice_path, "a", encoding="utf-8") as fh:
            fh.write("".join(line + "\n" for line in moved))
    return moved


def take_tier_notice(state_dir: Path) -> str:
    """The queued tier-move lines, joined, and clear them (shown once); '' when none."""
    path = state_dir / "paid-notice.txt"
    try:
        text = path.read_text(encoding="utf-8").strip()
    except OSError:
        return ""
    try:
        path.unlink()
    except OSError:  # shown now even if it cannot be cleared (it may show again: better than never)
        pass
    return "; ".join(text.splitlines())


if __name__ == "__main__":
    raise SystemExit(main())
