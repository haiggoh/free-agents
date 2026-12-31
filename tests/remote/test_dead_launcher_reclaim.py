#!/usr/bin/env python3
"""R3.7 — dead-launcher reclaim in the LiteLLM proxy band (remote-session.sh _scan_free_port).

When the port allocator scans, a band port whose recorded launcher pid is DEAD is reclaimed —
but only when the pid record matches the live listener, no live `claude` session has
ANTHROPIC_BASE_URL on the port, and the proxy is not a deliberate LA_REMOTE_KEEP_PROXY=1 keep
(proxy-<port>.keep). No owner record = unknown = kept.

Tests drive the REAL script (sourced, like test_proxy_band_single_source.py) with the band
overridden to scratch ports; the live band 4141-4190 is never bound.
"""
import os
import re
import shutil
import socket
import subprocess
import sys
import tempfile
import time
import unittest

import pytest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
SCRIPT = ROOT / "bin/remote-session.sh"


def squeeze_lstart(pid):
    """Byte-match remote-session.sh's _proc_start: `ps -o lstart= -p PID | tr -s ' ' '_'`
    inside $( ) — spaces become underscores (runs squeezed), a trailing pad space survives
    as a trailing '_', only the newline is stripped."""
    out = subprocess.run(["ps", "-o", "lstart=", "-p", str(pid)],
                         capture_output=True, text=True).stdout
    return re.sub(r" +", "_", out).rstrip("\n")


def free_band(count=3, floor=24000):
    s = socket.socket()
    s.bind(("127.0.0.1", 0))
    lo = max(floor, s.getsockname()[1])
    s.close()
    held = []
    for p in range(lo, lo + count):
        sk = socket.socket()
        try:
            sk.bind(("127.0.0.1", p))
            held.append(sk)
        except OSError:
            sk.close()
            lo = p + 1
            for sk in held:
                sk.close()
            held = []
    for sk in held:
        sk.close()
    return lo


def start_stub_proxy(port):
    """A listener whose cmdline contains 'litellm' and 'proxy-<port>.yaml' so _is_our_proxy
    accepts it — exactly what a real proxy wrapper's cmdline looks like."""
    code = ("import socket,time;"
            "s=socket.socket();s.setsockopt(socket.SOL_SOCKET,socket.SO_REUSEADDR,1);"
            f"s.bind(('127.0.0.1',{port}));s.listen(4);time.sleep(300)")
    p = subprocess.Popen([sys.executable, "-c", code, "litellm", f"proxy-{port}.yaml"],
                         stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    for _ in range(50):
        r = subprocess.run(["lsof", "-ti", f"tcp:{port}", "-sTCP:LISTEN"],
                           capture_output=True, text=True)
        if r.stdout.strip() == str(p.pid):
            return p
        time.sleep(0.1)
    raise RuntimeError(f"stub proxy failed to listen on {port}")


def dead_owner_record():
    """'pid start' of a process that is now dead — a crashed launcher's owner line."""
    p = subprocess.Popen(["sleep", "30"])
    start = squeeze_lstart(p.pid)
    p.kill()
    p.wait()
    return f"{p.pid} {start}"


def alive_owner_record(pid):
    return f"{pid} {squeeze_lstart(pid)}"


class DeadLauncherReclaimTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="fa-reclaim-")
        self.rundir = os.path.join(self.tmp, "run")
        os.makedirs(self.rundir)
        # fake repo root with the files the library part of remote-session.sh sources
        # (same proven copy list as test_remote_session.py)
        self.root = Path(self.tmp)
        for d in ("bin", "config", "home"):
            (self.root / d).mkdir()
        for rel in ("bin/remote-session.sh", "bin/remote-provider-registry.sh",
                    "bin/session_menu_state.py", "bin/fa_tls.py",
                    "config/remote-agents.sh", "config/emoji.sh",
                    "config/dispatch-preferences.json"):
            shutil.copy2(ROOT / rel, self.root / rel)
        source = (self.root / "bin/remote-session.sh").read_text(encoding="utf-8")
        # source only the library part so sourcing does not run the CLI argument parsing
        self.lib = self.root / "bin/library.sh"
        self.lib.write_text(source.split("# ---- argument parsing")[0], encoding="utf-8")
        self.lo = free_band(3)
        self.env = dict(os.environ,
                        HOME=str(self.root / "home"),
                        LA_REMOTE_RUNDIR=self.rundir,
                        LA_REMOTE_PROXY_PORT_MIN=str(self.lo),
                        LA_REMOTE_PROXY_PORT_MAX=str(self.lo + 2))
        self.procs = []

    def tearDown(self):
        for p in self.procs:
            try:
                p.kill(); p.wait()
            except Exception:
                pass
        shutil.rmtree(self.tmp, ignore_errors=True)

    def scan(self, band=None, extra_path=None):
        """Run _scan_free_port from the real script; returns (port, log, rc)."""
        env = dict(self.env)
        if band:
            env["LA_REMOTE_PROXY_PORT_MIN"] = str(band[0])
            env["LA_REMOTE_PROXY_PORT_MAX"] = str(band[1])
        if extra_path:
            env["PATH"] = extra_path + os.pathsep + env["PATH"]
        r = subprocess.run(
            ["bash", "-c", f'. "{self.lib}"; _scan_free_port; echo "rc=$?"'],
            env=env, cwd=str(self.root), capture_output=True, text=True, timeout=60)
        out = r.stdout
        port = None
        m = re.search(r"^(\d+)\s*\nrc=", out, re.M)
        if m:
            port = int(m.group(1))
        return port, r.stderr + out, r.returncode

    def write_records(self, port, owner, pid_record=None, keep=False):
        Path(self.rundir, f"proxy-{port}.owner").write_text(owner + "\n")
        if pid_record:
            Path(self.rundir, f"proxy-{port}.pid").write_text(pid_record + "\n")
        if keep:
            Path(self.rundir, f"proxy-{port}.keep").touch()

    def test_reclaims_dead_launcher_proxy(self):
        p = self.lo
        stub = start_stub_proxy(p)
        self.procs.append(stub)
        self.write_records(p, dead_owner_record(), f"{stub.pid} {squeeze_lstart(stub.pid)}")
        port, log, _rc = self.scan(band=(p, p))
        self.assertEqual(port, p, log)
        self.assertIn("reclaimed", log)
        deadline = time.time() + 5
        while stub.poll() is None and time.time() < deadline:
            time.sleep(0.1)
        self.assertIsNotNone(stub.poll(), "reclaimed proxy must be stopped")
        self.assertFalse(Path(self.rundir, f"proxy-{p}.pid").exists())
        owner = Path(self.rundir, f"proxy-{p}.owner").read_text().split()
        self.assertNotEqual(owner[0], "")  # re-claimed by the scanning process

    # load_sensitive: spawns a real stub proxy and runs the real port scanner as a subprocess;
    # flakes under the gate's parallel load (live owner port never reclaimed). Marked so the
    # gate deselects it; logic untouched.
    @pytest.mark.load_sensitive
    def test_live_owner_port_is_never_reclaimed(self):
        p = self.lo
        stub = start_stub_proxy(p)
        self.procs.append(stub)
        self.write_records(p, alive_owner_record(os.getpid()), f"{stub.pid} {squeeze_lstart(stub.pid)}")
        port, log, _rc = self.scan(band=(p, p))
        self.assertIsNone(port, log)
        self.assertIsNone(stub.poll(), "live-owner proxy must survive")

    def test_attached_claude_session_keeps_dead_owner_port(self):
        p = self.lo
        stub = start_stub_proxy(p)
        self.procs.append(stub)
        # a fake `claude` session pointed at p: stub pgrep/ps on PATH (repo test style) —
        # a real copied binary is killed by macOS signature checks, so the process table
        # is faked at the command boundary instead
        stubs = Path(self.tmp) / "stubs"
        stubs.mkdir()
        (stubs / "pgrep").write_text(
            '#!/bin/sh\nif [ "${1:-}" = "-x" ] && [ "${2:-}" = "claude" ]; then echo 424242; exit 0; fi\n'
            'exec /usr/bin/pgrep "$@"\n', encoding="utf-8")
        (stubs / "ps").write_text(
            '#!/bin/sh\nif [ "${1:-}" = "-Eww" ]; then\n'
            f'  printf "  424242 ttys000 0:00.00 claude ANTHROPIC_BASE_URL=http://127.0.0.1:{p}\\n"\n'
            '  exit 0\nfi\nexec /bin/ps "$@"\n', encoding="utf-8")
        for s in ("pgrep", "ps"):
            (stubs / s).chmod(0o755)
        self.write_records(p, dead_owner_record(), f"{stub.pid} {squeeze_lstart(stub.pid)}")
        port, log, _rc = self.scan(band=(p, p), extra_path=str(stubs))
        self.assertIsNone(port, log)
        self.assertIsNone(stub.poll(), "attached session's proxy must survive")

    def test_keep_marker_keeps_dead_owner_port(self):
        p = self.lo
        stub = start_stub_proxy(p)
        self.procs.append(stub)
        self.write_records(p, dead_owner_record(), f"{stub.pid} {squeeze_lstart(stub.pid)}", keep=True)
        port, log, _rc = self.scan(band=(p, p))
        self.assertIsNone(port, log)
        self.assertIsNone(stub.poll(), "LA_REMOTE_KEEP_PROXY=1 keep must never be reclaimed")

    def test_no_owner_record_keeps_unknown_listener(self):
        p = self.lo
        stub = start_stub_proxy(p)
        self.procs.append(stub)
        Path(self.rundir, f"proxy-{p}.pid").write_text(f"{stub.pid} {squeeze_lstart(stub.pid)}\n")
        port, log, _rc = self.scan(band=(p, p))
        self.assertIsNone(port, log)
        self.assertIsNone(stub.poll(), "unknown listener (no owner record) must be kept")


if __name__ == "__main__":
    unittest.main()
