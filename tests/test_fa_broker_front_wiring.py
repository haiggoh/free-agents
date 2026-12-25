#!/usr/bin/env python3
"""S1 (Q4 option 3) wiring: `fa-broker start/run/stop` run the stdlib PAID front on the broker port and LiteLLM
on an internal loopback port. The front is the process `run` keeps alive (respawned in place, LiteLLM kept);
a LiteLLM outage degrades free routes only."""

from __future__ import annotations

import json
import os
import signal
import time
import urllib.request
from pathlib import Path

from tests.test_fa_broker_agent import alive, broker_pid, run_err, spawn_run
from tests.test_fa_broker_cli import base_env, run_cli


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


def test_run_respawns_a_killed_front_within_10_s_and_keeps_litellm(tmp_path):
    env = base_env(tmp_path)
    sup = spawn_run(env, tmp_path)
    try:
        old = broker_pid(tmp_path)
        st = _state(tmp_path)
        lit_pid, port = st["litellm"]["pid"], st["port"]
        os.kill(old, signal.SIGKILL)
        assert _wait(lambda: _state(tmp_path)["pid"] != old and _healthy(port), 10), run_err(tmp_path)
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


def test_run_exits_1_when_the_front_cannot_come_back_so_launchd_restarts_it(tmp_path):
    env = base_env(tmp_path)
    sup = spawn_run(env, tmp_path)
    try:
        old = broker_pid(tmp_path)
        lit_pid = _state(tmp_path)["litellm"]["pid"]
        (tmp_path / "state" / "runtime.json").unlink()  # a front cannot boot without it: the respawn must fail
        os.kill(old, signal.SIGKILL)
        assert sup.wait(timeout=30) == 1
        assert "front-died" in run_err(tmp_path)
        if alive(lit_pid):
            os.kill(lit_pid, signal.SIGKILL)
    finally:
        if sup.poll() is None:
            sup.kill()
        run_cli(["stop"], env)
