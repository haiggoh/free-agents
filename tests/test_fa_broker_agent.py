#!/usr/bin/env python3
"""C5 tests: `fa-broker run` (the foreground supervisor) and the opt-in keep-alive LaunchAgent."""

from __future__ import annotations

import json
import os
import plistlib
import signal
import subprocess
import sys
import time
from pathlib import Path

from tests.test_fa_broker_cli import BROKER, base_env, proxy_stub, run_cli, stub

LABEL = "com.haiggoh.free-agents.broker"

_CTL = r'''
# stub launchctl: logs argv; `list` shows the label only after a successful bootstrap
d="$(dirname "$0")"
echo "$@" >> "$d/ctl.log"
case "$1" in
  list) [ -f "$d/loaded" ] && printf '123\t0\t%s\n' "com.haiggoh.free-agents.broker"; exit 0 ;;
  bootstrap) if [ -f "$d/ctl-fail" ]; then echo "Bootstrap failed: 5: Input/output error" >&2; exit 5; fi; touch "$d/loaded"; exit 0 ;;
  bootout) rm -f "$d/loaded"; exit 0 ;;
esac
exit 0
'''


def agent_env(tmp: Path) -> dict:
    env = base_env(tmp)
    (tmp / "LaunchAgents").mkdir(exist_ok=True)
    env["FA_BROKER_LAUNCHAGENTS_DIR"] = str(tmp / "LaunchAgents")
    env["FA_BROKER_LAUNCHCTL"] = str(stub(tmp, "launchctl", _CTL))
    return env


def ctl_log(tmp: Path) -> list:
    p = tmp / "ctl.log"
    return p.read_text().splitlines() if p.exists() else []


def spawn_run(env: dict, tmp: Path) -> subprocess.Popen:
    # a non-interactive shell starts background jobs with SIGINT ignored; the supervisor must see the default.
    # Output goes to files, never an undrained pipe.
    return subprocess.Popen([str(BROKER), "run", "--port", "0"], env=env, stdout=open(tmp / "run.out", "w"), stderr=open(tmp / "run.err", "w"),
                            preexec_fn=lambda: signal.signal(signal.SIGINT, signal.SIG_DFL))


def run_err(tmp: Path) -> str:
    return (tmp / "run.err").read_text()


def broker_pid(tmp: Path) -> int:
    deadline = time.time() + 20
    while time.time() < deadline:
        f = tmp / "state" / "state.json"
        if f.exists():
            st = json.loads(f.read_text())
            if st.get("ready"):
                return int(st["pid"])
        time.sleep(0.1)
    raise AssertionError("broker never became ready")


def alive(pid: int) -> bool:
    return subprocess.run(["ps", "-p", str(pid), "-o", "stat="], capture_output=True, text=True).stdout.strip() not in ("", "Z")


# ---------- install / uninstall ----------

def test_dry_run_writes_nothing_and_calls_no_launchctl(tmp_path):
    env = agent_env(tmp_path)
    proc = run_cli(["install-agent", "--dry-run"], env)
    assert proc.returncode == 0, proc.stderr
    assert "would write" in proc.stdout
    assert ctl_log(tmp_path) == []
    assert list((tmp_path / "LaunchAgents").iterdir()) == []
    assert not (tmp_path / "broker-runner.sh").exists()
    proc = run_cli(["uninstall-agent", "--dry-run"], env)
    assert proc.returncode == 0 and ctl_log(tmp_path) == []


def test_install_writes_a_keepalive_plist_and_a_versionless_runner_then_bootstraps(tmp_path):
    env = agent_env(tmp_path)
    proc = run_cli(["install-agent"], env)
    assert proc.returncode == 0, proc.stderr
    plist = tmp_path / "LaunchAgents" / f"{LABEL}.plist"
    data = plistlib.loads(plist.read_bytes())
    runner = tmp_path / "broker-runner.sh"  # beside the state dir: <state parent>/broker-runner.sh
    assert data["Label"] == LABEL
    assert data["KeepAlive"] == {"SuccessfulExit": False}  # restart on a crash, NOT after `fa-broker stop`
    assert data["RunAtLoad"] is True and data["ThrottleInterval"] >= 5
    assert data["ProgramArguments"] == ["/bin/bash", str(runner)]
    assert data["EnvironmentVariables"]["PATH"].split(":")[0].endswith(".local/bin")
    assert data["EnvironmentVariables"]["FA_BROKER_STATE_DIR"] == str(tmp_path / "state")
    text = plist.read_text(errors="ignore") + runner.read_text()
    assert "/haiggoh/free-agents/0." not in text and ".wt/" not in text  # no cache version, no checkout path
    assert os.access(runner, os.X_OK) and (runner.stat().st_mode & 0o777) == 0o755
    assert (plist.stat().st_mode & 0o777) == 0o644
    assert any(ln.startswith("bootstrap gui/") and str(plist) in ln for ln in ctl_log(tmp_path))
    assert "Keep-alive is ON" in proc.stdout


def test_a_second_install_does_not_bootstrap_again(tmp_path):
    env = agent_env(tmp_path)
    assert run_cli(["install-agent"], env).returncode == 0
    assert run_cli(["install-agent"], env).returncode == 0
    assert sum(ln.startswith("bootstrap") for ln in ctl_log(tmp_path)) == 1


def test_a_failed_bootstrap_is_loud_and_exit_2(tmp_path):
    env = agent_env(tmp_path)
    (tmp_path / "ctl-fail").write_text("")
    proc = run_cli(["install-agent"], env)
    assert proc.returncode == 2
    assert "bootstrap failed" in proc.stderr and "Traceback" not in proc.stderr
    assert run_cli(["agent-status"], env).stdout.count('"loaded": false') == 1


def test_uninstall_boots_out_and_removes_both_files_and_is_idempotent(tmp_path):
    env = agent_env(tmp_path)
    assert run_cli(["install-agent"], env).returncode == 0
    proc = run_cli(["uninstall-agent"], env)
    assert proc.returncode == 0, proc.stderr
    assert any(ln.startswith("bootout") and LABEL in ln for ln in ctl_log(tmp_path))
    assert not (tmp_path / "LaunchAgents" / f"{LABEL}.plist").exists() and not (tmp_path / "broker-runner.sh").exists()
    again = run_cli(["uninstall-agent"], env)
    assert again.returncode == 0 and "already absent" in again.stdout


def test_status_reports_installed_and_loaded(tmp_path):
    env = agent_env(tmp_path)
    before = json.loads(run_cli(["agent-status"], env).stdout)
    assert before["installed"] is False and before["loaded"] is False
    run_cli(["install-agent"], env)
    after = json.loads(run_cli(["agent-status"], env).stdout)
    assert after["installed"] is True and after["loaded"] is True


def test_bad_overrides_abort_naming_the_variable(tmp_path):
    env = agent_env(tmp_path)
    env["FA_BROKER_LAUNCHAGENTS_DIR"] = str(tmp_path / "does-not-exist")
    proc = run_cli(["install-agent"], env)
    assert proc.returncode == 2 and "FA_BROKER_LAUNCHAGENTS_DIR" in proc.stderr
    env = agent_env(tmp_path)
    env["FA_BROKER_LAUNCHCTL"] = str(tmp_path / "no-such-launchctl")
    proc = run_cli(["install-agent"], env)
    assert proc.returncode == 2 and "FA_BROKER_LAUNCHCTL" in proc.stderr
    assert not (tmp_path / "broker-runner.sh").exists()


def test_help_documents_the_agent_commands_and_variables():
    proc = run_cli(["--help"], dict(os.environ))
    for word in ("run", "install-agent", "uninstall-agent", "agent-status", "FA_BROKER_LAUNCHAGENTS_DIR", "FA_BROKER_LAUNCHCTL"):
        assert word in proc.stdout, word
    standalone = subprocess.run(["python3", str(BROKER.parent / "fa_broker_agent.py"), "--help"], capture_output=True, text=True)
    assert standalone.returncode == 0 and "keep-alive" in standalone.stdout
    bad = subprocess.run(["python3", str(BROKER.parent / "fa_broker_agent.py"), "--nope"], capture_output=True, text=True)
    assert bad.returncode == 2


def test_the_runner_resolves_the_newest_version_numerically(tmp_path):
    """sort -V, not a lexical sort: 0.10.0 must beat 0.9.0."""
    env = agent_env(tmp_path)
    assert run_cli(["install-agent"], env).returncode == 0
    cache = tmp_path / "plugins" / "haiggoh" / "free-agents"
    for ver in ("0.9.0", "0.10.0", "0.2.0"):
        b = cache / ver / "bin"
        b.mkdir(parents=True)
        (b / "free-agents-resolve.sh").write_text(f'#!/usr/bin/env bash\necho "{cache / ver}"\n')
        (b / "fa_broker.py").write_text(f'import sys\nprint("RAN {ver}", sys.argv[1:])\n')
    renv = {"PATH": os.environ["PATH"], "HOME": str(tmp_path), "CLAUDE_PLUGIN_ROOT": str(tmp_path / "plugins")}
    out = subprocess.run(["/bin/bash", str(tmp_path / "broker-runner.sh")], env=renv, capture_output=True, text=True)
    assert out.returncode == 0, out.stderr
    assert "RAN 0.10.0 ['run']" in out.stdout
    empty = {"PATH": os.environ["PATH"], "HOME": str(tmp_path), "CLAUDE_PLUGIN_ROOT": str(tmp_path / "nowhere")}
    out = subprocess.run(["/bin/bash", str(tmp_path / "broker-runner.sh")], env=empty, capture_output=True, text=True)
    assert out.returncode == 1 and "no free-agents install found" in out.stderr


# ---------- run: the foreground supervisor ----------

def test_run_stays_up_while_the_broker_lives_and_exits_0_after_fa_broker_stop(tmp_path):
    env = base_env(tmp_path)
    sup = spawn_run(env, tmp_path)
    try:
        pid = broker_pid(tmp_path)
        time.sleep(1.2)
        assert sup.poll() is None, "run exited while its broker was alive"
        assert run_cli(["stop"], env).returncode == 0
        assert sup.wait(timeout=15) == 0, "an intentional stop must not make launchd restart the broker"
        assert not alive(pid)
    finally:
        if sup.poll() is None:
            sup.kill()


def test_run_exits_1_when_the_broker_dies_on_its_own_so_launchd_restarts_it(tmp_path):
    env = base_env(tmp_path)
    sup = spawn_run(env, tmp_path)
    try:
        pid = broker_pid(tmp_path)
        os.kill(pid, signal.SIGKILL)
        assert sup.wait(timeout=15) == 1
        assert "broker-died" in run_err(tmp_path)
    finally:
        if sup.poll() is None:
            sup.kill()


def test_run_on_sigterm_takes_its_broker_down_and_exits_0(tmp_path):
    env = base_env(tmp_path)
    sup = spawn_run(env, tmp_path)
    try:
        pid = broker_pid(tmp_path)
        sup.send_signal(signal.SIGTERM)
        assert sup.wait(timeout=15) == 0
        assert not alive(pid)
        assert not (tmp_path / "state" / "state.json").exists()
    finally:
        if sup.poll() is None:
            sup.kill()


def test_run_adopts_a_broker_that_is_already_running_instead_of_failing(tmp_path):
    env = base_env(tmp_path)
    assert run_cli(["start", "--port", "0"], env).returncode == 0
    pid = broker_pid(tmp_path)
    sup = spawn_run(env, tmp_path)
    try:
        time.sleep(1.5)
        assert sup.poll() is None, run_err(tmp_path)
        assert broker_pid(tmp_path) == pid, "run started a second broker instead of adopting"
        assert run_cli(["stop"], env).returncode == 0
        assert sup.wait(timeout=15) == 0
    finally:
        if sup.poll() is None:
            sup.kill()
        run_cli(["stop"], env)


def test_run_propagates_a_failed_start(tmp_path):
    env = base_env(tmp_path)
    for port in ("4141",):
        proc = subprocess.run([str(BROKER), "run", "--port", port], env=env, capture_output=True, text=True, timeout=60)
        assert proc.returncode != 0 and "band" in proc.stderr


def test_install_creates_the_log_directory_launchd_will_not_create(tmp_path):
    env = agent_env(tmp_path)
    assert not (tmp_path / "state").exists()
    assert run_cli(["install-agent"], env).returncode == 0
    log_dir = Path(plistlib.loads((tmp_path / "LaunchAgents" / f"{LABEL}.plist").read_bytes())["StandardOutPath"]).parent
    assert log_dir.is_dir(), "launchd fails the job (status 78) when the directory of StandardOutPath is missing"


def test_sigterm_while_the_broker_is_still_starting_leaves_no_orphan(tmp_path):
    env = base_env(tmp_path)
    env["FA_BROKER_LITELLM_CMD"] = str(proxy_stub(tmp_path, "hangs"))  # alive, never ready
    env["FA_BROKER_READY_S"] = "60"
    sup = spawn_run(env, tmp_path)
    try:
        state = tmp_path / "state" / "state.json"
        deadline = time.time() + 20
        while not state.exists() and time.time() < deadline:
            time.sleep(0.1)
        pid = int(json.loads(state.read_text())["pid"])
        assert alive(pid)
        sup.send_signal(signal.SIGTERM)
        assert sup.wait(timeout=15) != 0
        assert not alive(pid), "the broker spawned by an interrupted run was left running"
        assert not state.exists()
    finally:
        if sup.poll() is None:
            sup.kill()


_GAP_SCRIPT = r'''
import argparse, os, signal, subprocess, sys, time
sys.path.insert(0, BIN)
import fa_broker
child = subprocess.Popen(["sleep", "300"])
def fake_start(args):  # the broker "came up": a ready record for a live process
    sd = fa_broker.state_dir(); sd.mkdir(parents=True, exist_ok=True)
    fa_broker.write_state(sd / "state.json", {"pid": child.pid, "port": 1, "proc_start": fa_broker.proc_start(child.pid),
        "key_file": "x", "started_at": time.time(), "strict_free": False, "warnings": [], "ready": True})
    return 0
fa_broker.cmd_start = fake_start
real, calls = fa_broker._live_broker, [0]
def spy(state_file):
    calls[0] += 1
    if calls[0] == 2:  # after start succeeded, before the supervise loop: the window a SIGTERM used to orphan the broker in
        os.kill(os.getpid(), signal.SIGTERM)
    return real(state_file)
fa_broker._live_broker = spy
try:
    rc = fa_broker.cmd_run(argparse.Namespace())
except KeyboardInterrupt:
    rc = "KeyboardInterrupt"
time.sleep(0.3)
try:
    os.kill(child.pid, 0); dead = False
except ProcessLookupError:
    dead = True
print(f"rc={rc} broker_dead={dead}")
child.kill()
'''


def test_sigterm_in_the_gap_between_start_and_supervise_takes_the_broker_down(tmp_path):
    env = dict(os.environ, FA_BROKER_STATE_DIR=str(tmp_path / "state"))
    script = _GAP_SCRIPT.replace("BIN", repr(str(BROKER.parent)))
    out = subprocess.run([sys.executable, "-c", script], env=env, capture_output=True, text=True, timeout=60)
    assert out.stdout.strip().splitlines()[-1] == "rc=0 broker_dead=True", (out.stdout, out.stderr[-400:])
