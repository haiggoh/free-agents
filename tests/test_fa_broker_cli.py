#!/usr/bin/env python3
"""Task 1.7 tests: the broker CLI and its process control (bin/fa-broker, bin/fa_broker.py)."""

from __future__ import annotations

import json
import os
import re
import stat
import subprocess
import sys
import time
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
BROKER = REPO / "bin" / "fa-broker"


def run_cli(args, env, timeout=120):  # 30 s timed out on a fork-stalled box (100 forks = 7.5 s, measured 2026-12-16)
    return subprocess.run([str(BROKER), *args], capture_output=True, text=True, env=env, timeout=timeout)


def wait_for(path: Path, timeout: float = 10.0) -> str:
    deadline = time.time() + timeout
    while time.time() < deadline:
        if path.exists():
            return path.read_text()
        time.sleep(0.1)
    raise AssertionError(f"{path} never appeared within {timeout}s")


def stub(tmp: Path, name: str, body: str) -> Path:
    p = tmp / name
    p.write_text("#!/usr/bin/env bash\n" + body)
    p.chmod(0o755)
    return p


def base_env(tmp: Path) -> dict:
    env = dict(os.environ)
    env["FA_BROKER_STATE_DIR"] = str(tmp / "state")
    # hermetic: never run the user's real credential helper or read their real provider keys
    env["FA_BROKER_HELPER"] = str(stub(tmp, "helper.sh", "echo STUB-KEY\n"))
    (tmp / "keys").mkdir(exist_ok=True)
    env["LA_API_KEYS_DIR"] = str(tmp / "keys")
    # stub litellm: records its argv, then sleeps like a real proxy
    env["FA_BROKER_LITELLM_CMD"] = str(stub(tmp, "stub-litellm.sh", 'echo "$@" > "%s/litellm.argv"\nexec sleep 300\n' % tmp))
    # stub hotswap: records args, prints the contract lines, spawns nothing
    hs = tmp / "stub-hotswap.sh"
    hs.write_text('#!/usr/bin/env bash\necho "$@" >> "%s/hotswap.argv"\necho SUCCESS_PORT=45671\necho DISPATCH_MODEL=claude-stub-1\n' % tmp)
    hs.chmod(0o755)
    env["FA_BROKER_HOTSWAP"] = str(hs)
    catalog = tmp / "catalog.json"
    catalog.write_text(json.dumps({
        "order": [
            {"id": "GLM 5.3 Flash", "kind": "remote", "provider": "nvidia", "model": "z-ai/glm-5.3-flash", "display": "GLM", "context_window": 131072},
            {"id": "local-qwen", "kind": "local", "model": "local/qwen38", "context_window": 32768},
        ]
    }))
    env["FA_BROKER_CATALOG"] = str(catalog)
    env["FA_BROKER_DEFAULT_ENTRY"] = str(REPO / "tests" / "fixtures" / "default_entry.sample.json")
    return env


def test_help_names_subcommands_and_env_vars():
    env = dict(os.environ)
    proc = run_cli(["--help"], env)
    assert proc.returncode == 0
    for word in ("start", "stop", "status", "render-entry", "FA_BROKER_STATE_DIR", "FA_BROKER_LITELLM_CMD", "FA_BROKER_HOTSWAP",
                 "FA_BROKER_HELPER", "FA_BROKER_STOP_GRACE_S", "LA_API_KEYS_DIR"):
        assert word in proc.stdout, word


def test_unknown_flag_exits_2_with_usage():
    proc = run_cli(["--definitely-not-a-flag"], dict(os.environ))
    assert proc.returncode == 2
    assert "usage" in proc.stderr.lower()


def test_start_refuses_the_live_proxy_band(tmp_path):
    env = base_env(tmp_path)
    for port in (4141, 4145, 4190):
        proc = run_cli(["start", "--port", str(port)], env)
        assert proc.returncode != 0, port
        assert "4141" in proc.stderr or "band" in proc.stderr
    assert not (tmp_path / "state" / "state.json").exists()


def test_start_writes_state_loopback_only_and_600_key(tmp_path):
    env = base_env(tmp_path)
    proc = run_cli(["start", "--port", "0"], env)
    assert proc.returncode == 0, proc.stderr
    state = json.loads((tmp_path / "state" / "state.json").read_text())
    assert state["pid"] > 0 and state["port"] > 0
    assert not (4141 <= state["port"] <= 4190)
    assert state["proc_start"]
    keyfile = Path(state["key_file"])
    assert keyfile.exists() and stat.S_IMODE(keyfile.stat().st_mode) == 0o600
    argv = wait_for(tmp_path / "litellm.argv")
    assert "127.0.0.1" in argv  # loopback bind only
    cfg = (tmp_path / "state" / "config.yaml").read_text()
    assert "claude-free-glm-5-3-flash" in cfg
    assert "claude-free-local-qwen" in cfg  # local route prepared via the hotswap stub
    hs_args = wait_for(tmp_path / "hotswap.argv")
    assert "local/qwen38" in hs_args
    proc2 = run_cli(["status"], env)
    assert proc2.returncode == 0 and "running" in proc2.stdout
    run_cli(["stop"], env)


def test_stop_kills_only_the_recorded_pid_decoy_survives(tmp_path):
    env = base_env(tmp_path)
    assert run_cli(["start", "--port", "0"], env).returncode == 0
    state = json.loads((tmp_path / "state" / "state.json").read_text())
    # decoy: a live process whose cmdline mentions litellm — a pkill -f mutant would kill it
    decoy = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(300)", "litellm-decoy"])
    try:
        proc = run_cli(["stop"], env)
        assert proc.returncode == 0, proc.stderr
        time.sleep(0.3)
        assert decoy.poll() is None, "decoy litellm-named process was killed"
        # the recorded broker pid is gone
        out = subprocess.run(["ps", "-p", str(state["pid"]), "-o", "pid="], capture_output=True, text=True).stdout
        assert out.strip() == ""
        assert not (tmp_path / "state" / "state.json").exists()
    finally:
        decoy.kill()


def test_stop_with_stale_state_signals_nothing(tmp_path):
    env = base_env(tmp_path)
    innocent = subprocess.Popen(["sleep", "300"])
    try:
        state_dir = tmp_path / "state"
        state_dir.mkdir(parents=True)
        (state_dir / "state.json").write_text(json.dumps({
            "pid": innocent.pid, "port": 45999, "proc_start": "bogus-not-the-real-lstart",
            "key_file": str(state_dir / "broker.key"), "started_at": time.time(), "strict_free": False,
        }))
        proc = run_cli(["stop"], env)
        assert proc.returncode == 0
        time.sleep(0.3)
        assert innocent.poll() is None, "stale state file must not signal any pid"
        assert "stale" in proc.stdout.lower() or "stale" in proc.stderr.lower()
    finally:
        innocent.kill()


def test_no_hardcoded_checkout_or_cache_version_literals():
    for rel in ("bin/fa-broker", "bin/fa_broker.py"):
        text = (REPO / rel).read_text()
        assert "ClaudeWorkspace" not in text, rel
        assert re.search(r"plugins/cache/[^\s/]+/[^\s/]+/\d+\.\d+", text) is None, rel
        assert "/Users/" not in text, rel


def test_render_entry_subcommand(tmp_path):
    env = base_env(tmp_path)
    out = tmp_path / "entry.json"
    proc = run_cli(["render-entry", "--out", str(out), "--base-url", "http://127.0.0.1:4170", "--cred-kind", "static"], env)
    assert proc.returncode == 0, proc.stderr
    entry = json.loads(out.read_text())
    assert entry["inferenceGatewayBaseUrl"] == "http://127.0.0.1:4170"
    assert stat.S_IMODE(out.stat().st_mode) == 0o600
    names = [m["name"] for m in entry["inferenceModels"]]
    assert "claude-free-glm-5-3-flash" in names and "claude-opus-5-5" in names


def alive(pid: int) -> bool:
    return subprocess.run(["ps", "-p", str(pid), "-o", "pid="], capture_output=True, text=True).stdout.strip() != ""


def state_of(tmp: Path) -> dict:
    return json.loads((tmp / "state" / "state.json").read_text())


def test_second_start_refuses_and_leaves_the_first_broker_alive(tmp_path):
    # M-B finding 1: a second start used to overwrite state.json and orphan the first proxy
    env = base_env(tmp_path)
    assert run_cli(["start", "--port", "0"], env).returncode == 0
    first = state_of(tmp_path)
    try:
        second = run_cli(["start", "--port", "0"], env)
        assert second.returncode == 1
        assert "already running" in second.stderr
        assert state_of(tmp_path)["pid"] == first["pid"] and alive(first["pid"])
    finally:
        run_cli(["stop"], env)


def test_stop_escalates_to_sigkill_when_sigterm_is_ignored(tmp_path):
    # M-B finding 2: stop used to give up after SIGTERM, delete the state and report success
    env = base_env(tmp_path)
    env["FA_BROKER_LITELLM_CMD"] = str(stub(tmp_path, "deaf.sh", "trap '' TERM\nwhile true; do sleep 1; done\n"))
    env["FA_BROKER_STOP_GRACE_S"] = "1"
    assert run_cli(["start", "--port", "0"], env).returncode == 0
    pid = state_of(tmp_path)["pid"]
    proc = run_cli(["stop"], env)
    assert proc.returncode == 0, proc.stderr
    assert json.loads(proc.stdout)["status"] == "killed"
    assert not alive(pid) and not (tmp_path / "state" / "state.json").exists()


def test_invalid_stop_grace_fails_loudly(tmp_path):
    env = base_env(tmp_path)
    env["FA_BROKER_STOP_GRACE_S"] = "soon"
    proc = run_cli(["stop"], env)
    assert proc.returncode == 2 and "FA_BROKER_STOP_GRACE_S" in proc.stderr


def test_missing_or_failing_helper_fails_loudly_without_a_traceback(tmp_path):
    # M-B finding 7: a missing helper used to crash start with a raw FileNotFoundError
    env = base_env(tmp_path)
    env["FA_BROKER_HELPER"] = str(tmp_path / "no-such-helper")
    proc = run_cli(["start", "--port", "0"], env)
    assert proc.returncode == 2 and "no-such-helper" in proc.stderr and "Traceback" not in proc.stderr
    env["FA_BROKER_HELPER"] = str(stub(tmp_path, "failing.sh", "exit 3\n"))
    proc = run_cli(["start", "--port", "0"], env)
    assert proc.returncode == 2 and "failing.sh" in proc.stderr and "Traceback" not in proc.stderr
    assert not (tmp_path / "state" / "state.json").exists()


def test_state_files_are_private(tmp_path):
    # M-B finding 8: the state dir and the proxy log used the default umask
    env = base_env(tmp_path)
    assert run_cli(["start", "--port", "0"], env).returncode == 0
    try:
        state = tmp_path / "state"
        assert stat.S_IMODE(state.stat().st_mode) == 0o700
        for name in ("litellm.log", "runtime.json", "broker.key"):
            assert stat.S_IMODE((state / name).stat().st_mode) == 0o600, name
    finally:
        run_cli(["stop"], env)


def test_start_fails_when_the_proxy_dies_immediately(tmp_path):
    env = base_env(tmp_path)
    env["FA_BROKER_LITELLM_CMD"] = str(stub(tmp_path, "dies.sh", "exit 3\n"))
    proc = run_cli(["start", "--port", "0"], env)
    assert proc.returncode == 1 and "exited" in proc.stderr
    assert not (tmp_path / "state" / "state.json").exists()


def test_loose_modes_of_an_existing_state_dir_and_log_are_tightened(tmp_path):
    # mkdir(mode=0o700) only covers a fresh directory; an older run may have left both loose
    env = base_env(tmp_path)
    state = tmp_path / "state"
    state.mkdir(mode=0o755)
    state.chmod(0o755)
    log = state / "litellm.log"
    log.write_text("old run\n")
    log.chmod(0o644)
    assert run_cli(["start", "--port", "0"], env).returncode == 0
    try:
        assert stat.S_IMODE(state.stat().st_mode) == 0o700
        assert stat.S_IMODE(log.stat().st_mode) == 0o600
    finally:
        run_cli(["stop"], env)


def test_start_reuses_the_existing_broker_key(tmp_path):
    # An installed Desktop entry embeds inferenceGatewayApiKey — a re-mint on
    # every start would 401 the entry after the first restart.
    env = base_env(tmp_path)
    assert run_cli(["start", "--port", "0"], env).returncode == 0
    keyfile = Path(json.loads((tmp_path / "state" / "state.json").read_text())["key_file"])
    first = keyfile.read_text()
    assert run_cli(["stop"], env).returncode == 0
    assert run_cli(["start", "--port", "0"], env).returncode == 0
    try:
        assert keyfile.read_text() == first, "start re-minted the broker key; the installed entry would go stale"
        assert stat.S_IMODE(keyfile.stat().st_mode) == 0o600
    finally:
        run_cli(["stop"], env)


def test_start_default_port_is_fixed_not_ephemeral(tmp_path):
    # The rendered entry pins the base-url — an ephemeral default port would
    # break it on every restart the same way a re-minted key would.
    env = base_env(tmp_path)
    assert run_cli(["start"], env).returncode == 0
    try:
        state = json.loads((tmp_path / "state" / "state.json").read_text())
        assert state["port"] == 4135, state["port"]
        assert not (4141 <= state["port"] <= 4190)
    finally:
        run_cli(["stop"], env)
