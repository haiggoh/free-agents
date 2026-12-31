#!/usr/bin/env python3
"""S1 (Q4 option 3) wiring: `fa-broker start/run/stop` run the stdlib PAID front on the broker port and LiteLLM
on an internal loopback port. The front is the process `run` keeps alive (respawned in place, LiteLLM kept);
a LiteLLM outage degrades free routes only."""

from __future__ import annotations

import json
import os
import signal
import subprocess
import sys
import time
import urllib.error
import urllib.request
import uuid
from pathlib import Path

from tests.test_fa_broker_agent import alive, broker_pid, run_err, spawn_run
from tests.test_broker_e2e import FIX, _route_name, free_port, rows, wait_port
from tests.test_fa_broker_cli import REPO, base_env, proxy_stub, run_cli, stub


def _ok(args: list, env: dict) -> None:
    """Assert a CLI call succeeded WITHOUT putting `env` into the assertion: pytest would print it, and it holds keys."""
    r = run_cli(args, env)
    assert r.returncode == 0, f"fa-broker {' '.join(args)} exited {r.returncode}: {r.stderr[-500:]}"


def _state(tmp: Path) -> dict:
    return json.loads((tmp / "state" / "state.json").read_text())


def _healthy(port: int) -> bool:
    try:
        with urllib.request.urlopen(f"http://127.0.0.1:{port}/health/liveliness", timeout=2) as r:
            return r.status == 200
    except OSError:
        return False


def _wait(pred, seconds: float) -> bool:
    deadline = time.time() + seconds
    while time.time() < deadline:
        if pred():
            return True
        time.sleep(0.1)
    return False


def test_start_runs_the_front_on_the_broker_port_and_litellm_on_an_internal_port(tmp_path):
    env = base_env(tmp_path)
    _ok(["start", "--port", "0"], env)
    try:
        st = _state(tmp_path)
        lit = st["litellm"]
        assert lit["pid"] != st["pid"] and lit["port"] != st["port"]
        assert not (4141 <= lit["port"] <= 4190)
        runtime = json.loads((tmp_path / "state" / "runtime.json").read_text())
        assert runtime["internal_port"] == lit["port"]
        assert alive(st["pid"]) and alive(lit["pid"])
        assert _healthy(st["port"]), "the front does not answer on the broker port"
    finally:
        _ok(["stop"], env)
    assert not alive(st["pid"]) and not alive(lit["pid"]), "stop must take BOTH processes down"
    assert not (tmp_path / "state" / "state.json").exists()


def test_run_respawns_a_killed_front_within_30_s_and_keeps_litellm(tmp_path):
    # Two-sided margin: `run` polls every 0.5 s and a respawn takes ~1-2 s idle; a front that is never respawned
    # still fails at 30 s. A 10 s bound failed under the parallel gate's load (0.105.56 ship attempt 3).
    env = base_env(tmp_path)
    sup = spawn_run(env, tmp_path)
    try:
        old = broker_pid(tmp_path)
        st = _state(tmp_path)
        lit_pid, port = st["litellm"]["pid"], st["port"]
        os.kill(old, signal.SIGKILL)
        assert _wait(lambda: _state(tmp_path)["pid"] != old and _healthy(port), 30), run_err(tmp_path)
        assert _state(tmp_path)["litellm"]["pid"] == lit_pid, "a front crash must not restart LiteLLM"
        assert sup.poll() is None, "run exited instead of respawning the front"
        new = _state(tmp_path)["pid"]
        _ok(["stop"], env)
        assert sup.wait(timeout=15) == 0
        assert not alive(new) and not alive(lit_pid)
        assert not _healthy(port), "a front came back after an intentional stop"
    finally:
        if sup.poll() is None:
            sup.kill()
        run_cli(["stop"], env)


def test_start_after_a_front_crash_reuses_the_live_litellm(tmp_path):
    env = base_env(tmp_path)
    _ok(["start", "--port", "0"], env)
    try:
        st = _state(tmp_path)
        os.kill(st["pid"], signal.SIGKILL)
        assert _wait(lambda: not alive(st["pid"]), 5)
        _ok(["start", "--port", "0"], env)
        st2 = _state(tmp_path)
        assert st2["litellm"]["pid"] == st["litellm"]["pid"], "start orphaned or restarted the live LiteLLM"
        assert st2["port"] == st["port"], "the respawned front must keep the broker port (Desktop's entry points at it)"
        assert _healthy(st2["port"])
    finally:
        run_cli(["stop"], env)


def test_the_front_keeps_answering_when_litellm_dies(tmp_path):
    env = base_env(tmp_path)
    _ok(["start", "--port", "0"], env)
    try:
        st = _state(tmp_path)
        os.kill(st["litellm"]["pid"], signal.SIGKILL)
        assert _wait(lambda: not alive(st["litellm"]["pid"]), 5)
        assert alive(st["pid"]) and _healthy(st["port"]), "a LiteLLM crash took the paid front down"
        out = run_cli(["status"], env).stdout
        assert json.loads(out.splitlines()[0])["free"] == "down", out
    finally:
        _ok(["stop"], env)


def _free_post(port: int, broker_key: str, model: str, timeout: float = 60):
    """POST a free-route message through the front; returns (status, body, elapsed_s)."""
    headers = {"content-type": "application/json", "anthropic-version": "2023-06-01",
               "authorization": f"Bearer {broker_key}"}
    body = {"model": model, "max_tokens": 8, "messages": [{"role": "user", "content": "hi"}]}
    req = urllib.request.Request(f"http://127.0.0.1:{port}/v1/messages", json.dumps(body).encode(), headers)
    t0 = time.time()
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            return r.status, r.read().decode(), round(time.time() - t0, 1)
    except urllib.error.HTTPError as exc:
        return exc.code, exc.read().decode(), round(time.time() - t0, 1)


def test_free_post_survives_a_slow_litellm_under_the_default_bound(tmp_path):
    """Measured live 2026-12-27: a saturated NVIDIA lane answers through LiteLLM after ~90-150 s
    (ledger 200s long after the front's old 8 s bound had already 503'd). The default bound must
    outwait a slow-but-working upstream, so the client gets the answer instead of a refusal."""
    env = base_env(tmp_path)
    env["FA_BROKER_LITELLM_CMD"] = str(proxy_stub(tmp_path, "slow-post"))
    _ok(["start", "--port", "0"], env)
    try:
        st = _state(tmp_path)
        key = Path(st["key_file"]).read_text().strip()
        status, text, secs = _free_post(st["port"], key, _route_name("GLM 5.3 Flash"))
        assert status == 200, text[:300]
        assert secs >= 10, secs  # the 10 s stub answer really flowed through the front
    finally:
        _ok(["stop"], env)


def test_free_post_with_a_short_env_bound_says_saturated_not_down(tmp_path):
    """The 503 must not claim LiteLLM 'is not running' when it merely outlasted the bound:
    live diagnosis 2026-12-27 chased that wrong message while LiteLLM was healthy (4 ms health)
    and the NVIDIA upstream was the slow part. FA_BROKER_LITELLM_TIMEOUT_S is an explicit
    override and must reach the bound."""
    env = base_env(tmp_path)
    env["FA_BROKER_LITELLM_CMD"] = str(proxy_stub(tmp_path, "slow-post"))
    env["FA_BROKER_LITELLM_TIMEOUT_S"] = "0.3"
    _ok(["start", "--port", "0"], env)
    try:
        st = _state(tmp_path)
        key = Path(st["key_file"]).read_text().strip()
        status, text, secs = _free_post(st["port"], key, _route_name("GLM 5.3 Flash"), timeout=30)
        assert status == 503, text[:300]
        assert "did not answer within" in text and "0.3" in text, text[:300]
        assert "is not running" not in text, text[:300]
        assert secs < 5, secs  # the override bounded the wait; the 10 s stub answer would take longer
    finally:
        _ok(["stop"], env)


def test_free_post_when_litellm_is_dead_still_says_not_running(tmp_path):
    """Regression pin for the kept branch: a genuinely down LiteLLM (connection refused) keeps
    the honest 'not running' message and never claims saturation."""
    env = base_env(tmp_path)
    _ok(["start", "--port", "0"], env)
    try:
        st = _state(tmp_path)
        os.kill(st["litellm"]["pid"], signal.SIGKILL)
        assert _wait(lambda: not alive(st["litellm"]["pid"]), 5)
        key = Path(st["key_file"]).read_text().strip()
        status, text, _ = _free_post(st["port"], key, _route_name("GLM 5.3 Flash"), timeout=30)
        assert status == 503, text[:300]
        assert "is not running" in text, text[:300]
        assert "did not answer within" not in text, text[:300]
    finally:
        _ok(["stop"], env)


def test_run_exits_1_when_the_front_cannot_come_back_so_launchd_restarts_it(tmp_path):
    env = base_env(tmp_path)
    sup = spawn_run(env, tmp_path)
    try:
        old = broker_pid(tmp_path)
        lit_pid = _state(tmp_path)["litellm"]["pid"]
        (tmp_path / "state" / "runtime.json").unlink()  # a front cannot boot without it: the respawn must fail
        os.kill(old, signal.SIGKILL)
        assert sup.wait(timeout=30) == 1
        # broker_pid() returns once start wrote state.json, which can be BEFORE run's own liveness check: under
        # load the kill lands in that window and run reports the startup failure instead (also exit 1, so launchd
        # restarts it either way). Seen in the 12-27 full gate; passes alone and in parallel file runs.
        err = run_err(tmp_path)
        assert "front-died" in err or "the broker it just started is not alive" in err, err
        if alive(lit_pid):
            os.kill(lit_pid, signal.SIGKILL)
    finally:
        if sup.poll() is None:
            sup.kill()
        run_cli(["stop"], env)


def _paid_post(port: int, broker_key: str):
    spec = json.loads((FIX / "desktop_shapes.json").read_text())["validation_paid"]
    headers = {**spec["headers"], "content-type": "application/json", "anthropic-version": "2023-06-01",
               "authorization": f"Bearer {broker_key}"}
    req = urllib.request.Request(f"http://127.0.0.1:{port}{spec['path']}", json.dumps(spec["body"]).encode(), headers)
    try:
        with urllib.request.urlopen(req, timeout=30) as r:
            return r.status, r.read().decode()
    except urllib.error.HTTPError as exc:
        return exc.code, exc.read().decode()


def test_without_keyswitch_the_broker_uses_the_default_entrys_own_helper_and_serves_paid(tmp_path):
    """S1 (user 12-24: identical without the private key-rotation helper): no FA_BROKER_HELPER, no keyswitch(-helper)
    on PATH or in ~/.local/bin. The broker takes the credential helper Desktop's own Default entry names (with its
    args), serves paid traffic with that key, and hands a budget refusal back unchanged (nothing to rotate with)."""
    gw_port, key = free_port(), f"ENTRY-KEY-{uuid.uuid4().hex[:8]}"
    (tmp_path / "gw.key").write_text(key + "\n")
    (tmp_path / "gw.refuse").write_text("")
    gw = subprocess.Popen([sys.executable, str(FIX / "fake_anthropic_upstream.py"), str(gw_port), str(tmp_path / "gw.jsonl")],
                          env=dict(os.environ, FAKE_FORBID=f"PLANTED-{uuid.uuid4()}", FAKE_EXPECT_KEY="",
                                   FAKE_EXPECT_KEY_FILE=str(tmp_path / "gw.key"), FAKE_REFUSE_KEYS_FILE=str(tmp_path / "gw.refuse")))
    env = base_env(tmp_path)
    try:
        wait_port(gw_port)
        helper = stub(tmp_path, "entry-helper.sh", f'echo "$@" > "{tmp_path}/entry-helper.argv"\ncat "{tmp_path}/gw.key"\n')
        entry = json.loads((REPO / "tests" / "fixtures" / "default_entry.sample.json").read_text())
        entry.update(inferenceCredentialHelper=str(helper), inferenceCredentialHelperArgs=["--from-entry"],
                     inferenceGatewayBaseUrl=f"http://127.0.0.1:{gw_port}")
        (tmp_path / "default.json").write_text(json.dumps(entry))
        env.pop("FA_BROKER_HELPER")
        env.pop("FA_BROKER_KEYSWITCH", None)
        (tmp_path / "home").mkdir()
        env.update(HOME=str(tmp_path / "home"), PATH=f"{os.path.dirname(sys.executable)}:/usr/bin:/bin",
                   FA_BROKER_DEFAULT_ENTRY=str(tmp_path / "default.json"))
        _ok(["start", "--port", "0"], env)
        runtime = json.loads((tmp_path / "state" / "runtime.json").read_text())
        assert runtime["helper"] == [str(helper), "--from-entry"]
        assert runtime["helper_source"] == "default-entry"
        assert runtime["keyswitch_bin"] is None
        st = _state(tmp_path)
        broker_key = Path(st["key_file"]).read_text().strip()
        status, text = _paid_post(st["port"], broker_key)
        assert status == 200, text[:300]
        assert rows(tmp_path / "gw.jsonl")[-1]["auth_is_expected"] is True, "the paid request did not carry the entry helper's key"
        (tmp_path / "gw.refuse").write_text(key + "\n")  # the key hits its cap: no rotator, so the client sees the refusal
        status, text = _paid_post(st["port"], broker_key)
        assert status == 422 and "Budget has been exceeded" in text, text[:300]
        paid = [r for r in rows(tmp_path / "state" / "ledger.jsonl") if r.get("kind") == "paid"]
        assert paid[-1]["retry"] == "gave-up:no-rotator", paid[-1]
    finally:
        run_cli(["stop"], env)
        gw.kill()


def _fa_broker():
    import importlib.util
    spec = importlib.util.spec_from_file_location("fa_broker_s1", REPO / "bin" / "fa_broker.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def test_helper_precedence_explicit_then_rotation_helper_then_the_default_entry(tmp_path, monkeypatch):
    fb = _fa_broker()
    entry = {"inferenceCredentialHelper": "/x/entry-helper", "inferenceCredentialHelperArgs": ["a"]}
    bindir = tmp_path / "bin"
    bindir.mkdir()
    monkeypatch.delenv("FA_BROKER_HELPER", raising=False)
    monkeypatch.setenv("PATH", f"{bindir}:/usr/bin:/bin")
    assert fb._paid_helper(entry) == (["/x/entry-helper", "a"], "default-entry")
    stub(bindir, "joyia-keyswitch-helper", "echo K\n")
    assert fb._paid_helper(entry) == (["joyia-keyswitch-helper", "desktop"], "key-rotation-helper")
    monkeypatch.setenv("FA_BROKER_HELPER", "/x/explicit")
    assert fb._paid_helper(entry) == (["/x/explicit", "desktop"], "FA_BROKER_HELPER")


def test_no_helper_source_at_all_aborts_naming_all_three(tmp_path, monkeypatch):
    fb = _fa_broker()
    monkeypatch.delenv("FA_BROKER_HELPER", raising=False)
    monkeypatch.setenv("PATH", "/usr/bin:/bin")
    for entry in ({}, {"inferenceCredentialHelper": ""}, {"inferenceCredentialHelper": "/h", "inferenceCredentialHelperArgs": [1]}):
        try:
            fb._paid_helper(entry)
        except fb.ConfigError as exc:
            msg = str(exc)
        else:
            raise AssertionError(f"no abort for {entry}")
        assert "FA_BROKER_HELPER" in msg and "key-rotation helper" in msg and "inferenceCredentialHelper" in msg


def test_the_paid_front_answers_while_litellm_is_still_booting(tmp_path):
    """A full start (e.g. launchd restarting a killed `run`, whose process group took the front along) must not keep
    paid traffic down for LiteLLM's whole boot: the front comes up first."""
    from tests.test_fa_broker_cli import BROKER, proxy_stub
    env = base_env(tmp_path)
    env["FA_BROKER_LITELLM_CMD"] = str(proxy_stub(tmp_path, "slow-ready"))  # serves only after 6 s
    start = subprocess.Popen([str(BROKER), "start", "--port", "0"], env=env, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    try:
        def front_up_before_start_returns():
            try:
                rec = _state(tmp_path)
            except (OSError, ValueError):
                return False
            return start.poll() is None and rec["pid"] != rec["litellm"]["pid"] and _healthy(rec["port"])
        assert _wait(front_up_before_start_returns, 5), "paid waited for LiteLLM's boot"
        assert start.wait(timeout=30) == 0
    finally:
        if start.poll() is None:
            start.kill()
        run_cli(["stop"], env)


def test_a_litellm_that_never_gets_ready_fails_start_and_takes_the_front_along(tmp_path):
    from tests.test_fa_broker_cli import proxy_stub
    env = base_env(tmp_path)
    env.update(FA_BROKER_LITELLM_CMD=str(proxy_stub(tmp_path, "hangs")), FA_BROKER_READY_S="3")
    seen = {}
    def remember():
        try:
            rec = _state(tmp_path)
            if rec["pid"] != rec["litellm"]["pid"]:
                seen.update(rec)
        except (OSError, ValueError, KeyError):
            pass
        return False
    import threading
    stop_watch = threading.Event()
    w = threading.Thread(target=lambda: [remember() or time.sleep(0.05) for _ in iter(lambda: stop_watch.is_set(), True)], daemon=True)
    w.start()
    r = run_cli(["start", "--port", "0"], env)
    stop_watch.set()
    w.join(2)
    assert r.returncode == 1, r.stderr[-300:]
    assert seen, "the front never came up before LiteLLM's readiness wait"
    assert not alive(seen["pid"]) and not _healthy(seen["port"]), "a failed start left the paid front running"
    assert not (tmp_path / "state" / "state.json").exists()


def test_start_refuses_while_a_stop_is_in_progress(tmp_path):
    """QC a2: a start racing `stop` (front already down, LiteLLM still stopping) must not respawn a front the stop
    then orphans."""
    env = base_env(tmp_path)
    _ok(["start", "--port", "0"], env)
    st = _state(tmp_path)
    try:
        os.kill(st["pid"], signal.SIGKILL)
        assert _wait(lambda: not alive(st["pid"]), 5)
        (tmp_path / "state" / "state.json").write_text(json.dumps(dict(st, stopping=True)))
        r = run_cli(["start", "--port", "0"], env)
        assert r.returncode == 1 and "stop" in r.stderr, r.stderr[-300:]
        assert _state(tmp_path)["pid"] == st["pid"], "start respawned a front into a stop"
    finally:
        (tmp_path / "state" / "state.json").write_text(json.dumps(st))
        run_cli(["stop"], env)


def test_a_stale_stop_marker_with_every_process_dead_does_not_block_start(tmp_path):
    """Live 2026-12-27: `launchctl kickstart -k` killed `run` mid-stop, leaving stopping=true with the front AND
    LiteLLM already dead. Every start then refused "a stop is in progress" and launchd respawned it every 10 s:
    the broker stayed down until someone ran `stop` by hand. A marker whose processes are all gone is stale."""
    env = base_env(tmp_path)
    _ok(["start", "--port", "0"], env)
    st = _state(tmp_path)
    for rec in (st, st["litellm"]):
        os.kill(rec["pid"], signal.SIGKILL)
        assert _wait(lambda rec=rec: not alive(rec["pid"]), 5)
    (tmp_path / "state" / "state.json").write_text(json.dumps(dict(st, stopping=True)))
    try:
        r = run_cli(["start", "--port", "0"], env)
        assert r.returncode == 0, r.stderr[-300:]
        new = _state(tmp_path)
        assert new["pid"] != st["pid"] and alive(new["pid"]) and not new.get("stopping")
    finally:
        run_cli(["stop"], env)


def test_a_front_respawned_while_stop_removed_the_record_is_taken_down(tmp_path, monkeypatch):
    """QC a3: `run` respawning a front while `stop` finishes must not resurrect the record or leave the front."""
    fb = _fa_broker()
    state = tmp_path / "state"
    state.mkdir()
    sf = state / "state.json"
    rec = {"pid": 1, "port": 1, "litellm": {"pid": 2}}
    sf.write_text(json.dumps(rec))
    spawned = []

    def fake_spawn(_state, _port):
        p = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(60)"])
        spawned.append(p)
        sf.unlink()  # `stop` completed while the front booted
        return p, None
    monkeypatch.setattr(fb, "_spawn_front", fake_spawn)
    why = fb._front_back(sf, dict(rec))
    assert why and "stop" in why
    assert not sf.exists(), "the stopped broker's record was written back"
    assert spawned[0].wait(timeout=5) is not None, "the respawned front was left running"


def test_free_lane_bound_defaults_to_the_free_session_cap(monkeypatch):
    # user 12-27: free sessions allow far longer than 120 s; remote-session.sh caps a request at 1800 s
    import importlib.util as u
    s = u.spec_from_file_location("_fbf_t", Path(__file__).resolve().parent.parent / "bin" / "fa_broker_front.py")
    m = u.module_from_spec(s); sys.modules[s.name] = m; s.loader.exec_module(m)
    monkeypatch.delenv("FA_BROKER_LITELLM_TIMEOUT_S", raising=False)
    assert m._litellm_timeout() == 1800.0


def test_an_invalid_free_lane_bound_stops_the_front_at_start(tmp_path):
    # checked when the front starts: per request, ConfigError escaped the handler and dropped the connection
    env = dict(os.environ, FA_BROKER_LITELLM_TIMEOUT_S="soon")
    r = subprocess.run([sys.executable, str(Path(__file__).resolve().parent.parent / "bin" / "fa_broker_front.py"),
                        "--port", "0", "--state-dir", str(tmp_path)], env=env, capture_output=True, text=True, timeout=60)
    assert r.returncode == 2 and "FA_BROKER_LITELLM_TIMEOUT_S" in r.stderr, (r.returncode, r.stderr[-300:])
