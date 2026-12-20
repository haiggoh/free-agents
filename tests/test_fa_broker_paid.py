"""The broker's PAID LANE (plan 2026-12-19, Increment C: tasks C2-C4; defect D8).

Desktop on the broker entry sends its paid requests to the broker; the broker must (1) carry them to
JoyIA byte-for-byte except host and credential, (2) fetch the JoyIA key PER REQUEST (60 s cache) so a
keyswitch flip reaches running sessions (D8: the key used to be read once at start), and (3) when the
gateway refuses with 422 "Budget has been exceeded", ask keyswitch to rotate and retry ONCE, so the
session never sees the wall. No HTTP library is needed here: the core takes an injected sender whose
responses look like an httpx streamed response (status_code, headers, aread, aiter_raw, aclose).
"""
import asyncio
import hashlib
import json
import stat
import subprocess
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "bin"))
import fa_broker_paid as fbp  # noqa: E402

REFUSAL = json.dumps({"type": "error", "error": {"type": "budget_exceeded", "message":
                      "Budget has been exceeded! Key=Joyia-Code4 (sk-...3quw) Current cost: 40.1, Max budget: 40.0"}}).encode()
SSE = [b"event: message_start\ndata: {}\n\n", b"event: content_block_delta\ndata: {\"d\":1}\n\n", b"event: message_stop\ndata: {}\n\n"]


class Clock:
    def __init__(self):
        self.t = 1000.0

    def __call__(self):
        return self.t


class FakeResp:
    def __init__(self, status, chunks, headers=None):
        self.status_code, self._chunks, self.headers = status, chunks, headers or {"content-type": "text/event-stream"}
        self.closed = False

    async def aread(self):
        return b"".join(self._chunks)

    async def aiter_raw(self):
        for c in self._chunks:
            yield c

    async def aclose(self):
        self.closed = True


class Upstream:
    """Scripted gateway: refuses credential `bad` with the 422 wall, answers any other with an SSE stream."""

    def __init__(self, bad="KEY-A", bad_status_body=REFUSAL, bad_status=422):
        self.bad, self.calls, self.bad_status, self.bad_body = bad, [], bad_status, bad_status_body

    async def __call__(self, method, url, headers, body):
        cred = headers.get("x-api-key") or headers.get("authorization", "").replace("Bearer ", "")
        self.calls.append({"url": url, "headers": dict(headers), "body": body, "cred": cred})
        if cred == self.bad:
            return FakeResp(self.bad_status, [self.bad_body], {"content-type": "application/json"})
        return FakeResp(200, list(SSE))


def make_key(values, ttl=60.0, clock=None):
    """A PaidKey whose helper returns values.pop(0)-style: `values` is a mutable list whose [0] is current."""
    runs = []

    def run(argv):
        runs.append(argv)
        v = values[0]
        if isinstance(v, Exception):
            raise v
        return v

    return fbp.PaidKey(["helper", "desktop"], ttl, clock=clock or Clock(), run=run), runs


def drain(result):
    async def go():
        out = b""
        if result.stream is not None:
            async for c in result.stream:
                out += c
        return (result.body if result.body is not None else b"") + out
    return asyncio.run(go())


def fwd(upstream, key, rotate, inbound=None, lock=None, body=b'{"model":"claude-sonnet","stream":true}'):
    inbound = inbound or {"x-api-key": "BROKER-KEY", "anthropic-beta": "b1,b2", "x-claude-code-session-id": "sid-1"}
    return asyncio.run(fbp.forward_paid(upstream, url="https://gw.example/v1/messages?beta=true", inbound_headers=inbound,
                                        body=body, key=key, rotate=rotate, lock=lock or asyncio.Lock()))


# ---- PaidKey (D8) ----

def test_the_key_is_cached_for_the_ttl_and_refetched_after_it():
    clock = Clock()
    vals = ["KEY-ONE"]
    key, runs = make_key(vals, ttl=60, clock=clock)
    assert key.get() == "KEY-ONE"
    vals[0] = "KEY-TWO"
    clock.t += 30
    assert key.get() == "KEY-ONE" and len(runs) == 1, "inside the TTL the helper must not run again"
    clock.t += 31
    assert key.get() == "KEY-TWO" and len(runs) == 2


def test_invalidate_makes_the_next_get_fetch_again():
    vals = ["KEY-ONE"]
    key, runs = make_key(vals)
    key.get()
    vals[0] = "KEY-TWO"
    key.invalidate()
    assert key.get() == "KEY-TWO" and len(runs) == 2


def test_a_failing_helper_serves_the_last_good_key_for_ten_minutes_then_raises():
    clock = Clock()
    vals = ["KEY-ONE"]
    key, _ = make_key(vals, ttl=60, clock=clock)
    key.get()
    vals[0] = fbp.PaidKeyError("helper exit 1")
    clock.t += 120
    assert key.get() == "KEY-ONE", "stale-while-error beats failing every request"
    clock.t += 600
    with pytest.raises(fbp.PaidKeyError):
        key.get()


def test_a_key_that_was_never_fetched_cannot_be_invented():
    key, _ = make_key([fbp.PaidKeyError("helper exit 7")])
    with pytest.raises(fbp.PaidKeyError, match="exit 7"):
        key.get()


def test_the_key_value_never_appears_in_an_error_or_repr(capfd):
    key, _ = make_key(["SECRET-VALUE-NEVER-PRINTED"])
    key.get()
    assert "SECRET-VALUE-NEVER-PRINTED" not in repr(key) and "SECRET-VALUE-NEVER-PRINTED" not in str(vars(key).get("_argv"))
    out = capfd.readouterr()
    assert "SECRET-VALUE-NEVER-PRINTED" not in out.out + out.err


def test_the_real_helper_runner_reads_stdout_and_reports_only_the_exit_code(tmp_path):
    ok = tmp_path / "ok"
    ok.write_text("#!/bin/sh\necho 'real-key-value'\n")
    bad = tmp_path / "bad"
    bad.write_text("#!/bin/sh\necho 'LEAKY-STDOUT'\nexit 3\n")
    for p in (ok, bad):
        p.chmod(p.stat().st_mode | stat.S_IXUSR)
    assert fbp._run_helper([str(ok), "desktop"]) == "real-key-value"
    with pytest.raises(fbp.PaidKeyError) as e:
        fbp._run_helper([str(bad), "desktop"])
    assert "3" in str(e.value) and "LEAKY-STDOUT" not in str(e.value)


# ---- the wire ----

def test_credentials_never_leave_and_exactly_one_is_added_under_the_scheme_it_arrived_with():
    inbound = {"Authorization": "Bearer BROKER-KEY", "x-api-key": "PLANTED-BROKER", "Cookie": "c=1", "Host": "127.0.0.1:4135",
               "X-Forwarded-For": "1.2.3.4", "anthropic-beta": "a,b", "x-app": "cli", "x-claude-code-session-id": "sid",
               "content-length": "99", "connection": "keep-alive", "accept-encoding": "gzip"}
    out = fbp.upstream_headers(inbound, "PAID-KEY")
    low = {k.lower(): v for k, v in out.items()}
    assert low["authorization"] == "Bearer PAID-KEY" and "x-api-key" not in low  # bearer in -> bearer out, ONE credential
    for gone in ("cookie", "host", "x-forwarded-for", "content-length", "connection"):
        assert gone not in low, gone
    for kept in ("anthropic-beta", "x-app", "x-claude-code-session-id", "accept-encoding"):
        assert kept in low, f"{kept} must survive: the paid wire is Default's wire except host and credential"
    assert "BROKER-KEY" not in json.dumps(out) and "PLANTED-BROKER" not in json.dumps(out)
    assert low["accept-encoding"] == "identity", "a compressed stream would hide its usage from the ledger tap"
    out2 = fbp.upstream_headers({"x-api-key": "BROKER-KEY"}, "PAID-KEY")
    assert {k.lower(): v for k, v in out2.items()} == {"x-api-key": "PAID-KEY", "accept-encoding": "identity"}


def test_a_paid_request_streams_through_byte_identical_and_unrotated():
    up = Upstream(bad="NOPE")
    key, _ = make_key(["KEY-B"])
    res = fwd(up, key, rotate=None)
    assert res.status == 200 and res.retry == "none"
    assert hashlib.sha256(drain(res)).hexdigest() == hashlib.sha256(b"".join(SSE)).hexdigest()
    assert up.calls[0]["body"] == b'{"model":"claude-sonnet","stream":true}'
    assert up.calls[0]["headers"]["anthropic-beta"] == "b1,b2"
    assert up.calls[0]["cred"] == "KEY-B" and "BROKER-KEY" not in json.dumps(up.calls[0]["headers"])


# ---- rotate and retry (C4) ----

def test_a_budget_refusal_rotates_once_and_the_client_never_sees_the_422():
    vals = ["KEY-A"]
    key, _ = make_key(vals)
    up = Upstream(bad="KEY-A")
    seen = []

    async def rotate(text):
        seen.append(text)
        vals[0] = "KEY-B"  # what `joyia-keyswitch refused` does to the helper's answer
        return 0

    res = fwd(up, key, rotate)
    assert res.status == 200 and res.retry == "rotated", (res.status, res.retry)
    assert drain(res) == b"".join(SSE)
    assert len(seen) == 1 and "Budget has been exceeded" in seen[0]
    assert [c["cred"] for c in up.calls] == ["KEY-A", "KEY-B"]


def test_two_concurrent_refusals_rotate_once_and_both_succeed():
    vals = ["KEY-A"]
    key, _ = make_key(vals)
    up = Upstream(bad="KEY-A")
    calls = []

    async def rotate(text):
        calls.append(1)
        await asyncio.sleep(0.05)
        vals[0] = "KEY-B"
        return 0

    async def both():
        lock = asyncio.Lock()
        a = fbp.forward_paid(up, url="u", inbound_headers={"x-api-key": "K"}, body=b"{}", key=key, rotate=rotate, lock=lock)
        b = fbp.forward_paid(up, url="u", inbound_headers={"x-api-key": "K"}, body=b"{}", key=key, rotate=rotate, lock=lock)
        return await asyncio.gather(a, b)

    ra, rb = asyncio.run(both())
    assert (ra.status, rb.status) == (200, 200)
    assert len(calls) == 1, "one rotation for two refusals (Review Focus 3)"
    assert sorted([ra.retry, rb.retry]) == ["already-rotated", "rotated"]


@pytest.mark.parametrize("rc", [1, 3, 4, 124])
def test_when_keyswitch_cannot_rotate_the_original_422_is_returned_byte_identical(rc):
    key, _ = make_key(["KEY-A"])
    up = Upstream(bad="KEY-A")

    async def rotate(text):
        return rc

    res = fwd(up, key, rotate)
    assert res.status == 422 and res.retry == f"gave-up:{rc}"
    assert drain(res) == REFUSAL, "the original refusal must reach Desktop unchanged (so StopFailure -> takeover still works)"
    assert len(up.calls) == 1


def test_a_non_budget_422_is_passed_through_and_keyswitch_is_not_asked():
    key, _ = make_key(["KEY-A"])
    other = json.dumps({"error": {"message": "prompt is too long"}}).encode()
    up = Upstream(bad="KEY-A", bad_status_body=other)
    asked = []

    async def rotate(text):
        asked.append(text)
        return 0

    res = fwd(up, key, rotate)
    assert res.status == 422 and res.retry == "none" and drain(res) == other and asked == []


def test_a_retry_that_is_refused_again_returns_that_422_and_rotates_no_second_time():
    vals = ["KEY-A"]
    key, _ = make_key(vals)

    class AlwaysRefuse(Upstream):
        async def __call__(self, method, url, headers, body):
            self.calls.append({"cred": headers.get("x-api-key")})
            return FakeResp(422, [REFUSAL], {"content-type": "application/json"})

    up = AlwaysRefuse()
    n = []

    async def rotate(text):
        n.append(1)
        vals[0] = "KEY-B"
        return 0

    res = fwd(up, key, rotate)
    assert res.status == 422 and len(n) == 1 and len(up.calls) == 2


def test_rotation_that_leaves_the_same_key_is_not_retried():
    key, _ = make_key(["KEY-A"])
    up = Upstream(bad="KEY-A")

    async def rotate(text):
        return 0  # keyswitch said ok but the helper still answers KEY-A

    res = fwd(up, key, rotate)
    assert res.status == 422 and res.retry == "gave-up:same-key" and len(up.calls) == 1


def test_the_keyswitch_runner_is_bounded_and_returns_the_exit_code(tmp_path):
    fast = tmp_path / "ks-fast"
    fast.write_text("#!/bin/sh\ncat >/dev/null\nexit 4\n")
    slow = tmp_path / "ks-slow"
    slow.write_text("#!/bin/sh\nsleep 30\n")
    for p in (fast, slow):
        p.chmod(p.stat().st_mode | stat.S_IXUSR)
    assert asyncio.run(fbp.rotate_via_keyswitch(str(fast), "refusal text", timeout_s=5)) == 4
    t0 = __import__("time").monotonic()
    assert asyncio.run(fbp.rotate_via_keyswitch(str(slow), "refusal text", timeout_s=0.5)) == 124
    assert __import__("time").monotonic() - t0 < 5, "a hung keyswitch must not hang the request"
    assert asyncio.run(fbp.rotate_via_keyswitch(str(tmp_path / "missing"), "x", timeout_s=1)) == 127


def test_the_keyswitch_runner_passes_the_refusal_on_stdin(tmp_path):
    out = tmp_path / "stdin.txt"
    ks = tmp_path / "ks"
    ks.write_text(f"#!/bin/sh\ncat > '{out}'\nexit 0\n")
    ks.chmod(ks.stat().st_mode | stat.S_IXUSR)
    assert asyncio.run(fbp.rotate_via_keyswitch(str(ks), "Budget has been exceeded! Key=X", timeout_s=5)) == 0
    assert out.read_text() == "Budget has been exceeded! Key=X"
    assert subprocess.run([str(ks), "refused", "--app", "desktop"], input="x", text=True).returncode == 0


# ---- usage for the ledger: read from the stream WITHOUT touching it ----

def test_usage_is_read_from_an_sse_stream_head_and_tail():
    head = b'event: message_start\ndata: {"type":"message_start","message":{"usage":{"input_tokens":1234,"output_tokens":1}}}\n\n'
    tail = b'event: message_delta\ndata: {"type":"message_delta","usage":{"output_tokens":77}}\n\nevent: message_stop\ndata: {}\n\n'
    assert fbp.usage_from(head, tail) == (1234, 77)


def test_usage_is_read_from_a_plain_json_message():
    body = b'{"id":"m","type":"message","usage":{"input_tokens":10,"output_tokens":1}}'
    assert fbp.usage_from(body, body) == (10, 1)


def test_missing_or_garbage_usage_is_none_not_a_guess():
    assert fbp.usage_from(b"", b"") == (None, None)
    assert fbp.usage_from(b"not json at all", b"input_tokens: lots") == (None, None)


def test_the_tap_yields_every_byte_unchanged_and_reports_usage_once_even_if_the_client_stops_early():
    chunks = [b'{"usage":{"input_tokens":5,"output_tokens":2}}'[:20], b'{"usage":{"input_tokens":5,"output_tokens":2}}'[20:]]
    done = []

    async def gen():
        for c in chunks:
            yield c

    async def run(stop_after=None):
        out = b""
        tap = fbp.tapped(gen(), lambda head, tail: done.append((head, tail)))
        async for c in tap:
            out += c
            if stop_after and len(out) >= stop_after:
                await tap.aclose()
                break
        return out

    assert asyncio.run(run()) == b"".join(chunks) and len(done) == 1
    done.clear()
    asyncio.run(run(stop_after=5))
    assert len(done) == 1, "the callback must fire exactly once even when the client disconnects mid-stream"


# ---- paid count_tokens: JoyIA's answer, or None so the caller can estimate locally (Desktop asks ~60x per run) ----

def test_a_paid_count_is_returned_when_joyia_answers_200():
    async def ok():
        return fbp.PaidResult(200, {}, b'{"input_tokens": 7}', None, "none", fbp._noop)
    res = asyncio.run(fbp.paid_count_or_none(ok))
    assert res is not None and res.body == b'{"input_tokens": 7}'


def test_a_paid_count_is_none_on_any_exception_so_the_caller_can_estimate():
    async def boom():
        raise ConnectionError("gateway unreachable")
    assert asyncio.run(fbp.paid_count_or_none(boom)) is None
    async def nokey():
        raise fbp.PaidKeyError("helper exit 1")
    assert asyncio.run(fbp.paid_count_or_none(nokey)) is None


def test_a_paid_count_is_none_on_a_non_200_and_the_response_is_closed():
    closed = []
    async def close():
        closed.append(1)
    async def refused():
        return fbp.PaidResult(422, {}, REFUSAL, None, "gave-up:4", close)
    assert asyncio.run(fbp.paid_count_or_none(refused)) is None
    assert closed == [1], "a response we do not return must still be closed"


# ---- findings of the independent security review (Gemini 3.8 Flash, 2026-12-20): connections must not leak ----

def test_the_tap_closes_the_upstream_when_the_client_disconnects_mid_stream():
    """Starlette cancels the response task on a client disconnect and SKIPS its background callback, so the
    only reliable place to close the upstream response is the stream's own finally."""
    closed = []

    async def gen():
        yield b"one"
        yield b"two"

    async def close():
        closed.append(1)

    async def run():
        tap = fbp.tapped(gen(), lambda h, t: None, close)
        async for _ in tap:
            await tap.aclose()  # the client went away after the first chunk
            break

    asyncio.run(run())
    assert closed == [1]


def test_the_tap_closes_the_upstream_after_a_complete_stream_too():
    closed = []

    async def gen():
        yield b"x"

    async def close():
        closed.append(1)

    async def run():
        return [c async for c in fbp.tapped(gen(), lambda h, t: None, close)]

    assert asyncio.run(run()) == [b"x"] and closed == [1]


def test_a_failure_while_rotating_closes_the_first_refused_response():
    """The key fetch after a successful rotation can raise (helper down past the 10-minute stale window)."""
    clock = Clock()
    vals = ["KEY-A"]
    key, _ = make_key(vals, ttl=60, clock=clock)
    first = {}

    class Tracking(Upstream):
        async def __call__(self, method, url, headers, body):
            resp = await super().__call__(method, url, headers, body)
            first.setdefault("resp", resp)
            return resp

    async def rotate(text):
        clock.t += 700                        # the last good key is now older than the stale window ...
        vals[0] = fbp.PaidKeyError("helper exit 1")  # ... and the helper is down
        return 0

    with pytest.raises(fbp.PaidKeyError):
        fwd(Tracking(bad="KEY-A"), key, rotate)
    assert first["resp"].closed is True, "the refused response was left open"
