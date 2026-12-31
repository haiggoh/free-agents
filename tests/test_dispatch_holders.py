"""A local dispatch declares its server's lifetime and releases it on EVERY exit path (R3.3).

  "server": "once" (default) → the dispatch's holder is released right after the reply, on success,
            failure, timeout and fall-through alike; the server stops if nobody else holds it.
  "server": "run"            → the holder lives with the calling Claude session and is released by
            the SessionEnd hook (hooks/release-run-holders.py) or `free-agent-tool.py --release PORT`.
Measured 2026-12-06: a dispatch whose local attempts failed with "model loading" left every server
it started resident. The stub hotswap below emulates the real contract (meta file + holder +
SERVER_STARTED/SUCCESS_PORT); the "server" is a real http.server on a scratch port, so the real lsof/attachment probes run. No real server or port is used.
"""
import importlib.util
import json
import os
import subprocess
import sys
import textwrap
import time
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "bin"))
import server_holders as sh  # noqa: E402

_SPEC = importlib.util.spec_from_file_location("fat_holders", ROOT / "bin" / "free-agent-tool.py")
assert _SPEC is not None and _SPEC.loader is not None
PORT = 18406 + (os.getpid() % 1000)   # per-worker: a fixed port collided across -n 12 workers
                                      # (squatter listener read as "server stopped", gate flake)

STUB = textwrap.dedent(f"""\
    #!/usr/bin/env bash
    # stub hotswap: reuse when STUB_REUSE=1, else start a fresh "server" (sleep)
    meta="$FA_HOTSWAP_META_DIR/server_{PORT}.meta"
    if [ "${{STUB_REUSE:-0}}" = 1 ] && [ -f "$meta" ]; then started=0; else
        python3 -m http.server {PORT} --bind 127.0.0.1 >/dev/null 2>&1 &
        lp=""; for _ in $(seq 50); do lp=$(lsof -nP -iTCP:{PORT} -sTCP:LISTEN -t 2>/dev/null | head -1); [ -n "$lp" ] && break; sleep 0.1; done
        # the LISTENER pid, as real hotswap meta records (framework python3 forks a child)
        echo "backend=stub" > "$meta"; echo "pid=$lp" >> "$meta"; started=1
        [ -n "${{STUB_HANG:-}}" ] && sleep "$STUB_HANG"
    fi
    echo "SERVER_STARTED=$started"
    if [ -n "${{FA_HOLDER_KIND:-}}" ]; then
        args=({PORT} "$FA_HOLDER_KIND" "${{FA_HOLDER_OWNER_PID:-$PPID}}")
        [ -n "${{FA_HOLDER_SESSION:-}}" ] && args+=(--session "$FA_HOLDER_SESSION")
        echo "HOLDER_ID=$(python3 "{ROOT}/bin/server_holders.py" add "${{args[@]}}")"
    fi
    echo "SUCCESS_PORT={PORT}"
    # STUB_FAIL_AFTER_HOLDER=1: emulate hotswap printing HOLDER_ID/SUCCESS_PORT (via _succeed)
    # and THEN failing (preflight warmup) with exit 1 — the real 0.74.0 dogfood leak.
    [ -n "${{STUB_FAIL_AFTER_HOLDER:-}}" ] && exit 1
    exit 0
""")


def server_pid(meta):
    for line in (meta / f"server_{PORT}.meta").read_text().splitlines():
        if line.startswith("pid="):
            return int(line[4:])


def alive(pid):
    try:
        os.kill(pid, 0)
        return True
    except OSError:
        return False


def gone_within(pid, s=15):
    end = time.time() + s
    while time.time() < end:
        if not alive(pid):
            return True
        time.sleep(0.1)
    return False


@pytest.fixture
def env(monkeypatch, tmp_path):
    meta = tmp_path / "meta"
    meta.mkdir()
    stub = tmp_path / "hotswap-stub.sh"
    stub.write_text(STUB)
    stub.chmod(0o755)
    monkeypatch.setenv("FA_HOTSWAP_META_DIR", str(meta))
    monkeypatch.setenv("FA_HOTSWAP_SCRIPT", str(stub))
    monkeypatch.setenv("FREE_AGENTS_CONFIG_DIR", str(tmp_path / "cfg"))
    monkeypatch.delenv("FA_SERVER_LIFECYCLE", raising=False)
    mod = importlib.util.module_from_spec(_SPEC)
    _SPEC.loader.exec_module(mod)
    yield mod, meta
    try:
        os.kill(server_pid(meta), 9)
    except (OSError, TypeError, FileNotFoundError):
        pass


def test_once_success_stops_the_server_it_started(env, monkeypatch):
    fat, meta = env
    monkeypatch.setattr(fat, "_local_chat", lambda port, payload: "the answer")
    assert fat.execute_local_dispatch("x", "p", "spoof") == "the answer"
    assert gone_within(server_pid(meta)), "a one-off dispatch left its server resident"
    assert sh.live(PORT) == []


@pytest.mark.load_sensitive  # 0.92.1 gate 2026-12-21 (load ~21): the failed server was still resident past the exit wait; passes solo
def test_once_released_on_failure(env, monkeypatch):
    fat, meta = env

    def boom(port, payload):
        raise RuntimeError('Failed to parse response: {"detail": "model loading"}')
    monkeypatch.setattr(fat, "_local_chat", boom)
    with pytest.raises(RuntimeError):
        fat.execute_local_dispatch("x", "p", "spoof")
    assert gone_within(server_pid(meta)), "a failed attempt left its server resident"


def test_once_released_on_fallthrough(env, monkeypatch):
    """dispatch_entry's fall-through (DispatchFailed → next attempt) releases too."""
    fat, meta = env
    monkeypatch.setattr(fat, "_local_chat", lambda port, payload: "")
    monkeypatch.setattr(fat, "get_model_endpoint", lambda alias: ("rapid", "spoof", "", ""))
    with pytest.raises(fat.DispatchFailed):
        fat.dispatch_entry({"id": "local-x", "kind": "local", "alias": "x"}, "p", dict(os.environ))
    assert gone_within(server_pid(meta))


def test_once_released_when_hotswap_fails_after_registering(env, monkeypatch):
    """Real 0.74.0 dogfood finding: hotswap can print HOLDER_ID and still exit 1 (the preflight
    warmup fails after _succeed) — the failure path must release that holder and stop the
    server, not leak both until the next reclaim."""
    fat, meta = env
    monkeypatch.setenv("STUB_FAIL_AFTER_HOLDER", "1")
    with pytest.raises(RuntimeError):
        fat.execute_local_dispatch("x", "p", "spoof")
    assert sh.live(PORT) == [], "holder registered before the hotswap failure was not released"
    assert gone_within(server_pid(meta)), "server left resident after hotswap exit 1"


# load_sensitive: timeout-driven; failed the 0.92.1 gate at load ~25 and on pristine main too.
@pytest.mark.load_sensitive
def test_hotswap_timeout_stops_the_server_it_started(env, monkeypatch):
    fat, meta = env
    monkeypatch.setenv("STUB_HANG", "30")
    monkeypatch.setenv("FA_HOTSWAP_TIMEOUT_S", "2")
    with pytest.raises(RuntimeError):
        fat.execute_local_dispatch("x", "p", "spoof")
    assert gone_within(server_pid(meta)), "a timed-out hotswap left its loading server resident"


def test_reused_server_held_by_another_is_not_stopped(env, monkeypatch):
    fat, meta = env
    monkeypatch.setattr(fat, "_local_chat", lambda port, payload: "a")
    other = subprocess.Popen(["sleep", "300"])
    try:
        monkeypatch.setenv("FA_HOLDER_KIND", "session")          # an earlier full session holds it
        monkeypatch.setenv("FA_HOLDER_OWNER_PID", str(other.pid))
        subprocess.run([os.environ["FA_HOTSWAP_SCRIPT"]], check=True, capture_output=True)
        monkeypatch.delenv("FA_HOLDER_KIND")
        monkeypatch.delenv("FA_HOLDER_OWNER_PID")
        monkeypatch.setenv("STUB_REUSE", "1")
        fat.execute_local_dispatch("x", "p", "spoof")
        time.sleep(4.5)                     # past the detached stop's settle window
        assert alive(server_pid(meta)), "reuse must never transfer ownership"
        assert [h["kind"] for h in sh.live(PORT)] == ["session"]
    finally:
        other.kill(); other.wait()


def test_run_holder_survives_until_session_end(env, monkeypatch):
    fat, meta = env
    monkeypatch.setattr(fat, "_local_chat", lambda port, payload: "a")
    monkeypatch.setenv("CLAUDE_CODE_SESSION_ID", "sess-42")
    fat.execute_local_dispatch("x", "p", "spoof", server="run")
    time.sleep(4.5)                         # past any detached stop's settle window
    assert alive(server_pid(meta)), "a run-scoped server must stay up for the session"
    hook = subprocess.run([sys.executable, str(ROOT / "hooks/release-run-holders.py")],
                          input=json.dumps({"session_id": "sess-42", "hook_event_name": "SessionEnd"}),
                          capture_output=True, text=True, timeout=60)
    assert hook.returncode == 0, hook.stderr
    assert gone_within(server_pid(meta)), "SessionEnd did not release the run holder"


def test_release_cli(env, monkeypatch):
    fat, meta = env
    monkeypatch.setattr(fat, "_local_chat", lambda port, payload: "a")
    monkeypatch.setenv("CLAUDE_CODE_SESSION_ID", "sess-7")
    fat.execute_local_dispatch("x", "p", "spoof", server="run")
    p = subprocess.run([sys.executable, str(ROOT / "bin/free-agent-tool.py"), "--release", str(PORT)],
                       capture_output=True, text=True, timeout=60)
    assert p.returncode == 0, p.stderr
    assert gone_within(server_pid(meta))


def test_unknown_server_value_refused(env, capsys):
    fat, _ = env
    assert fat.run({"prompt": "x", "server": "forever"}, dict(os.environ)) == 1
    assert "server" in capsys.readouterr().err


def test_registered_sessionend_command_releases(env, monkeypatch):
    """Delivery: the command exactly as hooks/hooks.json registers it, run by a shell."""
    fat, meta = env
    monkeypatch.setattr(fat, "_local_chat", lambda port, payload: "a")
    monkeypatch.setenv("CLAUDE_CODE_SESSION_ID", "sess-99")
    fat.execute_local_dispatch("x", "p", "spoof", server="run")
    hooks = json.loads((ROOT / "hooks/hooks.json").read_text())
    cmds = [h["command"] for e in hooks["hooks"]["SessionEnd"] for h in e["hooks"]
            if "release-run-holders.py" in h["command"]]
    assert len(cmds) == 1, cmds
    p = subprocess.run(["/bin/sh", "-c", cmds[0]], input=json.dumps({"session_id": "sess-99"}),
                       capture_output=True, text=True, timeout=60,
                       env={**os.environ, "CLAUDE_PLUGIN_ROOT": str(ROOT)})
    assert p.returncode == 0, p.stderr
    assert gone_within(server_pid(meta))
