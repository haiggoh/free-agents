#!/usr/bin/env python3
"""Task 5 (shapes D/E): a loading local server is waited on, not failed; SUCCESS_PORT beats exit 1.

_local_chat: a {"detail": "model loading"} reply means WAIT (bounded, FA_LOCAL_LOADING_WAIT_S
default 600s, poll FA_LOCAL_LOADING_POLL_S default 5s), not "Failed to parse response".
execute_local_dispatch: a hotswap that printed SUCCESS_PORT but exited 1 still has a live
server — proceed with a warning instead of raising (2026-12-08 shape E).
"""
import importlib.machinery
import importlib.util
import json
import sys
import types
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
BIN = ROOT / "bin" / "free-agent-tool.py"


def _load(path, name):
    loader = importlib.machinery.SourceFileLoader(name, str(path))
    spec = importlib.util.spec_from_loader(name, loader)
    assert spec is not None and spec.loader is not None
    mod = importlib.util.module_from_spec(spec)
    loader.exec_module(mod)
    return mod


fat = _load(BIN, "free_agent_tool_task5")


class FakeResult:
    def __init__(self, rc=0, stdout="", stderr=""):
        self.returncode = rc
        self.stdout = stdout
        self.stderr = stderr


def fake_curl(monkeypatch, responses):
    """Replace subprocess.run: each call pops one scripted response. Returns the call list."""
    calls = []

    def _run(args, **kw):
        calls.append(args)
        out = responses.pop(0) if responses else {"choices": [{"message": {"content": "ok"}}]}
        if isinstance(out, Exception):
            raise out
        return FakeResult(0, json.dumps(out))

    monkeypatch.setattr(fat.subprocess, "run", _run)
    return calls


def test_model_loading_is_waited_not_failed(monkeypatch):
    monkeypatch.setenv("FA_LOCAL_LOADING_WAIT_S", "5")
    monkeypatch.setenv("FA_LOCAL_LOADING_POLL_S", "0.01")
    calls = fake_curl(monkeypatch, [
        {"detail": "model loading"},
        {"detail": "model loading"},
        {"choices": [{"message": {"content": "real answer"}}]},
    ])
    out = fat._local_chat(18999, {"model": "m"})
    assert out == "real answer"
    assert len(calls) == 3, "two loading replies were waited out, third answered"


def test_loading_bound_then_clear_failure(monkeypatch):
    monkeypatch.setenv("FA_LOCAL_LOADING_WAIT_S", "0.2")
    monkeypatch.setenv("FA_LOCAL_LOADING_POLL_S", "0.05")
    calls = fake_curl(monkeypatch, [{"detail": "model loading"}] * 50)
    try:
        fat._local_chat(18999, {"model": "m"})
        raise AssertionError("must raise once the wait bound passes")
    except RuntimeError as err:
        assert "parse" in str(err) or "loading" in str(err), err
    assert len(calls) > 1, "it waited (multiple polls) before giving up"


def test_invalid_loading_env_aborts_naming_the_variable(monkeypatch):
    # T5-3: a set-but-invalid override must fail loudly and name the variable
    monkeypatch.setenv("FA_LOCAL_LOADING_WAIT_S", "abc")
    try:
        fat._local_chat(18999, {"model": "m"})
        raise AssertionError("must abort on the invalid value")
    except ValueError as err:
        assert "FA_LOCAL_LOADING_WAIT_S" in str(err), err


def test_success_port_beats_exit_1(monkeypatch):
    fake_sh = types.ModuleType("server_holders")
    fake_sh.release = lambda *a, **k: None
    fake_sh.live = lambda port: []
    fake_sh.stop_detached = lambda port: None
    fake_sh.claude_ancestor_pid = lambda: None
    monkeypatch.setitem(sys.modules, "server_holders", fake_sh)
    released = []
    monkeypatch.setattr(fat, "_release_once_holders", lambda out: released.append(out))
    monkeypatch.setattr(fat, "_local_chat", lambda port, payload: "local answer")
    monkeypatch.setattr(fat, "_hotswap_script", lambda: Path("/fake/hotswap.sh"))
    monkeypatch.setattr(fat, "_hotswap_timeout_s", lambda: 5.0)

    def _run(args, **kw):
        _ = (args, kw)
        # 2026-12-08 shape E: warmup OK + SUCCESS_PORT printed, then the script still exited 1
        return FakeResult(1, "Preflight warmup OK\nSUCCESS_PORT=18999\nHOLDER_ID=h1\n", "late exit 1")

    monkeypatch.setattr(fat.subprocess, "run", _run)
    out = fat.execute_local_dispatch("alias", "prompt", "spoof", server="once")
    assert out == "local answer", "a printed SUCCESS_PORT means the server is live — use it"
    assert released == [], "holders of a live server must NOT be released on a late exit 1"
