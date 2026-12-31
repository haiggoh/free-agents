#!/usr/bin/env python3
"""Task 2.1: the broker end to end — REAL LiteLLM in front of a fake paid and a fake free upstream.

Replays the sanitized U7 Desktop request shapes (tests/fixtures/desktop_shapes.json) and asserts, from
the upstreams' own request logs and the broker ledger, where each request actually went. No real key or
provider is touched: LA_API_KEYS_DIR points at an empty directory, the JoyIA helper is a stub.
"""

from __future__ import annotations

import json
import os
import shutil
import socket
import subprocess
import sys
import time
import urllib.error
import urllib.request
import uuid
from pathlib import Path

import pytest

def _route_name(alias: str) -> str:  # names come from the shipped function, never retyped
    import importlib.util as _u
    _s = _u.spec_from_file_location("_fa_broker_routes_t", Path(__file__).resolve().parent.parent / "bin" / "fa_broker_routes.py")
    _m = _u.module_from_spec(_s); __import__("sys").modules[_s.name] = _m; _s.loader.exec_module(_m)
    return _m.route_name(alias)

REPO = Path(__file__).resolve().parent.parent
FIX = REPO / "tests" / "fixtures"
LITELLM = shutil.which("litellm") or str(Path.home() / ".local/pipx/venvs/litellm/bin/litellm")
# load_sensitive: the repo gate (-m 'not load_sensitive') deselects litellm-spawning modules on a loaded
# box (tests/conftest.py); run this module explicitly before a ship: pytest -m load_sensitive tests/test_broker_e2e.py
STUB_JOYIA = "STUB-JOYIA-KEY"


def free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def wait_port(port: int, timeout: float = 20.0) -> None:
    end = time.time() + timeout
    while time.time() < end:
        with socket.socket() as s:
            if s.connect_ex(("127.0.0.1", port)) == 0:
                return
        time.sleep(0.1)
    raise AssertionError(f"port {port} never opened")


def rows(path: Path) -> list[dict]:
    return [json.loads(x) for x in path.read_text().splitlines()] if path.exists() else []


def _make_broker(tmp_path_factory, strict: bool):
    """Cleanup runs even when setup raises before `yield` (a slow box trips wait_ready): the three
    fakes and the detached broker otherwise outlive the run (2026-12-29 orphan sweep)."""
    fakes: list = []
    stops: list = []
    try:
        yield from _broker_setup(tmp_path_factory, strict, fakes, stops)
    finally:
        for stop in stops:
            stop()
        for p in fakes:
            p.kill()


def _broker_setup(tmp_path_factory, strict: bool, fakes: list, stops: list):
    tmp = tmp_path_factory.mktemp("e2e-strict" if strict else "e2e")
    planted = f"PLANTED-{uuid.uuid4()}"
    paid_port, free_p, flaky_p = free_port(), free_port(), free_port()
    logs = {"paid": tmp / "paid.jsonl", "free": tmp / "free.jsonl", "flaky": tmp / "flaky.jsonl"}
    (tmp / "paid.key").write_text(STUB_JOYIA + "\n")   # the gateway's CURRENT key: the helper prints it, the fake expects it
    (tmp / "refuse.keys").write_text("")                # credentials the fake gateway refuses with the 422 wall
    for kind, port in (("paid", paid_port), ("free", free_p), ("flaky", flaky_p)):
        env = dict(os.environ, FAKE_FORBID=planted, FAKE_EXPECT_KEY="")
        if kind == "paid":
            env.update(FAKE_EXPECT_KEY_FILE=str(tmp / "paid.key"), FAKE_REFUSE_KEYS_FILE=str(tmp / "refuse.keys"))
        argv = [sys.executable, str(FIX / "fake_anthropic_upstream.py"), str(port), str(logs[kind])]
        fakes.append(subprocess.Popen(argv + (["--status-on-validation", "429"] if kind == "flaky" else []), env=env))
        wait_port(port)
    helper = tmp / "helper.sh"
    helper.write_text(f"#!/usr/bin/env bash\ncat '{tmp / 'paid.key'}'\n")  # what `joyia-keyswitch-helper desktop` does
    # stub `joyia-keyswitch`: records every refusal it is handed and how often it ran; rc from ks.rc (default 0);
    # on rc 0 it does what the real one does — moves the helper's answer to the next key
    ks = tmp / "ks.sh"
    ks.write_text("#!/usr/bin/env bash\n"
                  f"cat >> '{tmp / 'ks.stdin'}'; echo >> '{tmp / 'ks.stdin'}'\n"
                  f"echo x >> '{tmp / 'ks.calls'}'\n"
                  f"rc=$(cat '{tmp / 'ks.rc'}' 2>/dev/null || echo 0)\n"
                  f"if [ \"$rc\" = 0 ] && [ -s '{tmp / 'paid.next'}' ]; then cp '{tmp / 'paid.next'}' '{tmp / 'paid.key'}'; fi\n"
                  "exit \"$rc\"\n")
    ks.chmod(0o755)
    hotswap = tmp / "hotswap.sh"
    hotswap.write_text("#!/usr/bin/env bash\ncase \"$1\" in\n"
                       f"  local/flaky) echo SUCCESS_PORT={flaky_p} ;;\n  *) echo SUCCESS_PORT={free_p} ;;\nesac\n"
                       "echo DISPATCH_MODEL=stub\n")
    for f in (helper, hotswap):
        f.chmod(0o755)
    default = json.loads((FIX / "default_entry.sample.json").read_text())
    default["inferenceGatewayBaseUrl"] = f"http://127.0.0.1:{paid_port}"
    (tmp / "default.json").write_text(json.dumps(default))
    (tmp / "catalog.json").write_text(json.dumps({"order": [
        {"id": "e2e-free", "kind": "local", "model": "local/e2e", "display": "E2E Free", "context_window": 3000},
        {"id": "e2e-flaky", "kind": "local", "model": "local/flaky", "display": "E2E Flaky", "context_window": 3000},
        {"id": "e2e-nowindow", "kind": "local", "model": "local/nowindow", "display": "E2E No Window"}]}))  # window unknown
    (tmp / "keys").mkdir()
    env = dict(os.environ, FA_BROKER_STATE_DIR=str(tmp / "state"), FA_BROKER_LITELLM_CMD=LITELLM,
               FA_BROKER_HOTSWAP=str(hotswap), FA_BROKER_HELPER=str(helper), LA_API_KEYS_DIR=str(tmp / "keys"),
               FA_BROKER_KEYSWITCH=str(ks), FA_BROKER_KEY_TTL_S="5",
               FA_BROKER_READY_S=os.environ.get("FA_E2E_READY_S", "150"),
               FA_BROKER_CATALOG=str(tmp / "catalog.json"), FA_BROKER_DEFAULT_ENTRY=str(tmp / "default.json"),
               CLAUDE_CONFIG_DIR=str(tmp / "claude-config"))
    (tmp / "claude-config").mkdir()
    (tmp / "claude-config" / "settings.json").write_text(json.dumps({"availableModels": ["sonnet"]}))
    cli = str(REPO / "bin" / "fa-broker")
    stops.append(lambda: subprocess.run([cli, "stop"], env=env, capture_output=True, text=True, timeout=60))
    def wait_ready(port: int) -> None:
        end = time.time() + float(os.environ.get("FA_E2E_READY_S", "150"))  # raise on a stalled box: importing the proxy took 87 s there
        while time.time() < end:
            try:
                urllib.request.urlopen(f"http://127.0.0.1:{port}/health/liveliness", timeout=2).read()
                return
            except (urllib.error.URLError, OSError):
                time.sleep(1)
        raise AssertionError("broker never became ready:\n" + (tmp / "state" / "litellm.log").read_text()[-3000:])

    def start_broker(d: dict | None = None) -> dict:
        start = subprocess.run([cli, "start", "--port", "0", *(["--strict-free"] if strict else [])],
                               env=env, capture_output=True, text=True, timeout=float(os.environ.get("FA_E2E_READY_S", "150")) + 90)
        assert start.returncode == 0, start.stderr
        state = json.loads((tmp / "state" / "state.json").read_text())
        d = d if d is not None else {}
        d.update(port=state["port"], key=Path(state["key_file"]).read_text().strip())
        wait_ready(state["port"])
        return d

    def restart(d: dict) -> None:  # a broker restart: new process, new key, EMPTY session bindings
        subprocess.run([cli, "stop"], env=env, capture_output=True, text=True, timeout=120)
        start_broker(d)

    broker_d = start_broker()
    broker_d.update(logs=logs, planted=planted, free_port=free_p, ledger=tmp / "state" / "ledger.jsonl",
                    free_name=_route_name("e2e-free"), flaky_name=_route_name("e2e-flaky"),
                    nowindow_name=_route_name("e2e-nowindow"), flaky_port=flaky_p, sent=[], tmp=tmp, ttl=5.0,
                    restart=lambda: restart(broker_d))
    yield broker_d


@pytest.fixture(scope="module")
def broker(tmp_path_factory):
    yield from _make_broker(tmp_path_factory, strict=False)


@pytest.fixture(scope="module")
def strict_broker(tmp_path_factory):
    yield from _make_broker(tmp_path_factory, strict=True)


@pytest.fixture(scope="module")
def restart_broker(tmp_path_factory):
    # its own broker: a restart must not disturb the shared one's counters and ledger
    yield from _make_broker(tmp_path_factory, strict=False)


def post(b: dict, shape: str, *, sid: str = "", extra_headers: dict | None = None, body_patch: dict | None = None):
    spec = json.loads((FIX / "desktop_shapes.json").read_text())[shape]
    sub = lambda s: s.replace("<FREE>", b["free_name"]).replace("<SID>", sid)  # noqa: E731
    body = json.loads(sub(json.dumps(spec["body"])))
    body.update(body_patch or {})
    headers = {k: sub(v) for k, v in spec["headers"].items()}
    headers.update({"content-type": "application/json", "anthropic-version": "2023-06-01",
                    "authorization": f"Bearer {b['key']}", **(extra_headers or {})})
    req = urllib.request.Request(f"http://127.0.0.1:{b['port']}{spec['path']}", json.dumps(body).encode(), headers)
    b["sent"].append(shape)
    try:
        with urllib.request.urlopen(req, timeout=60) as r:
            return r.status, r.read().decode()
    except urllib.error.HTTPError as e:
        return e.code, e.read().decode()


def counts(b: dict) -> tuple[int, int]:
    return len(rows(b["logs"]["free"])), len(rows(b["logs"]["paid"]))


# load_sensitive: spawns the real launcher/CLI in subprocesses; timing-bound under shared load
@pytest.mark.load_sensitive
def test_fake_upstream_flags_a_planted_value(tmp_path):
    # positive control: the "forbidden_seen" and "bookkeeping_seen" instruments must be able to fire at all,
    # and must stay quiet on a clean request (so a green result elsewhere means something)
    port, log = free_port(), tmp_path / "f.jsonl"
    p = subprocess.Popen([sys.executable, str(FIX / "fake_anthropic_upstream.py"), str(port), str(log)],
                         env=dict(os.environ, FAKE_FORBID="PLANTED-X"))
    try:
        wait_port(port)
        url = f"http://127.0.0.1:{port}/v1/messages"
        urllib.request.urlopen(urllib.request.Request(url, b"{}", {}), timeout=10).read()  # clean
        urllib.request.urlopen(urllib.request.Request(url, b"{}", {"x-leak": "PLANTED-X"}), timeout=10).read()
        urllib.request.urlopen(urllib.request.Request(url, b'{"metadata": {"fa_broker": {}}}', {}), timeout=10).read()
        clean, planted, bookkeeping = rows(log)
        assert (clean["forbidden_seen"], clean["bookkeeping_seen"]) == (False, False)
        assert planted["forbidden_seen"] is True and planted["bookkeeping_seen"] is False
        assert bookkeeping["bookkeeping_seen"] is True and bookkeeping["forbidden_seen"] is False
    finally:
        p.kill()


# load_sensitive: spawns the real launcher/CLI in subprocesses; timing-bound under shared load
@pytest.mark.load_sensitive
def test_validation_on_free_route_returns_json_with_usage(broker):
    before = counts(broker)
    status, text = post(broker, "validation")
    assert status == 200, text
    assert json.loads(text)["usage"]["input_tokens"] >= 1  # what Desktop's model switch reads
    assert counts(broker) == (before[0] + 1, before[1])  # served by the FREE upstream only


# load_sensitive: spawns the real launcher/CLI in subprocesses; timing-bound under shared load
@pytest.mark.load_sensitive
def test_validation_on_paid_route_goes_paid_with_helper_credential(broker):
    before = counts(broker)
    status, text = post(broker, "validation_paid")
    assert status == 200, text
    assert json.loads(text)["usage"]["input_tokens"] >= 1
    assert counts(broker) == (before[0], before[1] + 1)
    row = rows(broker["logs"]["paid"])[-1]
    assert row["auth_is_expected"] is True  # the helper-sourced JoyIA stub, not the broker key


# load_sensitive: spawns the real launcher/CLI in subprocesses; timing-bound under shared load
@pytest.mark.load_sensitive
def test_failing_free_upstream_on_validation_answers_fast_with_a_structured_error(broker):
    # Review Focus 2, the part testable offline: a free upstream answering 429 on Desktop's model-switch
    # validation must neither hang the request nor answer unparseable text. (How Desktop RENDERS that
    # error — vs "undefined.input_tokens" — is only observable live: Task 3.2.)
    started = time.time()
    status, text = post(broker, "validation", body_patch={"model": broker["flaky_name"]})
    assert time.time() - started < 30
    # LiteLLM answers an upstream 429 as an Anthropic-shaped 5xx api_error. What matters here: NOT a
    # 2xx (a success-shaped body without usage is exactly what shows "undefined.input_tokens")
    assert status >= 400, text
    err = json.loads(text)
    assert err.get("type") == "error" and err["error"]["message"], text
    assert "usage" not in err
    # the route is not poisoned: a normal (non-validation) request to it still succeeds
    assert post(broker, "stream_with_session", sid=str(uuid.uuid4()), body_patch={"model": broker["flaky_name"]})[0] == 200


# load_sensitive: spawns the real launcher/CLI in subprocesses; timing-bound under shared load
@pytest.mark.load_sensitive
def test_request_without_the_broker_credential_never_reaches_an_upstream(broker):
    # the credential check is LiteLLM's master_key layer (the hook cannot see the key); prove it holds
    before = counts(broker)
    for bad in ({"authorization": "Bearer wrong"}, {"authorization": ""}):
        spec = json.loads((FIX / "desktop_shapes.json").read_text())["validation_paid"]
        req = urllib.request.Request(f"http://127.0.0.1:{broker['port']}{spec['path']}", json.dumps(spec["body"]).encode(),
                                     {"content-type": "application/json", **bad})
        with pytest.raises(urllib.error.HTTPError) as err:
            urllib.request.urlopen(req, timeout=30)
        assert err.value.code in (401, 403)
    assert counts(broker) == before


# load_sensitive: spawns the real launcher/CLI in subprocesses; timing-bound under shared load
@pytest.mark.load_sensitive
def test_free_session_binds_and_its_paid_named_startup_goes_free(broker):
    sid = str(uuid.uuid4())
    assert post(broker, "stream_with_session", sid=sid)[0] == 200
    before = counts(broker)
    status, text = post(broker, "startup_default_model", sid=sid)  # max_tokens 128000, model claude-opus-5-5
    assert status == 200, text
    assert counts(broker) == (before[0] + 1, before[1])  # followed the binding to the FREE upstream


# load_sensitive: spawns the real launcher/CLI in subprocesses; timing-bound under shared load
@pytest.mark.load_sensitive
def test_unbound_default_name_goes_paid(broker):
    before = counts(broker)
    status, text = post(broker, "startup_default_model", sid=str(uuid.uuid4()))
    assert status == 200, text
    assert counts(broker) == (before[0], before[1] + 1)


# load_sensitive: spawns the real launcher/CLI in subprocesses; timing-bound under shared load
@pytest.mark.load_sensitive
def test_oversized_body_refused_with_exact_text_and_never_reaches_upstream(broker):
    sid, before = str(uuid.uuid4()), counts(broker)
    status, text = post(broker, "stream_with_session", sid=sid,
                        body_patch={"messages": [{"role": "user", "content": "x" * 20000}]})
    assert status == 400
    assert f"does not fit {broker['free_name']} (" in text and "> 3000 tokens)" in text
    assert f"continue with: fa-takeover capture {sid}" in text
    assert counts(broker) == before


# load_sensitive: spawns the real launcher/CLI in subprocesses; timing-bound under shared load
@pytest.mark.load_sensitive
def test_count_tokens_on_free_route_is_answered_locally(broker):
    before = counts(broker)
    status, text = post(broker, "count_tokens", sid=str(uuid.uuid4()))
    assert status == 200, text
    assert json.loads(text)["input_tokens"] >= 1
    assert counts(broker) == before  # no upstream was touched


# load_sensitive: spawns the real launcher/CLI in subprocesses; timing-bound under shared load
@pytest.mark.load_sensitive
def test_planted_client_key_never_reaches_any_upstream(broker):
    # free upstreams receive NOTHING client-supplied; the paid upstream receives Default's wire (below) but
    # never a credential-bearing header — so the paid request plants the value only in credential-shaped headers
    free_planted = {"x-api-key": broker["planted"], "x-extra": broker["planted"]}
    paid_planted = {"x-api-key": broker["planted"], "cookie": f"s={broker['planted']}", "proxy-authorization": broker["planted"]}
    assert post(broker, "stream_with_session", sid=str(uuid.uuid4()), extra_headers=free_planted)[0] == 200
    assert post(broker, "validation_paid", extra_headers=paid_planted)[0] == 200
    seen = rows(broker["logs"]["free"]) + rows(broker["logs"]["paid"])
    assert seen and not any(r["forbidden_seen"] for r in seen)


# load_sensitive: spawns the real launcher/CLI in subprocesses; timing-bound under shared load
@pytest.mark.load_sensitive
def test_strict_free_title_request_goes_to_the_free_aux_route_never_paid(strict_broker):
    # Review Focus 1 end to end: a session-less title request (no tools, 2248 tokens) naming a PAID
    # model, while strict-free is on, must be served by a free route and never reach JoyIA
    free_before, _ = counts(strict_broker)
    status, text = post(strict_broker, "title_default_model")
    assert status == 200, text
    assert counts(strict_broker)[0] == free_before + 1  # served by the free upstream
    assert rows(strict_broker["logs"]["paid"]) == []  # and the paid upstream saw nothing at all


# load_sensitive: spawns the real launcher/CLI in subprocesses; timing-bound under shared load
@pytest.mark.load_sensitive
def test_strict_free_refuses_an_unbound_paid_session_and_sends_nothing_paid(strict_broker):
    status, text = post(strict_broker, "startup_default_model", sid=str(uuid.uuid4()))
    assert status == 403, text
    assert rows(strict_broker["logs"]["paid"]) == []
    assert [r["status"] for r in rows(strict_broker["ledger"])][-1] == 403  # the refusal is ledgered


def new_rows(b: dict, before: int, n: int, timeout: float = 20.0) -> list[dict]:
    """Ledger rows after index `before`, waiting for `n` of them (a row may land just after the response)."""
    end = time.time() + timeout
    while time.time() < end:
        got = rows(b["ledger"])
        if len(got) >= before + n:
            break
        time.sleep(0.2)
    return rows(b["ledger"])[before:]


def settled_len(b: dict, quiet: float = 1.5, timeout: float = 20.0) -> int:
    """Ledger length once nothing has been appended for `quiet` seconds. LiteLLM's success callback writes a free
    request's row AFTER the response, so a test that takes its `before` mark right after another test's request
    would otherwise count that test's late row as its own (seen under xdist on a busy box)."""
    last, since, end = len(rows(b["ledger"])), time.time(), time.time() + timeout
    while time.time() < end:
        time.sleep(0.25)
        now = len(rows(b["ledger"]))
        if now != last:
            last, since = now, time.time()
        elif time.time() - since >= quiet:
            break
    return last


# load_sensitive: spawns the real launcher/CLI in subprocesses; timing-bound under shared load
@pytest.mark.load_sensitive
def test_ledger_has_exactly_one_row_per_request_with_the_right_served_by(broker):
    # self-contained (a delta of this test's own requests), so it passes alone and in any order
    before = settled_len(broker)
    big = {"messages": [{"role": "user", "content": "x" * 20000}]}
    assert post(broker, "validation")[0] == 200  # free
    assert post(broker, "validation_paid")[0] == 200  # paid
    assert post(broker, "stream_with_session", sid=str(uuid.uuid4()), body_patch=big)[0] == 400  # refused by admission
    got = new_rows(broker, before, 3)
    assert [r["kind"] for r in got] == ["free", "paid", "free"]
    assert got[0]["served_by"] == f"http://127.0.0.1:{broker['free_port']}"
    assert got[2]["served_by"] == "" and got[2]["status"] == 400
    # M-B finding 3: a forwarded row records the OUTCOME — the upstream's real status and usage (the fake
    # answers input_tokens 10 / output_tokens 1) — not "admitted" with no tokens
    for forwarded in got[:2]:
        assert forwarded["status"] == 200 and (forwarded["in_tokens"], forwarded["out_tokens"]) == (10, 1)
    # 0.90.0: + "retry" (the paid lane's rotate-and-retry outcome; null for every other row)
    assert all(set(r) == {"ts", "session_id", "model", "route", "kind", "served_by", "in_tokens", "out_tokens", "status", "retry"}
               for r in got)
    assert got[1]["retry"] == "none" and got[0]["retry"] is None


# load_sensitive: spawns the real launcher/CLI in subprocesses; timing-bound under shared load
@pytest.mark.load_sensitive
def test_no_broker_bookkeeping_reaches_any_upstream(broker):
    # the ledger stash rides inside the request to LiteLLM's callbacks; it must never be forwarded to a provider
    assert post(broker, "stream_with_session", sid=str(uuid.uuid4()))[0] == 200
    assert post(broker, "validation_paid")[0] == 200
    seen = rows(broker["logs"]["free"]) + rows(broker["logs"]["paid"])
    assert seen and not any(r["bookkeeping_seen"] for r in seen)


# load_sensitive: spawns the real launcher/CLI in subprocesses; timing-bound under shared load
@pytest.mark.load_sensitive
def test_a_failing_upstream_is_ledgered_with_its_real_status(broker):
    # the row used to be written before the upstream answered, so a 429/5xx was recorded as status 200
    before = len(rows(broker["ledger"]))
    status, _ = post(broker, "validation", body_patch={"model": broker["flaky_name"]})
    assert status >= 400
    got = new_rows(broker, before, 1)
    assert len(got) == 1, got
    assert got[0]["status"] == status and got[0]["served_by"] == f"http://127.0.0.1:{broker['flaky_port']}"
    assert got[0]["in_tokens"] is None  # no usage came back


# load_sensitive: spawns the real launcher/CLI in subprocesses; timing-bound under shared load
@pytest.mark.load_sensitive
def test_a_streamed_request_is_ledgered_once_with_usage(broker):
    before = len(rows(broker["ledger"]))
    assert post(broker, "stream_with_session", sid=str(uuid.uuid4()))[0] == 200
    got = new_rows(broker, before, 1)
    assert len(got) == 1 and got[0]["status"] == 200, got
    assert isinstance(got[0]["in_tokens"], int) and isinstance(got[0]["out_tokens"], int), got


# load_sensitive: spawns the real launcher/CLI in subprocesses; timing-bound under shared load
@pytest.mark.load_sensitive
def test_free_route_with_an_unknown_window_fails_closed(broker):
    # Review Focus 5 end to end: a free route whose catalog window is unknown refuses instead of admitting everything
    free_before = len(rows(broker["logs"]["free"]))
    status, text = post(broker, "validation", body_patch={"model": broker["nowindow_name"]})
    assert status == 400 and "no known context window" in text, text
    assert len(rows(broker["logs"]["free"])) == free_before


# load_sensitive: spawns the real launcher/CLI in subprocesses; timing-bound under shared load
@pytest.mark.load_sensitive
def test_two_interleaved_sessions_keep_their_own_routes(broker):
    # Review Focus 3: A is bound to the free route, B to the flaky one; their paid-named requests must not swap
    a, b = str(uuid.uuid4()), str(uuid.uuid4())
    assert post(broker, "stream_with_session", sid=a)[0] == 200
    assert post(broker, "stream_with_session", sid=b, body_patch={"model": broker["flaky_name"]})[0] == 200
    for _ in range(2):
        f0, k0 = len(rows(broker["logs"]["free"])), len(rows(broker["logs"]["flaky"]))
        assert post(broker, "startup_default_model", sid=a)[0] == 200
        assert (len(rows(broker["logs"]["free"])), len(rows(broker["logs"]["flaky"]))) == (f0 + 1, k0)
        assert post(broker, "startup_default_model", sid=b)[0] == 200
        assert (len(rows(broker["logs"]["free"])), len(rows(broker["logs"]["flaky"]))) == (f0 + 1, k0 + 1)


# load_sensitive: spawns the real launcher/CLI in subprocesses; timing-bound under shared load
@pytest.mark.load_sensitive
def test_broker_restart_rebinds_from_the_free_model_name(restart_broker):
    # Review Focus 4: after a restart the bindings are gone; a FREE model name must re-bind the session
    b, sid = restart_broker, str(uuid.uuid4())
    assert post(b, "stream_with_session", sid=sid)[0] == 200
    b["restart"]()
    paid0 = len(rows(b["logs"]["paid"]))
    # a paid name alone cannot know the session was free once the process is new (a documented limit)
    assert post(b, "startup_default_model", sid=sid)[0] == 200
    assert len(rows(b["logs"]["paid"])) == paid0 + 1
    assert post(b, "stream_with_session", sid=sid)[0] == 200  # the free name re-binds ...
    free0 = len(rows(b["logs"]["free"]))
    assert post(b, "startup_default_model", sid=sid)[0] == 200  # ... so the paid-named request is bound again
    assert len(rows(b["logs"]["free"])) == free0 + 1 and len(rows(b["logs"]["paid"])) == paid0 + 1


# load_sensitive: spawns the real launcher/CLI in subprocesses; timing-bound under shared load
@pytest.mark.load_sensitive
def test_cross_origin_and_foreign_host_requests_are_refused_before_any_upstream(broker):
    before = counts(broker)
    assert post(broker, "validation_paid", extra_headers={"Origin": "http://evil.example"})[0] == 403
    assert post(broker, "validation_paid", extra_headers={"Host": "evil.example"})[0] == 421
    assert counts(broker) == before


# ---- the PAID LANE end to end (plan 2026-12-19, Increment C: C2 wire, C3 per-request key = D8, C4 rotate-and-retry) ----

import hashlib  # noqa: E402
from concurrent.futures import ThreadPoolExecutor  # noqa: E402


def _h12(value: str) -> str:
    return hashlib.sha256(value.encode()).hexdigest()[:12]


def _paid_state(b, *, key=None, refuse=None, nxt=None, rc=None):
    """Drive the stubs through files they re-read per request. Changing `key` waits out the broker's key cache."""
    t = b["tmp"]
    if refuse is not None:
        (t / "refuse.keys").write_text("".join(f"{k}\n" for k in refuse))
    if nxt is not None:
        (t / "paid.next").write_text(f"{nxt}\n" if nxt else "")
    if rc is not None:
        (t / "ks.rc").write_text(str(rc))
    if key is not None:
        (t / "paid.key").write_text(key + "\n")
        time.sleep(b["ttl"] + 0.8)  # the 5 s key cache must expire (a keyswitch flip reaches running sessions within the TTL)


def _ks_calls(b) -> int:
    p = b["tmp"] / "ks.calls"
    return len(p.read_text().splitlines()) if p.exists() else 0


def _paid_new(b, before: int) -> list[dict]:
    return rows(b["logs"]["paid"])[before:]


# load_sensitive: spawns the real launcher/CLI in subprocesses; timing-bound under shared load
@pytest.mark.load_sensitive
def test_paid_request_carries_defaults_wire_with_the_current_key(broker):
    _paid_state(broker, key="KEY-W1", refuse=[], nxt="", rc=0)
    before, sid = len(rows(broker["logs"]["paid"])), str(uuid.uuid4())
    status, text = post(broker, "validation_paid", sid=sid,
                        extra_headers={"anthropic-beta": "b-1,b-2", "x-app": "cli", "x-claude-code-session-id": sid})
    assert status == 200, text
    (row,) = _paid_new(broker, before)
    assert row["beta"] == "b-1,b-2", "anthropic-beta must reach JoyIA unchanged"
    assert row["session_id"] == sid, "x-claude-code-session-id must reach JoyIA (LiteLLM dropped it)"
    assert "x-app" in row["header_names"]
    assert row["cred_hash"] == _h12("KEY-W1") and row["auth_is_expected"] is True


# load_sensitive: spawns the real launcher/CLI in subprocesses; timing-bound under shared load
@pytest.mark.load_sensitive
def test_a_rotated_joyia_key_reaches_the_paid_upstream_without_a_restart(broker):
    """D8: the broker read the JoyIA key ONCE at start, so after the first keyswitch flip every paid request used a dead key."""
    _paid_state(broker, key="KEY-W2")
    before = len(rows(broker["logs"]["paid"]))
    assert post(broker, "validation_paid")[0] == 200
    (row,) = _paid_new(broker, before)
    assert row["cred_hash"] == _h12("KEY-W2") and row["auth_is_expected"] is True


# load_sensitive: spawns the real launcher/CLI in subprocesses; timing-bound under shared load
@pytest.mark.load_sensitive
def test_the_paid_upstream_gets_exactly_one_credential_and_never_the_clients(broker):
    _paid_state(broker, key="KEY-W3", refuse=[], nxt="", rc=0)
    before = len(rows(broker["logs"]["paid"]))
    planted = {"x-api-key": broker["planted"], "cookie": f"s={broker['planted']}", "proxy-authorization": broker["planted"]}
    assert post(broker, "validation_paid", extra_headers=planted)[0] == 200
    (row,) = _paid_new(broker, before)
    assert row["forbidden_seen"] is False
    assert row["cred_hash"] == _h12("KEY-W3")
    assert "cookie" not in row["header_names"] and "proxy-authorization" not in row["header_names"]


# load_sensitive: spawns the real launcher/CLI in subprocesses; timing-bound under shared load
@pytest.mark.load_sensitive
def test_a_budget_refusal_is_rotated_and_retried_once_and_the_client_never_sees_it(broker):
    _paid_state(broker, key="KEY-R1", refuse=["KEY-R1"], nxt="KEY-R2", rc=0)
    calls, led, p0 = _ks_calls(broker), len(rows(broker["ledger"])), len(rows(broker["logs"]["paid"]))
    status, text = post(broker, "validation_paid")
    assert status == 200, text  # the wall was absorbed
    new = _paid_new(broker, p0)
    assert [r["refused"] for r in new] == [True, False], new
    assert new[1]["cred_hash"] == _h12("KEY-R2"), "the retry must go out on the NEW key"
    assert _ks_calls(broker) == calls + 1
    assert "Budget has been exceeded" in (broker["tmp"] / "ks.stdin").read_text()
    last = rows(broker["ledger"])[led:]
    assert last and last[-1]["retry"] == "rotated" and last[-1]["status"] == 200 and last[-1]["kind"] == "paid"


# load_sensitive: spawns the real launcher/CLI in subprocesses; timing-bound under shared load
@pytest.mark.load_sensitive
def test_two_concurrent_refusals_rotate_once(broker):
    """Review Focus 3, end to end: through one broker, concurrent walls must not both swap."""
    _paid_state(broker, key="KEY-R2", refuse=["KEY-R2"], nxt="KEY-R3", rc=0)
    calls, led = _ks_calls(broker), len(rows(broker["ledger"]))
    with ThreadPoolExecutor(2) as ex:
        results = list(ex.map(lambda _: post(broker, "validation_paid")[0], range(2)))
    assert results == [200, 200]
    assert _ks_calls(broker) == calls + 1, "one rotation for two refusals"
    retries = sorted(r["retry"] for r in rows(broker["ledger"])[led:] if r["kind"] == "paid")
    assert retries == ["already-rotated", "rotated"], retries


# load_sensitive: spawns the real launcher/CLI in subprocesses; timing-bound under shared load
@pytest.mark.load_sensitive
def test_when_keyswitch_cannot_rotate_the_client_gets_the_original_422(broker):
    """Review Focus 4: exit 4 (no key qualifies) must surface the ORIGINAL refusal so StopFailure -> takeover still runs."""
    _paid_state(broker, key="KEY-R3", refuse=["KEY-R3"], nxt="KEY-R4", rc=4)
    calls, led, p0 = _ks_calls(broker), len(rows(broker["ledger"])), len(rows(broker["logs"]["paid"]))
    status, text = post(broker, "validation_paid")
    assert status == 422 and "Budget has been exceeded" in text
    assert len(_paid_new(broker, p0)) == 1, "no retry when nothing rotated"
    assert _ks_calls(broker) == calls + 1
    assert rows(broker["ledger"])[led:][-1]["retry"] == "gave-up:4"
    _paid_state(broker, refuse=[], nxt="", rc=0)


# load_sensitive: spawns the real launcher/CLI in subprocesses; timing-bound under shared load
@pytest.mark.load_sensitive
def test_paid_count_tokens_goes_to_joyia_and_degrades_to_a_local_estimate_instead_of_failing(broker):
    _paid_state(broker, key="KEY-C1", refuse=[], nxt="", rc=0)
    p0 = len(rows(broker["logs"]["paid"]))
    status, text = post(broker, "count_tokens", body_patch={"model": "claude-sonnet"})
    assert status == 200, text
    assert "count_tokens" in _paid_new(broker, p0)[-1]["path"], "a paid count must reach the paid gateway"
    assert json.loads(text)["input_tokens"] == 10  # the fake gateway's own answer
    _paid_state(broker, refuse=["KEY-C1"], nxt="", rc=4)  # the gateway now refuses (and nothing can rotate)
    led = len(rows(broker["ledger"]))
    status, text = post(broker, "count_tokens", body_patch={"model": "claude-sonnet"})
    assert status == 200 and json.loads(text)["input_tokens"] >= 1
    last = rows(broker["ledger"])[led:][-1]
    assert last["kind"] == "paid" and last["served_by"] == "local-estimate"
    _paid_state(broker, refuse=[], rc=0)


def test_broker_start_adds_its_free_routes_to_desktops_allow_list(broker):
    """User 2026-12-29: the free rows were greyed out by availableModels. The real `fa-broker start`
    must add the routes it serves and keep the user's own entries."""
    allowed = json.loads((broker["tmp"] / "claude-config" / "settings.json").read_text())["availableModels"]
    assert allowed[0] == "sonnet", allowed
    assert broker["free_name"] in allowed and broker["flaky_name"] in allowed, allowed
