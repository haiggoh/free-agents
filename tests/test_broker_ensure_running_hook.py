#!/usr/bin/env python3
"""S1 guard (b): the UserPromptSubmit ensure-running hook. One state read + one port probe; when the paid front
is down (and the broker was not stopped on purpose) it starts `fa-broker start` detached and returns at once.
Fail-open: every path exits 0."""

from __future__ import annotations

import json
import os
import signal
import subprocess
import sys
import time
from pathlib import Path

from tests.test_fa_broker_agent import alive
from tests.test_fa_broker_cli import REPO, base_env, run_cli
from tests.test_fa_broker_front_wiring import _healthy, _ok, _state, _wait

HOOK = REPO / "hooks" / "broker-ensure-running.py"


def _hook(env: dict, payload: str = '{"hook_event_name": "UserPromptSubmit"}'):
    t0 = time.monotonic()
    r = subprocess.run([sys.executable, str(HOOK)], input=payload, env=env, capture_output=True, text=True, timeout=10)
    return r, time.monotonic() - t0


def _spawned(tmp: Path) -> bool:
    return (tmp / "state" / "ensure-running.at").exists()


def test_help_runs_without_doing_anything(tmp_path):
    r = subprocess.run([sys.executable, str(HOOK), "--help"], env=base_env(tmp_path), capture_output=True, text=True, timeout=10)
    assert r.returncode == 0 and "UserPromptSubmit" in r.stdout and "FA_BROKER_STATE_DIR" in r.stdout
    assert not (tmp_path / "state").exists()


def test_no_broker_state_is_a_silent_no_op(tmp_path):
    r, took = _hook(base_env(tmp_path))
    assert (r.returncode, r.stdout, r.stderr) == (0, "", "")
    assert not _spawned(tmp_path)


def test_unreadable_state_is_a_silent_no_op(tmp_path):
    (tmp_path / "state").mkdir()
    (tmp_path / "state" / "state.json").write_text("{not json")
    r, _ = _hook(base_env(tmp_path))
    assert (r.returncode, r.stdout) == (0, "")
    assert not _spawned(tmp_path)


def test_a_running_front_is_left_alone_and_the_check_is_fast(tmp_path):
    env = base_env(tmp_path)
    _ok(["start", "--port", "0"], env)
    try:
        r, took = _hook(env)
        assert (r.returncode, r.stdout) == (0, "")
        assert not _spawned(tmp_path)
        r, took = _hook(env)  # warm: the interpreter start dominates; the hook's own work must stay small
        assert took < 1.0, f"hook took {took:.3f} s"
    finally:
        run_cli(["stop"], env)


def test_an_intentional_stop_is_respected(tmp_path):
    env = base_env(tmp_path)
    _ok(["start", "--port", "0"], env)
    st = _state(tmp_path)
    try:
        rec = dict(st, stopping=True)
        (tmp_path / "state" / "state.json").write_text(json.dumps(rec))
        os.kill(st["pid"], signal.SIGKILL)
        assert _wait(lambda: not alive(st["pid"]), 5)
        r, _ = _hook(env)
        assert (r.returncode, r.stdout) == (0, "")
        assert not _spawned(tmp_path)
    finally:
        run_cli(["stop"], env)


def test_a_dead_front_is_restarted_detached_and_litellm_is_kept(tmp_path):
    env = base_env(tmp_path)
    _ok(["start", "--port", "0"], env)
    st = _state(tmp_path)
    try:
        os.kill(st["pid"], signal.SIGKILL)
        assert _wait(lambda: not alive(st["pid"]), 5)
        r, took = _hook(env)
        assert r.returncode == 0
        assert "restarting" in json.loads(r.stdout)["systemMessage"]
        assert took < 2.0, f"the hook waited for the restart ({took:.2f} s); it must return at once"
        assert _wait(lambda: _state(tmp_path)["pid"] != st["pid"] and _healthy(st["port"]), 10)
        assert _state(tmp_path)["litellm"]["pid"] == st["litellm"]["pid"]
        r2, _ = _hook(env)  # healthy again: nothing more to do
        assert (r2.returncode, r2.stdout) == (0, "")
    finally:
        run_cli(["stop"], env)


def test_a_second_prompt_during_the_restart_does_not_spawn_again(tmp_path):
    env = base_env(tmp_path)
    (tmp_path / "state").mkdir()
    (tmp_path / "state" / "state.json").write_text(json.dumps({"pid": 999999, "port": 1, "litellm": {"pid": 999998}}))
    (tmp_path / "state" / "ensure-running.at").write_text(str(time.time()))
    r, _ = _hook(env)
    assert (r.returncode, r.stdout) == (0, ""), "a restart already in flight must not be started twice"
