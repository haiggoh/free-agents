#!/usr/bin/env python3
"""End-to-end tests for bin/fa-broker-restart.sh.

Everything here runs the REAL script, by path, in a subprocess, against fakes:

  * a fake `launchctl` and a fake `fa-broker` first on PATH. Both append their argv to
    a call log. `launchctl print` exits 0 when the test says the agent is loaded and
    113 otherwise; `kickstart` and `fa-broker start` flip the health version to the
    version the test expects, which is what lets the readiness wait succeed.
  * a scratch FA_BROKER_STATE_DIR holding state.json {"port": N} (plus a broker key
    that must never show up in output).
  * a scratch http.server on 127.0.0.1:0 serving GET /health as
    {"status": ..., "inflight": ..., "version": ...}, which each test drives.

No test talks to a real broker, launchd, or a fixed port. Plan 2026-12-28-broker-auto-setup-and-restart, Task 2
(first draft by a free dispatch, nvidia-qwen4-35b; reviewed and extended in session abb6d931).
"""

import json
import os
import sys
import stat
import subprocess
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SCRIPT = os.path.join(REPO, "bin", "fa-broker-restart.sh")

OLD_VERSION = "1.2.3"
NEW_VERSION = "9.9.9"
BROKER_KEY = "super-secret-broker-key"
AGENT_TARGET = "gui/{uid}/com.haiggoh.free-agents.broker".format(uid=os.getuid())

FAKE_LAUNCHCTL = """#!/bin/sh
printf 'launchctl %s\\n' "$*" >> "$FA_TEST_CALL_LOG"
if [ "$1" = "print" ]; then
    if [ -e "$FA_TEST_AGENT_LOADED" ]; then
        exit 0
    fi
    exit 113
fi
if [ "$1" = "kickstart" ]; then
    if [ -n "${FA_TEST_NEW_VERSION:-}" ] && [ -n "${FA_HEALTH_VERSION_FILE:-}" ]; then
        printf '%s' "$FA_TEST_NEW_VERSION" > "$FA_HEALTH_VERSION_FILE"
    fi
fi
exit 0
"""

FAKE_FA_BROKER = """#!/bin/sh
printf 'fa-broker %s\\n' "$*" >> "$FA_TEST_CALL_LOG"
if [ "$1" = "start" ]; then
    if [ -n "${FA_TEST_NEW_VERSION:-}" ] && [ -n "${FA_HEALTH_VERSION_FILE:-}" ]; then
        printf '%s' "$FA_TEST_NEW_VERSION" > "$FA_HEALTH_VERSION_FILE"
    fi
fi
exit 0
"""


class HealthHandler(BaseHTTPRequestHandler):
    def log_message(self, fmt, *args):  # keep the test output readable
        pass

    def do_GET(self):
        if self.path.split("?", 1)[0] != "/health":
            self.send_error(404)
            return
        body = self.server.payload().encode("utf-8")
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)


class HealthServer(ThreadingHTTPServer):
    daemon_threads = True
    allow_reuse_address = True

    def __init__(self):
        super().__init__(("127.0.0.1", 0), HealthHandler)
        self._lock = threading.Lock()
        self.status = "ok"
        self.inflight = 0
        self.version = OLD_VERSION
        self.version_file = None

    @property
    def port(self):
        return self.server_address[1]

    def payload(self):
        with self._lock:
            status = self.status
            inflight = self.inflight
        version = self.version
        if self.version_file:
            try:
                with open(self.version_file, "r", encoding="utf-8") as fh:
                    on_disk = fh.read().strip()
                if on_disk:
                    version = on_disk
            except OSError:
                pass
        body = {"status": status, "version": version}
        if inflight is not None:  # None = a broker from before /health carried a count
            body["inflight"] = inflight
        return json.dumps(body)


def _executable(path, text):
    path.write_text(text, encoding="utf-8")
    mode = path.stat().st_mode
    path.chmod(mode | stat.S_IXUSR | stat.S_IXGRP | stat.S_IXOTH)


class Broker:
    """Everything one test needs: the fake PATH, the scratch state, the health server."""

    def __init__(self, tmp_path):
        self.home = tmp_path / "home"
        self.home.mkdir()
        self.fake_bin = tmp_path / "fakebin"
        self.fake_bin.mkdir()
        self.state_dir = tmp_path / "state"
        self.state_dir.mkdir()
        self.state_file = self.state_dir / "state.json"
        self.call_log = tmp_path / "calls.log"
        self.loaded_marker = tmp_path / "agent-loaded"
        self.version_file = tmp_path / "health-version"
        self.version_file.write_text(OLD_VERSION, encoding="utf-8")

        self.launchctl = self.fake_bin / "launchctl"
        _executable(self.launchctl, FAKE_LAUNCHCTL)
        self.fa_broker = self.fake_bin / "fa-broker"
        _executable(self.fa_broker, FAKE_FA_BROKER)

        self.server = HealthServer()
        self.server.version_file = str(self.version_file)
        self.thread = threading.Thread(
            target=self.server.serve_forever, kwargs={"poll_interval": 0.05}
        )
        self.thread.daemon = True
        self.thread.start()

        self.write_state()
        self.env = {
            "PATH": str(self.fake_bin) + os.pathsep + "/usr/bin:/bin:/usr/sbin:/sbin",
            "HOME": str(self.home),
            "FA_BROKER_STATE_DIR": str(self.state_dir),
            "FA_BROKER_RESTART_VERSION": NEW_VERSION,
            "FA_BROKER_RESTART_POLL_S": "0.2",
            "FA_BROKER_RESTART_READY_S": "10",
            "FA_TEST_CALL_LOG": str(self.call_log),
            "FA_TEST_AGENT_LOADED": str(self.loaded_marker),
            "FA_TEST_NEW_VERSION": NEW_VERSION,
            "FA_HEALTH_VERSION_FILE": str(self.version_file),
            # the documented test seam for the not-loaded fallback
            "FA_BROKER_BIN": str(self.fa_broker),
        }

    def write_state(self):
        self.state_file.write_text(
            json.dumps({"port": self.server.port, "key": BROKER_KEY, "pid": 4242}),
            encoding="utf-8",
        )

    # --- controls the test drives ------------------------------------------
    def set_version(self, version):
        self.version_file.write_text(version, encoding="utf-8")

    def version(self):
        return self.version_file.read_text(encoding="utf-8").strip()

    def set_inflight(self, n):
        with self.server._lock:
            self.server.inflight = n

    def set_loaded(self, loaded):
        if loaded:
            self.loaded_marker.write_text("loaded\n", encoding="utf-8")
        elif self.loaded_marker.exists():
            self.loaded_marker.unlink()

    def calls(self):
        if not self.call_log.exists():
            return []
        text = self.call_log.read_text(encoding="utf-8")
        return [line for line in text.splitlines() if line.strip()]

    def kickstarts(self):
        return [line for line in self.calls() if " kickstart " in line]

    # --- the real script ----------------------------------------------------
    def run(self, *args, extra_env=None, path=None):
        env = dict(self.env)
        if path is not None:
            env["PATH"] = path
        if extra_env:
            env.update(extra_env)
        return subprocess.run(
            [SCRIPT] + list(args),
            env=env,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            universal_newlines=True,
            timeout=60,
        )

    def stop(self):
        self.server.shutdown()
        self.server.server_close()
        self.thread.join(timeout=5)


@pytest.fixture
def broker(tmp_path):
    b = Broker(tmp_path)
    b.set_version(OLD_VERSION)
    b.set_loaded(True)
    try:
        yield b
    finally:
        b.stop()


def test_script_exists_and_is_executable():
    assert os.path.isfile(SCRIPT), SCRIPT


def test_help_exits_zero_and_changes_nothing(broker):
    broker.set_version(OLD_VERSION)
    before_state = broker.state_file.read_text(encoding="utf-8")
    res = broker.run("--help")
    assert res.returncode == 0, res.stderr
    assert "--if-stale" in res.stdout
    assert "--wait-idle" in res.stdout
    assert res.stderr == ""
    assert broker.calls() == []
    assert broker.version() == OLD_VERSION
    assert broker.state_file.read_text(encoding="utf-8") == before_state


def test_help_works_under_the_launchd_path(broker):
    res = broker.run("--help", path="/usr/bin:/bin")
    assert res.returncode == 0, res.stderr
    assert "fa-broker-restart.sh" in res.stdout
    assert broker.calls() == []
    assert broker.version() == OLD_VERSION


def test_unknown_flag_exits_2_with_usage_on_stderr(broker):
    res = broker.run("--frobnicate")
    assert res.returncode == 2
    assert "unknown argument" in res.stderr
    assert "Usage:" in res.stderr
    assert broker.calls() == []
    assert broker.version() == OLD_VERSION


def test_bad_wait_idle_is_a_usage_error(broker):
    res = broker.run("--wait-idle", "soon")
    assert res.returncode == 2
    assert "--wait-idle" in res.stderr
    assert broker.calls() == []


def test_if_stale_with_equal_versions_does_nothing(broker):
    broker.set_version(NEW_VERSION)  # == FA_BROKER_RESTART_VERSION
    res = broker.run("--if-stale")
    assert res.returncode == 0, res.stderr
    assert broker.calls() == []          # not even launchctl print
    assert broker.version() == NEW_VERSION


def test_stale_and_idle_kickstarts_the_agent_once(broker):
    broker.set_version(OLD_VERSION)
    broker.set_inflight(0)
    res = broker.run()  # no arguments: the double-click case
    assert res.returncode == 0, res.stdout + res.stderr
    kicks = broker.kickstarts()
    assert len(kicks) == 1, broker.calls()
    assert kicks[0] == "launchctl kickstart -k {}".format(AGENT_TARGET)
    assert broker.calls()[0] == "launchctl print {}".format(AGENT_TARGET)
    assert broker.version() == NEW_VERSION
    assert BROKER_KEY not in res.stdout
    assert BROKER_KEY not in res.stderr


def test_stale_and_busy_keeps_waiting_then_exit_3_without_restart(broker):
    broker.set_version(OLD_VERSION)
    broker.set_inflight(3)
    started = time.time()
    res = broker.run("--if-stale", "--wait-idle", "2")
    elapsed = time.time() - started
    assert res.returncode == 3, res.stdout + res.stderr
    assert elapsed >= 0.9  # the deadline is whole seconds (date +%s): --wait-idle 2 waits between 1 and 2 s
    # NO restart call of any kind (read-only probes — launchctl print, lsof — may run)
    assert [c for c in broker.calls() if " kickstart " in c or c.startswith("fa-broker ")] == [], broker.calls()
    assert broker.version() == OLD_VERSION
    assert broker.server.inflight == 3


def test_agent_not_loaded_falls_back_to_stop_then_start(broker):
    broker.set_version(OLD_VERSION)
    broker.set_inflight(0)
    broker.set_loaded(False)             # launchctl print now exits 113
    res = broker.run()
    assert res.returncode == 0, res.stdout + res.stderr
    calls = broker.calls()
    assert calls[0] == "launchctl print {}".format(AGENT_TARGET)
    assert "fa-broker stop" in calls
    assert "fa-broker start" in calls
    assert calls.index("fa-broker stop") < calls.index("fa-broker start")
    assert broker.kickstarts() == []
    assert broker.version() == NEW_VERSION


def test_dry_run_calls_nothing(broker):
    broker.set_version(OLD_VERSION)
    broker.set_inflight(0)
    res = broker.run("--dry-run")
    assert res.returncode == 0, res.stdout + res.stderr
    assert "dry run" in res.stdout.lower()
    assert broker.calls() == []
    assert broker.version() == OLD_VERSION
    assert BROKER_KEY not in res.stdout + res.stderr


def test_dry_run_with_if_stale_and_matching_version_is_a_noop(broker):
    broker.set_version(NEW_VERSION)
    res = broker.run("--dry-run", "--if-stale")
    assert res.returncode == 0, res.stdout + res.stderr
    assert broker.calls() == []


def test_no_broker_state_is_a_noop(broker):
    broker.state_file.unlink()
    res = broker.run()
    assert res.returncode == 0, res.stdout + res.stderr
    assert broker.calls() == []
    assert broker.version() == OLD_VERSION


def test_script_text_never_kills_by_name_or_port():
    with open(SCRIPT, "r", encoding="utf-8") as fh:
        text = fh.read()
    lowered = text.lower()
    assert "pkill" not in lowered
    assert "killall" not in lowered
    assert "kill -9" not in lowered
    assert "kill -term" not in lowered
    # lsof only LISTS the broker's own connections (the pre-count idle check); its output never reaches a kill
    for line in lowered.splitlines():
        if "lsof" in line:
            assert "kill" not in line and "xargs" not in line, line
    assert "set -u" in text


def test_script_is_executable_for_double_click_and_path():
    assert os.stat(SCRIPT).st_mode & 0o777 == 0o755


# --- a broker from before 0.105.42: /health has no "inflight", so idle = no open connection ---------------

FAKE_LSOF = """#!/bin/sh
printf 'lsof %s\\n' "$*" >> "$FA_TEST_CALL_LOG"
if [ -s "$FA_TEST_LSOF_OUT" ]; then cat "$FA_TEST_LSOF_OUT"; exit 0; fi
exit 1
"""


def _old_broker(broker, tmp_path, open_lines):
    broker.server.inflight = None
    out = tmp_path / "lsof.out"
    out.write_text("".join(open_lines), encoding="utf-8")
    lsof = tmp_path / "fake-lsof"
    _executable(lsof, FAKE_LSOF)
    return {"FA_BROKER_RESTART_LSOF": str(lsof), "FA_TEST_LSOF_OUT": str(out)}


def test_an_old_broker_with_no_open_request_is_restarted(broker, tmp_path):
    extra = _old_broker(broker, tmp_path, [])
    res = broker.run("--if-stale", "--wait-idle", "5", extra_env=extra)
    assert res.returncode == 0, res.stdout + res.stderr
    assert len(broker.kickstarts()) == 1, broker.calls()
    assert broker.version() == NEW_VERSION


def test_an_old_broker_mid_request_is_never_cut(broker, tmp_path):
    p = broker.server.port
    head = "COMMAND PID USER FD TYPE DEVICE SIZE/OFF NODE NAME\n"
    server_side = "Python 1 u 5u IPv4 0x1 0t0 TCP 127.0.0.1:{p}->127.0.0.1:50000 (ESTABLISHED)\n".format(p=p)
    client_side = "Claude 2 u 9u IPv4 0x2 0t0 TCP 127.0.0.1:50000->127.0.0.1:{p} (ESTABLISHED)\n".format(p=p)
    extra = _old_broker(broker, tmp_path, [head, server_side, client_side])
    res = broker.run("--if-stale", "--wait-idle", "2", extra_env=extra)
    assert res.returncode == 3, res.stdout + res.stderr
    assert [c for c in broker.calls() if " kickstart " in c or c.startswith("fa-broker ")] == [], broker.calls()


def test_only_a_client_side_socket_does_not_count_as_busy(broker, tmp_path):
    p = broker.server.port
    head = "COMMAND PID USER FD TYPE DEVICE SIZE/OFF NODE NAME\n"
    client_side = "Claude 2 u 9u IPv4 0x2 0t0 TCP 127.0.0.1:50000->127.0.0.1:{p} (ESTABLISHED)\n".format(p=p)
    extra = _old_broker(broker, tmp_path, [head, client_side])
    res = broker.run("--if-stale", "--wait-idle", "5", extra_env=extra)
    assert res.returncode == 0, res.stdout + res.stderr
    assert len(broker.kickstarts()) == 1


# --- the spawn seam: the exact argv fa_broker_auto builds, fed to the real script --------------------------

def test_the_session_hook_argv_restarts_an_older_broker(broker, tmp_path, monkeypatch):
    sys.path.insert(0, os.path.join(REPO, "bin"))
    import fa_broker_agent as ag
    import fa_broker_auto as fa

    lib = tmp_path / "configLibrary"
    lib.mkdir()
    (lib / "_meta.json").write_text(json.dumps({"appliedId": "d", "entries": [{"id": "d", "name": "Default"}]}))
    monkeypatch.setenv("FA_BROKER_AUTO", "1")
    monkeypatch.setenv("FA_BROKER_CONFIG_LIBRARY", str(lib))
    monkeypatch.setenv("FA_BROKER_STATE_DIR", str(broker.state_dir))
    monkeypatch.setenv("HOME", str(broker.home))
    monkeypatch.setattr(fa, "_paid_default_usable", lambda: True)
    ag.plist_path().parent.mkdir(parents=True, exist_ok=True)
    ag.plist_path().write_text("<plist/>")
    ag.runner_path().parent.mkdir(parents=True, exist_ok=True)
    ag.runner_path().write_text(ag.RUNNER_TEMPLATE)
    (broker.state_dir / "profile.json").write_text('{"id": "b", "key_sha": "x"}')
    (broker.state_dir / "runtime.json").write_text(json.dumps({"version": OLD_VERSION}))

    calls = []
    fa.check(spawn=lambda argv, log: calls.append(list(argv)), now=1000.0)
    restart = [c for c in calls if any(a.endswith("fa-broker-restart.sh") for a in c)]
    assert len(restart) == 1, calls

    res = subprocess.run(restart[0], env=broker.env, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                         universal_newlines=True, timeout=60)
    assert res.returncode == 0, res.stdout + res.stderr
    assert len(broker.kickstarts()) == 1, broker.calls()
    assert broker.version() == NEW_VERSION


def test_a_broker_that_comes_back_on_the_old_version_is_a_failed_restart(broker):
    broker.set_version(OLD_VERSION)
    broker.set_inflight(0)
    # kickstart is called, but the broker never reports the installed version (e.g. the runner resolved an old copy)
    res = broker.run(extra_env={"FA_TEST_NEW_VERSION": "", "FA_BROKER_RESTART_READY_S": "2"})
    assert res.returncode == 1, res.stdout + res.stderr
    assert len(broker.kickstarts()) == 1
    assert "did not report " + NEW_VERSION in res.stderr



# --- M2 review (GLM 5.3, 2026-12-28) -------------------------------------------------------------------------

def test_an_invalid_override_aborts_naming_it(broker):
    for var in ("FA_BROKER_RESTART_WAIT_IDLE", "FA_BROKER_RESTART_POLL_S", "FA_BROKER_RESTART_READY_S"):
        res = broker.run(extra_env={var: "600s"})
        assert res.returncode == 2 and var in res.stderr, (var, res.stderr)
    assert broker.calls() == []


def test_no_installed_version_means_no_restart(broker, tmp_path):
    empty = tmp_path / "empty-cache"
    empty.mkdir()
    env = {"FA_BROKER_RESTART_VERSION": "", "FA_BROKER_RESTART_CACHE": str(empty)}
    res = broker.run(extra_env=env)
    assert res.returncode == 1, res.stdout + res.stderr
    assert broker.kickstarts() == [] and broker.calls() == []


def test_the_installed_version_is_the_newest_cache_dir_by_version_order(broker, tmp_path):
    # the real resolution (no override) with macOS's own /usr/bin/sort: 0.105.10 is newer than 0.105.9
    cache = tmp_path / "cache"
    for v in ("0.105.9", "0.105.10"):
        d = cache / "haiggoh" / "free-agents" / v
        d.mkdir(parents=True)
        (d / "VERSION").write_text(v + "\n")
    env = {"FA_BROKER_RESTART_VERSION": "", "FA_BROKER_RESTART_CACHE": str(cache / "haiggoh" / "free-agents"),
           "FA_TEST_NEW_VERSION": "0.105.10",
           "PATH": str(broker.fake_bin) + ":/usr/bin:/bin"}
    res = broker.run("--if-stale", extra_env=env)
    assert res.returncode == 0, res.stdout + res.stderr
    assert len(broker.kickstarts()) == 1 and broker.version() == "0.105.10"


def test_dry_run_on_a_busy_broker_prints_the_plan_without_waiting(broker):
    # Two-sided margin: a dry run that WAITED would sit out the 120 s idle wait (past run()'s 60 s timeout),
    # while a correct one returns in well under 1 s; a 5 s bound failed at 7.8 s under the parallel gate's load.
    broker.set_inflight(2)
    started = time.time()
    res = broker.run("--dry-run", extra_env={"FA_BROKER_RESTART_WAIT_IDLE": "120"})
    assert res.returncode == 0 and "would wait" in res.stdout, res.stdout + res.stderr
    assert time.time() - started < 30 and broker.calls() == []



# --- live dogfood 2026-12-29: spawned from a hook, CLAUDE_PLUGIN_ROOT is the PLUGIN dir, not the cache root -----

def test_a_hook_spawn_resolves_the_real_cache_whatever_claude_plugin_root_says(broker):
    # exactly the hook's environment: CLAUDE_PLUGIN_ROOT = <cache>/haiggoh/free-agents/<version> (the 0.105.44
    # script appended haiggoh/free-agents to it, found nothing and refused); the versions live under $HOME
    plugins = broker.home / ".claude" / "plugins" / "cache" / "haiggoh" / "free-agents"
    for v in ("0.105.9", "0.105.10"):
        (plugins / v).mkdir(parents=True)
        (plugins / v / "VERSION").write_text(v + "\n")
    env = {"FA_BROKER_RESTART_VERSION": "", "CLAUDE_PLUGIN_ROOT": str(plugins / "0.105.10"), "FA_TEST_NEW_VERSION": "0.105.10"}
    res = broker.run("--if-stale", extra_env=env)
    assert res.returncode == 0, res.stdout + res.stderr
    assert len(broker.kickstarts()) == 1 and broker.version() == "0.105.10"


def test_an_invalid_cache_override_aborts_naming_it(broker, tmp_path):
    res = broker.run(extra_env={"FA_BROKER_RESTART_VERSION": "", "FA_BROKER_RESTART_CACHE": str(tmp_path / "no-such-dir")})
    assert res.returncode == 2 and "FA_BROKER_RESTART_CACHE" in res.stderr, res.stderr
    assert broker.calls() == []
