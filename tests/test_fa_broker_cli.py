#!/usr/bin/env python3
"""Task 1.7 tests: the broker CLI and its process control (bin/fa-broker, bin/fa_broker.py)."""

from __future__ import annotations

import json
import os
import re
import signal
import socket
import stat
import subprocess
import sys
import time
from pathlib import Path

import pytest

from tests.lib.hermetic_env import scrub_secrets  # waypoint free-agents-test-env-key-leak

def _route_name(alias: str) -> str:  # names come from the shipped function, never retyped
    import importlib.util as _u
    _s = _u.spec_from_file_location("_fa_broker_routes_t", Path(__file__).resolve().parent.parent / "bin" / "fa_broker_routes.py")
    _m = _u.module_from_spec(_s); __import__("sys").modules[_s.name] = _m; _s.loader.exec_module(_m)
    return _m.route_name(alias)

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


_PROXY_STUB = '''#!/usr/bin/env python3
# stand-in for `litellm --config C --port N --host H`: records argv, then behaves per MODE
import http.server, os, signal, sys, time
MODE = @MODE@
open(@ARGV_OUT@, "w").write(" ".join(sys.argv[1:]) + "\\n")
if MODE == "dies-now":
    sys.exit(3)
if MODE == "dies-late":  # like uvicorn failing to bind a busy port AFTER the slow import
    time.sleep(2)
    sys.exit(1)
if MODE == "hangs":  # alive but never ready
    time.sleep(600)
    sys.exit(0)
if MODE == "slow-ready":  # a proxy still importing: alive, not yet serving
    time.sleep(6)
if MODE == "deaf":
    signal.signal(signal.SIGTERM, signal.SIG_IGN)
port = int(sys.argv[sys.argv.index("--port") + 1])


class H(http.server.BaseHTTPRequestHandler):
    def do_GET(self):
        self.send_response(200)
        self.end_headers()
        self.wfile.write(b"ok")

    def do_POST(self):  # slow-post only: healthy, accepting, answers after SLOW_POST_S seconds
        if MODE != "slow-post":
            self.send_error(501)
            return
        time.sleep(int(os.environ.get("SLOW_POST_S", "10")))
        self.send_response(200)
        self.end_headers()
        self.wfile.write(b"ok")

    def log_message(self, *a):
        pass


http.server.HTTPServer(("127.0.0.1", port), H).serve_forever()
'''


def proxy_stub(tmp: Path, mode: str = "serve") -> Path:
    """A fake proxy that really serves /health/liveliness on --port (start now waits for readiness)."""
    p = tmp / f"proxy-{mode}.py"
    p.write_text(_PROXY_STUB.replace("@MODE@", repr(mode)).replace("@ARGV_OUT@", repr(str(tmp / "litellm.argv"))))
    p.chmod(0o755)
    return p


def base_env(tmp: Path) -> dict:
    env = scrub_secrets(dict(os.environ))
    env["FA_BROKER_STATE_DIR"] = str(tmp / "state")
    # hermetic: never run the user's real credential helper or read their real provider keys
    env["FA_BROKER_HELPER"] = str(stub(tmp, "helper.sh", "echo STUB-KEY\n"))
    (tmp / "keys").mkdir(exist_ok=True)
    env["LA_API_KEYS_DIR"] = str(tmp / "keys")
    # stub litellm: records its argv, then sleeps like a real proxy
    env["FA_BROKER_LITELLM_CMD"] = str(proxy_stub(tmp, "serve"))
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
    env = scrub_secrets(dict(os.environ))
    proc = run_cli(["--help"], env)
    assert proc.returncode == 0
    for word in ("start", "stop", "status", "render-entry", "FA_BROKER_STATE_DIR", "FA_BROKER_LITELLM_CMD", "FA_BROKER_HOTSWAP",
                 "FA_BROKER_HELPER", "FA_BROKER_STOP_GRACE_S", "LA_API_KEYS_DIR"):
        assert word in proc.stdout, word


def test_unknown_flag_exits_2_with_usage():
    proc = run_cli(["--definitely-not-a-flag"], scrub_secrets(dict(os.environ)))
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
    assert _route_name("glm-5-3-flash") in cfg
    assert _route_name("local-qwen") in cfg  # local route prepared via the hotswap stub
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
    proc = run_cli(["render-entry", "--out", str(out), "--base-url", "http://127.0.0.1:4170", "--cred-kind", "static", "--with-model-list"], env)
    assert proc.returncode == 0, proc.stderr
    entry = json.loads(out.read_text())
    assert entry["inferenceGatewayBaseUrl"] == "http://127.0.0.1:4170"
    assert stat.S_IMODE(out.stat().st_mode) == 0o600
    names = [m["name"] for m in entry["inferenceModels"]]
    assert _route_name("glm-5-3-flash") in names and "claude-opus-5-5" in names


def test_render_entry_default_lets_desktop_discover_the_models(tmp_path):
    env = base_env(tmp_path)
    out = tmp_path / "entry.json"
    proc = run_cli(["render-entry", "--out", str(out), "--base-url", "http://127.0.0.1:4170", "--cred-kind", "static"], env)
    assert proc.returncode == 0, proc.stderr
    entry = json.loads(out.read_text())
    assert "inferenceModels" not in entry, "a static list replaces Desktop's discovery from GET /v1/models"
    assert entry["inferenceGatewayBaseUrl"] == "http://127.0.0.1:4170"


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
    env["FA_BROKER_LITELLM_CMD"] = str(proxy_stub(tmp_path, "deaf"))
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
    env["FA_BROKER_LITELLM_CMD"] = str(proxy_stub(tmp_path, "dies-now"))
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


def test_default_port_is_fixed_and_outside_the_live_band():
    # tested through the module, never by binding 4135 here (a real broker on this machine may hold it)
    import importlib.util

    spec = importlib.util.spec_from_file_location("fa_broker_under_test", REPO / "bin" / "fa_broker.py")
    mod = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = mod
    spec.loader.exec_module(mod)
    assert mod.DEFAULT_PORT == 4135 and not (4141 <= mod.DEFAULT_PORT <= 4190)
    assert mod.pick_port(None) == 4135  # no --port: the fixed port, so an installed entry keeps its base-url
    ephemeral = mod.pick_port(0)  # --port 0: a free one outside the band
    assert ephemeral != 4135 and not (4141 <= ephemeral <= 4190)
    assert mod.pick_port(5555) == 5555


# ---- fix-forward batch (0.86.1): defects found by the adversarial review of 0.86.0 -------------------------------


def make_config_library(tmp: Path, *, name: str = "Default", base: str = "https://gw.example.invalid") -> Path:
    lib = tmp / "configLibrary"
    lib.mkdir(exist_ok=True)
    entry = json.loads((REPO / "tests" / "fixtures" / "default_entry.sample.json").read_text())
    entry["inferenceGatewayBaseUrl"] = base
    (lib / "abc.json").write_text(json.dumps(entry))
    (lib / "_meta.json").write_text(json.dumps({"appliedId": "abc", "entries": [{"id": "abc", "name": name}]}))
    return lib


def env_no_default(tmp: Path, lib: Path | None = None) -> dict:
    """base_env WITHOUT the Default-entry variable — what a user following the README has."""
    env = base_env(tmp)
    env.pop("FA_BROKER_DEFAULT_ENTRY")
    env["FA_BROKER_CONFIG_LIBRARY"] = str(lib or (tmp / "no-such-library"))
    return env


def test_start_without_a_default_flag_discovers_the_configlibrary_default(tmp_path):
    # D1: the documented `fa-broker start` died with IsADirectoryError (Path("") == ".") unless an undocumented variable was set
    env = env_no_default(tmp_path, make_config_library(tmp_path))
    proc = run_cli(["start", "--port", "0"], env)
    assert proc.returncode == 0, proc.stderr
    try:
        cfg = (tmp_path / "state" / "config.yaml").read_text()
        rt = json.loads((tmp_path / "state" / "runtime.json").read_text())
        # 0.90.0: paid traffic is carried by the broker's own passthrough, not by a LiteLLM deployment, so the paid
        # base URL lives in runtime.json and LiteLLM never holds the JoyIA key
        assert rt["paid_base_url"] == "https://gw.example.invalid"
        # the restart script's --if-stale and the session hook compare against this
        assert rt["version"] == (REPO / "VERSION").read_text().strip()
        assert "gw.example.invalid" not in cfg and "JOYIA_DESKTOP_KEY" not in cfg
        assert not re.search(r"api_base:\s*$", cfg, re.M), "an empty api_base would default to api.anthropic.com"
    finally:
        run_cli(["stop"], env)


def test_start_with_no_default_entry_anywhere_exits_2_naming_the_flag_and_the_variable(tmp_path):
    proc = run_cli(["start", "--port", "0"], env_no_default(tmp_path))
    assert proc.returncode == 2 and "Traceback" not in proc.stderr
    assert "--default" in proc.stderr and "FA_BROKER_DEFAULT_ENTRY" in proc.stderr
    assert not (tmp_path / "state" / "state.json").exists()


def test_an_explicit_default_that_is_unusable_fails_loudly_and_never_falls_back(tmp_path):
    lib = make_config_library(tmp_path)  # a perfectly good discoverable Default exists — it must NOT be used instead
    garbage = tmp_path / "garbage.json"
    garbage.write_text("not json")
    for bad in (tmp_path / "missing.json", tmp_path, garbage):  # missing, a directory, not JSON
        env = env_no_default(tmp_path, lib)
        env["FA_BROKER_DEFAULT_ENTRY"] = str(bad)
        proc = run_cli(["start", "--port", "0"], env)
        assert proc.returncode == 2 and "Traceback" not in proc.stderr and "FA_BROKER_DEFAULT_ENTRY" in proc.stderr, (bad, proc.stderr)
    proc = run_cli(["start", "--port", "0", "--default", str(garbage)], env_no_default(tmp_path, lib))
    assert proc.returncode == 2 and "--default" in proc.stderr
    assert not (tmp_path / "state" / "state.json").exists()


def test_a_default_entry_without_a_usable_gateway_url_is_refused(tmp_path):
    # D7: with no inferenceGatewayBaseUrl the paid routes got an empty api_base, i.e. api.anthropic.com — with the JoyIA key
    for i, url in enumerate((None, "", "ftp://x.invalid", "http://gw.example.invalid")):  # missing, empty, wrong scheme, cleartext non-loopback
        entry = json.loads((REPO / "tests" / "fixtures" / "default_entry.sample.json").read_text())
        entry.pop("inferenceGatewayBaseUrl")
        if url is not None:
            entry["inferenceGatewayBaseUrl"] = url
        f = tmp_path / f"entry{i}.json"
        f.write_text(json.dumps(entry))
        env = base_env(tmp_path)
        env["FA_BROKER_DEFAULT_ENTRY"] = str(f)
        proc = run_cli(["start", "--port", "0"], env)
        assert proc.returncode == 2 and "inferenceGatewayBaseUrl" in proc.stderr and "api.anthropic.com" in proc.stderr, (url, proc.stderr)
        assert not (tmp_path / "state" / "config.yaml").exists(), f"config written for {url!r}"


def test_render_entry_with_only_out_works_and_points_at_the_default_port(tmp_path):
    # D5/D6: render-entry defaulted to port 4170 while start listens on 4135, and created the state dir with the default umask
    env = env_no_default(tmp_path, make_config_library(tmp_path))
    out = tmp_path / "entry.json"
    proc = run_cli(["render-entry", "--out", str(out)], env)
    assert proc.returncode == 0, proc.stderr
    entry = json.loads(out.read_text())
    assert entry["inferenceGatewayBaseUrl"] == "http://127.0.0.1:4135"
    state = tmp_path / "state"
    assert stat.S_IMODE(state.stat().st_mode) == 0o700 and stat.S_IMODE((state / "broker.key").stat().st_mode) == 0o600
    assert entry["inferenceGatewayApiKey"] == (state / "broker.key").read_text().strip()
    assert stat.S_IMODE(out.stat().st_mode) == 0o600


def test_render_entry_follows_the_running_brokers_port(tmp_path):
    env = env_no_default(tmp_path, make_config_library(tmp_path))
    assert run_cli(["start", "--port", "0"], env).returncode == 0
    try:
        out = tmp_path / "e.json"
        assert run_cli(["render-entry", "--out", str(out)], env).returncode == 0
        assert json.loads(out.read_text())["inferenceGatewayBaseUrl"] == f"http://127.0.0.1:{state_of(tmp_path)['port']}"
    finally:
        run_cli(["stop"], env)


def test_start_fails_when_the_proxy_dies_after_the_old_half_second_window(tmp_path):
    # D2, verified with the real LiteLLM: it logs the bind error AFTER "Application startup complete"
    env = base_env(tmp_path)
    env["FA_BROKER_LITELLM_CMD"] = str(proxy_stub(tmp_path, "dies-late"))
    proc = run_cli(["start", "--port", "0"], env)
    assert proc.returncode == 1 and "exited" in proc.stderr and "started" not in proc.stdout
    assert not (tmp_path / "state" / "state.json").exists()


def test_start_refuses_a_port_already_in_use_without_spawning_a_proxy(tmp_path):
    env = base_env(tmp_path)
    with socket.socket() as holder:
        holder.bind(("127.0.0.1", 0))
        holder.listen()
        proc = run_cli(["start", "--port", str(holder.getsockname()[1])], env)
    assert proc.returncode == 1 and "already in use" in proc.stderr
    assert not (tmp_path / "litellm.argv").exists(), "a proxy was spawned onto a busy port"
    assert not (tmp_path / "state" / "state.json").exists()


def test_start_gives_up_on_a_proxy_that_never_becomes_ready_and_leaves_no_orphan(tmp_path):
    env = base_env(tmp_path)
    env["FA_BROKER_LITELLM_CMD"] = str(proxy_stub(tmp_path, "hangs"))
    env["FA_BROKER_READY_S"] = "3"
    decoy = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(300)", str(tmp_path / "proxy-hangs.py") + "-decoy"])
    try:
        proc = run_cli(["start", "--port", "0"], env)
        assert decoy.poll() is None, "start killed a process it did not spawn (a by-name kill)"
    finally:
        decoy.kill()
    assert proc.returncode == 1 and "not ready" in proc.stderr
    assert not (tmp_path / "state" / "state.json").exists()
    orphans = subprocess.run(["pgrep", "-f", str(tmp_path / "proxy-hangs.py") + " "], capture_output=True, text=True).stdout.split()
    assert orphans == [], f"start left the proxy it spawned running: {orphans}"


def test_invalid_ready_wait_fails_loudly(tmp_path):
    env = base_env(tmp_path)
    env["FA_BROKER_READY_S"] = "soon"
    proc = run_cli(["start", "--port", "0"], env)
    assert proc.returncode == 2 and "FA_BROKER_READY_S" in proc.stderr
    assert not (tmp_path / "litellm.argv").exists()


def test_a_malformed_reused_key_is_refused_never_overwritten_and_a_padded_valid_one_is_reused(tmp_path):
    # D3: any broker.key content used to be reused silently as the broker credential (a 3-character key worked)
    env = base_env(tmp_path)
    state = tmp_path / "state"
    state.mkdir(mode=0o700)
    key = state / "broker.key"
    for bad in ("abc\n", "has spaces inside, padded to be long enough 0123456789\n", "x" * 31 + "\n"):
        key.write_text(bad)
        key.chmod(0o600)
        proc = run_cli(["start", "--port", "0"], env)
        assert proc.returncode == 2 and "broker.key" in proc.stderr and "Traceback" not in proc.stderr, (bad, proc.stderr)
        assert key.read_text() == bad, "a malformed key must be refused, not silently replaced"
    good = "A" * 43
    key.write_text(f"  {good}  \n")
    assert run_cli(["start", "--port", "0"], env).returncode == 0
    assert run_cli(["stop"], env).returncode == 0
    assert key.read_text().strip() == good
    key.write_text("")  # an empty file counts as absent: a fresh key is minted
    assert run_cli(["start", "--port", "0"], env).returncode == 0
    try:
        assert re.fullmatch(r"[A-Za-z0-9_-]{32,}", key.read_text().strip())
    finally:
        run_cli(["stop"], env)


def test_help_documents_key_reuse_default_port_default_entry_and_the_new_variables():
    out = run_cli(["--help"], scrub_secrets(dict(os.environ))).stdout
    for word in ("broker.key", "4135", "configLibrary", "FA_BROKER_READY_S", "FA_BROKER_CONFIG_LIBRARY",
                 "FA_BROKER_DEFAULT_ENTRY", "api.anthropic.com"):
        assert word in out, word
    assert "rotation" in out.lower()  # the help says "Rotation = delete broker.key"; compare case-insensitively
    sub = run_cli(["start", "--help"], scrub_secrets(dict(os.environ))).stdout
    assert "4135" in sub and "--default" in sub


# ---- M-C review findings (adversarial review of this fix-forward, 2026-12-18) -------------------------------------


def _mod():
    import importlib.util

    spec = importlib.util.spec_from_file_location("fa_broker_under_test2", REPO / "bin" / "fa_broker.py")
    mod = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = mod
    spec.loader.exec_module(mod)
    return mod


class _ExitedProc:
    def __init__(self, pid: int):
        self.pid, self.returncode = pid, 0

    def poll(self):
        return 0

    def kill(self):
        raise AssertionError("must not kill a child that already exited")

    def wait(self):
        pass


def test_abort_child_only_removes_a_state_file_that_is_its_own(tmp_path):
    # M-C F1: an aborting start used to delete the state of a NEWER broker started after an interleaved `stop`
    mod = _mod()
    state = tmp_path / "state.json"
    state.write_text(json.dumps({"pid": 99999, "port": 1}))
    mod._abort_child(_ExitedProc(12345), state)
    assert state.exists(), "deleted another broker's state.json"
    state.write_text(json.dumps({"pid": 12345, "port": 1}))
    mod._abort_child(_ExitedProc(12345), state)
    assert not state.exists()
    mod._abort_child(_ExitedProc(12345), state)  # already gone: no error


def test_a_hostile_entry_id_in_meta_json_cannot_escape_the_configlibrary(tmp_path):
    # M-C F2: pathlib discards the left side when the right is absolute, and ".." walks out
    (tmp_path / "evil.json").write_text(json.dumps({"inferenceGatewayBaseUrl": "https://evil.example.invalid"}))
    lib = tmp_path / "lib"
    lib.mkdir()
    for bad_id in (str(tmp_path / "evil"), "../evil"):
        (lib / "_meta.json").write_text(json.dumps({"appliedId": "x", "entries": [{"id": bad_id, "name": "Default"}]}))
        proc = run_cli(["start", "--port", "0"], env_no_default(tmp_path, lib))
        assert proc.returncode == 2 and "invalid entry id" in proc.stderr, (bad_id, proc.stderr)
        assert not (tmp_path / "state" / "config.yaml").exists()


def test_status_word_distinguishes_starting_running_and_stale():
    mod = _mod()
    assert mod.status_word({"pid": 1, "port": 2, "ready": False}, alive=True) == "starting"
    assert mod.status_word({"pid": 1, "port": 2, "ready": True}, alive=True) == "running"
    assert mod.status_word({"pid": 1, "port": 2}, alive=True) == "running"  # a state file from before the flag existed
    assert mod.status_word({"pid": 1, "port": 2, "ready": True}, alive=False) == "stale"


def test_status_says_starting_while_the_proxy_boots_and_running_after(tmp_path):
    # M-C F3: state.json is written BEFORE the readiness wait, so `status` used to say "running" for a proxy not serving yet
    env = base_env(tmp_path)
    env["FA_BROKER_LITELLM_CMD"] = str(proxy_stub(tmp_path, "slow-ready"))
    starter = subprocess.Popen([str(BROKER), "start", "--port", "0"], env=env, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
    try:
        deadline = time.time() + 40
        while not (tmp_path / "state" / "state.json").exists() and time.time() < deadline:
            time.sleep(0.1)
        mid = run_cli(["status"], env)
        assert json.loads(mid.stdout)["status"] == "starting" and mid.returncode == 1, mid.stdout
        _, err = starter.communicate(timeout=120)
        assert starter.returncode == 0, err
        after = run_cli(["status"], env)
        assert json.loads(after.stdout)["status"] == "running" and after.returncode == 0
    finally:
        if starter.poll() is None:
            starter.kill()
        run_cli(["stop"], env)


def test_empty_explicit_values_abort_instead_of_falling_back(tmp_path):
    # M-C F5: an empty string is falsy, so "--default ''" and an empty variable used to fall through to discovery
    lib = make_config_library(tmp_path)
    cases = [(["--default", ""], {}, "--default"), ([], {"FA_BROKER_DEFAULT_ENTRY": ""}, "FA_BROKER_DEFAULT_ENTRY"),
             ([], {"FA_BROKER_CONFIG_LIBRARY": ""}, "FA_BROKER_CONFIG_LIBRARY"), ([], {"FA_BROKER_CATALOG": ""}, "FA_BROKER_CATALOG")]
    for flags, extra, name in cases:
        env = env_no_default(tmp_path, lib)
        env.update(extra)
        proc = run_cli(["start", "--port", "0", *flags], env)
        assert proc.returncode == 2 and name in proc.stderr and "Traceback" not in proc.stderr, (name, proc.stderr)
        assert not (tmp_path / "state" / "state.json").exists()


def test_unreadable_state_json_is_reported_never_a_traceback_and_never_deleted(tmp_path):
    # M-C F7: a torn write (or any garbage) used to crash status/stop/start with a JSONDecodeError traceback
    env = base_env(tmp_path)
    state = tmp_path / "state"
    state.mkdir(mode=0o700)
    (state / "state.json").write_text('{"pid": 12')
    for cmd in (["status"], ["stop"], ["start", "--port", "0"]):
        proc = run_cli(cmd, env)
        text = proc.stdout + proc.stderr
        assert proc.returncode == 1 and "Traceback" not in text and "unreadable" in text and "state.json" in text, (cmd, text)
    assert (state / "state.json").read_text() == '{"pid": 12', "the user's file must not be deleted behind their back"


def test_state_json_is_replaced_atomically_and_privately(tmp_path, monkeypatch):
    # M-C F7: an in-place write lets a concurrent reader see a torn file. The atomic outcome is not deterministically
    # observable, so this pins the MECHANISM (write a temp file, os.replace it over the target) and the mode.
    mod = _mod()
    calls, real = [], os.replace
    monkeypatch.setattr(mod.os, "replace", lambda a, b: (calls.append((str(a), str(b))), real(a, b))[1])
    target = tmp_path / "state.json"
    mod.write_state(target, {"pid": 1, "port": 2})
    assert calls and calls[-1][1] == str(target) and json.loads(target.read_text())["pid"] == 1
    assert not list(tmp_path.glob("*.tmp")) and stat.S_IMODE(target.stat().st_mode) == 0o600


def test_ctrl_c_during_the_readiness_wait_aborts_cleanly_without_a_traceback(tmp_path):
    # M-C F4: KeyboardInterrupt used to be re-raised through main() — a raw traceback, against the "never a traceback" contract
    env = base_env(tmp_path)
    env["FA_BROKER_LITELLM_CMD"] = str(proxy_stub(tmp_path, "hangs"))
    env["FA_BROKER_READY_S"] = "120"
    # A background job of a NON-INTERACTIVE shell (a ship gate, nohup, `&` in a script) starts with SIGINT IGNORED, and
    # Python then never installs its Ctrl-C handler: the SIGINT below did nothing and `start` waited out the timeout
    # (failed the 0.90.0 ship gate, passed everywhere else). The test owns the signal disposition it depends on.
    starter = subprocess.Popen([str(BROKER), "start", "--port", "0"], env=env, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                               text=True, preexec_fn=lambda: signal.signal(signal.SIGINT, signal.SIG_DFL))
    try:
        deadline = time.time() + 40
        while not (tmp_path / "state" / "state.json").exists() and time.time() < deadline:
            time.sleep(0.1)
        time.sleep(1)  # let it reach the wait loop
        starter.send_signal(signal.SIGINT)
        _, err = starter.communicate(timeout=60)
    finally:
        if starter.poll() is None:
            starter.kill()
    assert starter.returncode == 1 and "interrupted" in err and "Traceback" not in err, err
    assert not (tmp_path / "state" / "state.json").exists()
    assert subprocess.run(["pgrep", "-f", str(tmp_path / "proxy-hangs.py") + " "], capture_output=True, text=True).stdout.split() == []


def test_start_refuses_a_port_that_is_bound_but_not_listening(tmp_path):
    # M-C F6: connect() to such a port is refused, so a connect-only probe called it free — and the proxy then failed to bind
    env = base_env(tmp_path)
    with socket.socket() as holder:
        holder.bind(("127.0.0.1", 0))  # bound, never listen()ing
        proc = run_cli(["start", "--port", str(holder.getsockname()[1])], env)
    assert proc.returncode == 1 and "already in use" in proc.stderr
    assert not (tmp_path / "litellm.argv").exists()


# load_sensitive: a timed port race; failed the 0.92.1 gate at load ~25 and on pristine main too.
@pytest.mark.load_sensitive
def test_a_port_taken_while_local_routes_are_prepared_is_caught_before_the_spawn(tmp_path):
    # M-C F6: preparing local routes (the hotswap script) can take minutes; the check must run AGAIN right before the spawn
    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        port = probe.getsockname()[1]
    holder = tmp_path / "hold.py"
    holder.write_text(f"import socket, time\ns = socket.socket()\ns.bind(('127.0.0.1', {port}))\ns.listen()\ntime.sleep(60)\n")
    env = base_env(tmp_path)
    env["FA_BROKER_HOTSWAP"] = str(stub(tmp_path, "hotswap-grabs-the-port.sh", f"python3 {holder} >/dev/null 2>&1 &\nsleep 1\necho SUCCESS_PORT=45671\n"))
    try:
        proc = run_cli(["start", "--port", str(port)], env)
    finally:
        subprocess.run(["pkill", "-f", str(holder)], capture_output=True)  # only the holder this test started
    assert proc.returncode == 1 and "already in use" in proc.stderr, proc.stderr
    assert not (tmp_path / "litellm.argv").exists(), "a proxy was spawned onto a port taken during preparation"


def test_start_records_defaults_paid_picker_rows_for_discovery(tmp_path):
    env = base_env(tmp_path)  # FA_BROKER_DEFAULT_ENTRY = the fixture, which lists sonnet, haiku and opus
    proc = run_cli(["start", "--port", "0"], env)
    assert proc.returncode == 0, proc.stderr
    try:
        rt = json.loads((tmp_path / "state" / "runtime.json").read_text())
        fixture = json.loads((REPO / "tests" / "fixtures" / "default_entry.sample.json").read_text())
        assert [m["name"] for m in rt["paid_models"]] == ["claude-sonnet", "claude-haiku", "claude-opus-5-5"]
        assert rt["paid_models"] == fixture["inferenceModels"], "copied verbatim: flags, tiers and labels are Default's own"
    finally:
        run_cli(["stop"], env)


def test_runtime_carries_the_paid_lane_settings_and_never_a_key(tmp_path):
    env = env_no_default(tmp_path, make_config_library(tmp_path))
    proc = run_cli(["start", "--port", "0"], env)
    assert proc.returncode == 0, proc.stderr
    try:
        raw = (tmp_path / "state" / "runtime.json").read_text()
        rt = json.loads(raw)
        assert rt["key_ttl_s"] == 60 and rt["helper"][-1] == "desktop"
        assert "keyswitch_bin" in rt
        assert "JOYIA_DESKTOP_KEY" not in raw
    finally:
        run_cli(["stop"], env)


def test_key_ttl_out_of_range_or_not_a_number_fails_loudly_before_anything_starts(tmp_path):
    for bad in ("often", "4", "301", "0"):
        env = env_no_default(tmp_path, make_config_library(tmp_path))
        env["FA_BROKER_KEY_TTL_S"] = bad
        proc = run_cli(["start", "--port", "0"], env)
        assert proc.returncode == 2 and "FA_BROKER_KEY_TTL_S" in proc.stderr, (bad, proc.stderr)
        assert not (tmp_path / "litellm.argv").exists(), "a proxy was spawned despite an invalid TTL"
