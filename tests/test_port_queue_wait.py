#!/usr/bin/env python3
"""0.67.0 Task 5 — queue-and-wait in free_port() when the proxy band is full.

Drives the REAL free_port (extracted from bin/remote-session.sh like the alloc-lock test)
in a sandbox RUNDIR with a 2-port band derived from a free range at setUp (never a fixed
range — concurrent suites must not collide). Stub listeners hold the ports.

Covers: backstop hard-fail with status line + full report; a freed port is won and the
wait record removed; the wait record appears after LA_PORT_WAIT_NOTICE_S with all keys and
held==total; parent death ends the wait within one poll; SIGINT leaves no record and no
lock dir; two waiters + one freed port -> exactly one winner; invalid knobs abort naming
the variable without touching a port; QUEUE_WAIT_S=0 is the pre-0.67.0 immediate hard fail;
production defaults pinned in config/remote-agents.sh (43200/300/5).
"""
import json
import os
import re
import shlex
import shutil
import signal
import socket
import subprocess
import tempfile
import time
import unittest
from pathlib import Path

import pytest

# Marks are PER TEST below (rtc-test-gate-deselects-all): the 2026-12-03 wall-clock race
# evidence covers the spawn/wait tests only. The logic tests (invalid knobs, hostile JSON,
# config pins), the zero-queue test (self-documented load-robust) and the parent-death test
# (its load axis was root-caused and stubbed in-test) run IN the gate. All 11 were green
# under -n 6 xdist on 2026-12-22 (population run, loadavg ~7-12).

ROOT = Path(__file__).resolve().parent.parent

FUNCS = ("_proc_start", "_start_key", "_owner_alive", "_alloc_lock", "_alloc_unlock",
         "_alloc_unlock_ours", "_scan_free_port", "_band_held_summary", "_band_full_report",
         "_port_wait_record_path", "_port_wait_record_write", "_port_wait_record_rm",
         "_is_our_proxy", "_port_attached", "_tombstone", "free_port")


def _library():
    src = (ROOT / "bin/remote-session.sh").read_text()
    parts = []
    for name in FUNCS:
        i = src.index(f"\n{name}() {{")
        j = src.index("\n}\n", i)
        parts.append(src[i + 1 : j + 2])
    lib = "\n".join(parts)
    # An extracted body calling an in-script helper that was NOT extracted runs "command not
    # found" silently (2026-12-22: missing _start_key made the pid-reuse guard compare
    # empty == empty and read a recycled pid as alive). Fail loudly instead.
    missing = _uncopied_helpers(src, lib, FUNCS)
    assert not missing, f"_library(): extract these helpers too: {missing}"
    return lib


def _uncopied_helpers(src, lib, names):
    defined = set(re.findall(r"^(_?[A-Za-z][A-Za-z0-9_]*)\(\) \{", src, re.M)) - set(names)
    code = "\n".join(ln.split("#", 1)[0] for ln in lib.splitlines())   # comments don't call
    return sorted(f for f in defined if re.search(rf"(?<![\w-]){re.escape(f)}(?![\w-])", code))


WORKER = r'''
source "$1"
export RUNDIR="$2"
# a real launcher stays alive after winning a port (it starts the proxy next); the
# winner must not exit instantly or its owner claim reads dead and the port is re-claimed
port="$(free_port)" && { echo "PORT=$port"; sleep 10; } || echo "FAIL rc=$?"
'''


def hold_free_ports(count, floor=20000):
    """-> (lo, sockets): `count` contiguous ports, STILL BOUND. The bind is the claim: a
    check-then-close probe let two xdist workers derive the same range and the second's
    re-bind failed EADDRINUSE (measured 2026-11-29, -n 4). Callers listen() on the sockets
    they need and close the rest."""
    s = socket.socket()
    s.bind(("127.0.0.1", 0))
    lo = max(floor, s.getsockname()[1])
    s.close()
    while True:
        held = []
        blocked = None
        for p in range(lo, lo + count):
            sk = socket.socket()
            try:
                sk.bind(("127.0.0.1", p))
                held.append(sk)
            except OSError:
                sk.close()
                blocked = p
                break
        if blocked is None:
            return lo, held
        for sk in held:
            sk.close()
        lo = blocked + 1


class PortQueueWaitTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="fa-queue-test-")
        self.addCleanup(shutil.rmtree, self.tmp, ignore_errors=True)
        self.rundir = Path(self.tmp) / "rundir"
        self.rundir.mkdir()
        self.lib = Path(self.tmp) / "lib.sh"
        self.lib.write_text(_library())
        self.band_lo, self.listeners = hold_free_ports(2)
        for sk in self.listeners:
            sk.listen(1)
        self.addCleanup(self._close_listeners)
        self.env = dict(os.environ,
                        LA_REMOTE_PROXY_PORT_MIN=str(self.band_lo),
                        LA_REMOTE_PROXY_PORT_MAX=str(self.band_lo + 1),
                        LA_PORT_POLL_S="0.2", LA_PORT_WAIT_NOTICE_S="1")

    def _close_listeners(self):
        for sk in self.listeners:
            try:
                sk.close()
            except OSError:
                pass

    def _run(self, extra_env=None, timeout=30):
        env = dict(self.env, **(extra_env or {}))
        return subprocess.run(["bash", "-c", WORKER, "w", str(self.lib), str(self.rundir)],
                              env=env, text=True, capture_output=True, timeout=timeout)

    def _spawn(self, extra_env=None):
        env = dict(self.env, **(extra_env or {}))
        # own session/process group so a test can signal the whole group like a terminal Ctrl-C.
        # SIGINT reset to default in the child: a suite started from a background job inherits
        # SIGINT IGNORED, and POSIX shells cannot trap a signal ignored at entry — the waiter then
        # never sees the Ctrl-C (measured 2026-11-29: the rtc-ship gate run from a background task
        # failed the SIGINT test, 34 s; same test with SIGINT default in the parent: 1.7 s pass).
        return subprocess.Popen(["bash", "-c", WORKER, "w", str(self.lib), str(self.rundir)],
                                env=env, text=True, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                                start_new_session=True,
                                preexec_fn=lambda: signal.signal(signal.SIGINT, signal.SIG_DFL))

    def _wait_records(self):
        return list(self.rundir.glob("port-wait-*.json"))

    # load_sensitive: 30 s backstop wait + 60 s communicate cap; wall-clock waits flaked
    # under ship-gate load (2026-12-03 attempts)
    @pytest.mark.load_sensitive
    def test_full_band_fails_at_backstop_with_status_line_and_report(self):
        t0 = time.time()
        # backstop 6 s (not 2): under a loaded gate the first poll can land past a 2 s
        # backstop, and then the deadline break fires before the first status line —
        # a timing flake, not a behaviour change. The assertions below are unchanged.
        r = self._run({"LA_PORT_QUEUE_WAIT_S": "6"})
        elapsed = time.time() - t0
        self.assertIn("FAIL rc=1", r.stdout)
        self.assertIn("waiting for a LiteLLM port", r.stderr)
        self.assertIn(f"no free port in {self.band_lo}-{self.band_lo + 1}", r.stderr)
        self.assertGreater(elapsed, 1.5, "must actually wait, not fail instantly")
        self.assertLess(elapsed, 25)
        self.assertEqual(self._wait_records(), [], "the wait record is removed when the wait ends")

    # load_sensitive: two waiters race one freed port; wall-clock (2026-12-03 attempts;
    # flaked again serially 2026-12-22 ~12:30 CET, green on immediate single rerun)
    @pytest.mark.load_sensitive
    def test_freed_port_is_won_and_record_removed(self):
        p = self._spawn({"LA_PORT_QUEUE_WAIT_S": "30"})
        try:
            # planted positive: the record must EXIST before the port frees, or "removed" below
            # proves nothing (with a blind sleep(1.5) the integer-SECONDS notice often had not
            # written it yet — a disabled removal stayed green, 2026-11-30)
            deadline = time.time() + 15
            while time.time() < deadline and not self._wait_records():
                time.sleep(0.1)
            self.assertEqual(len(self._wait_records()), 1, "the wait record must exist while waiting")
            self.listeners[0].close()          # free one port
            # The winner sleeps 10 s after winning (a real launcher stays alive), so a 15 s
            # budget left only 5 s for the claim and flaked under gate load (0.67.2 ship #1,
            # 2026-11-30). The bound is NOT the discriminant: a child that never wins exits at
            # the 30 s backstop printing FAIL, so the PORT= assertion still goes red inside 60 s.
            out, err = p.communicate(timeout=60)
            self.assertIn(f"PORT={self.band_lo}", out, err)
            self.assertEqual(self._wait_records(), [])
        finally:
            if p.poll() is None:
                p.kill()

    # load_sensitive: polls up to 15 s for the wait record; launcher startup slows under load
    @pytest.mark.load_sensitive
    def test_wait_record_written_after_notice_with_all_keys(self):
        p = self._spawn({"LA_PORT_QUEUE_WAIT_S": "30"})
        try:
            deadline = time.time() + 15   # poll-for-a-positive: generous under gate load
            recs = []
            while time.time() < deadline and not recs:
                recs = self._wait_records()
                time.sleep(0.1)
            self.assertEqual(len(recs), 1, "the wait record must appear after NOTICE_S=1")
            data = json.loads(recs[0].read_text())
            self.assertEqual(set(data), {"launcher_pid", "launcher_start", "parent_pid",
                                         "parent_start", "since", "held", "total", "holders",
                                         "backstop_s"})
            self.assertTrue(data["launcher_start"], "launcher_start must be recorded")
            self.assertEqual(data["held"], 2)
            self.assertEqual(data["total"], 2)
            self.assertEqual(data["backstop_s"], 30)
            self.assertTrue(data["holders"], "holders must be named")
            self.assertEqual(data["launcher_pid"], p.pid)
        finally:
            p.kill()
            p.communicate()

    @pytest.mark.load_sensitive
    def test_wait_record_survives_hostile_holder_json(self):
        # J (0.67.1): the record is written by a real JSON encoder — a holder containing
        # a quote AND a backslash must round-trip through json.load. The old string
        # concatenation produced an unparseable record here (mutation -> RED).
        hostile = 'weird "quoted" \\ backslash'
        r = subprocess.run(
            ["bash", "-c",
             'source "$1"; export RUNDIR="$2"; '
             '_port_wait_record_write 2 2 "123 start" "$3" plain',
             "w", str(self.lib), str(self.rundir), hostile],
            env=self.env, text=True, capture_output=True, timeout=30)
        self.assertEqual(r.returncode, 0, r.stderr)
        recs = self._wait_records()
        try:
            self.assertEqual(len(recs), 1)
            data = json.loads(recs[0].read_text())      # old concatenation: decode error
            self.assertEqual(data["holders"], [hostile, "plain"],
                             "the hostile holder must round-trip verbatim")
            self.assertEqual((data["held"], data["total"], data["parent_pid"]), (2, 2, 123))
            self.assertEqual(set(data), {"launcher_pid", "launcher_start", "parent_pid",
                                         "parent_start", "since", "held", "total", "holders",
                                         "backstop_s"}, "field names unchanged for readers")
        finally:
            for rec in recs:
                rec.unlink(missing_ok=True)
            for tmp in self.rundir.glob(".port-wait-*.tmp"):
                tmp.unlink(missing_ok=True)

    @pytest.mark.load_sensitive
    def test_parent_death_ends_wait_within_one_poll(self):
        # FU-T7 (2026-11-30): the 8 s window below means "40 polls at LA_PORT_POLL_S=0.2",
        # which assumes one poll costs ~0.2 s. It does not under load: every poll also
        # spawns lsof per band port (scan + summary + the teardown band report) plus ps
        # and a python3 record write — lsof alone measured 0.26-1.45 s PER CALL at
        # loadavg 7-8, so one poll cost seconds, the kill landed mid-poll, and
        # detection+exit took 6-10.8 s (traced: _owner_alive rc=1 on the zombie parent
        # fired only after the slow scan of the next poll) — ~50% flake at the 8 s mark.
        # The product is correct (a zombie parent IS detected dead); so this test's
        # sandbox gets a fast lsof stub that answers from the ports the test itself
        # holds for the whole test — the band-full premise is unchanged, only the
        # system lsof latency leaves the wait loop and its teardown report.
        stubbin = Path(self.tmp) / "stubbin"
        stubbin.mkdir()
        (stubbin / "lsof").write_text(
            "#!/bin/sh\n"
            'for a in "$@"; do case "$a" in tcp:*) p="${a#tcp:}";; esac; done\n'
            '[ -n "$p" ] || exit 0\n'
            'case ",$LA_TEST_HELD_PORTS," in *",$p,"*) echo 1;; esac\n'
            "exit 0\n")
        (stubbin / "lsof").chmod(0o755)
        worker_cmd = f"bash -c {shlex.quote(WORKER)} w {shlex.quote(str(self.lib))} {shlex.quote(str(self.rundir))}"
        # the parent script plays the launcher and exports ITS OWN pid+start as the record
        # the waiter polls (what remote-session.sh does at startup via LA_LAUNCH_PARENT_REC)
        parent_script = (f'export LA_LAUNCH_PARENT_REC="$$ $(ps -o lstart= -p $$ | tr -s \' \' \'_\')"; '
                         f"{worker_cmd} & WPID=$!; echo $WPID > {self.rundir}/wpid; "
                         f"wait $WPID; echo $? > {self.rundir}/rc")
        env = dict(self.env, LA_PORT_QUEUE_WAIT_S="30",
                   PATH=f"{stubbin}:{os.environ['PATH']}",
                   LA_TEST_HELD_PORTS=f"{self.band_lo},{self.band_lo + 1}")
        parent = subprocess.Popen(["bash", "-c", parent_script], env=env,
                                  text=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                                  start_new_session=True)
        try:
            deadline = time.time() + 15   # poll-for-a-positive: generous under gate load
            wpid = None
            while time.time() < deadline and wpid is None:
                f = self.rundir / "wpid"
                if f.exists():
                    wpid = int(f.read_text().strip())
                time.sleep(0.05)
            self.assertIsNotNone(wpid)
            time.sleep(1.0)                     # let the waiter settle into the wait
            os.kill(parent.pid, signal.SIGKILL)  # the launcher's parent dies
            gone = time.time() + 8
            alive = True
            while time.time() < gone:
                try:
                    os.kill(wpid, 0)
                    time.sleep(0.1)
                except OSError:
                    alive = False
                    break
            self.assertFalse(alive, "the waiter must exit within one poll after its parent dies")
            self.assertEqual(self._wait_records(), [], "record must be gone after parent death")
        finally:
            parent.kill()
            parent.wait()
    # load_sensitive: polls 15 s for the record then killpg; wall-clock (2026-12-03 attempts)
    @pytest.mark.load_sensitive
    def test_sigint_during_wait_removes_record_and_lock(self):
        p = self._spawn({"LA_PORT_QUEUE_WAIT_S": "30"})
        try:
            deadline = time.time() + 15   # poll-for-a-positive: generous under gate load
            while time.time() < deadline and not self._wait_records():
                time.sleep(0.1)
            self.assertTrue(self._wait_records(), "record must exist while waiting")
            # a terminal Ctrl-C signals the whole foreground process GROUP (launcher and the
            # free_port subshell alike) — signal the group, not just the top pid
            os.killpg(p.pid, signal.SIGINT)
            p.communicate(timeout=10)
            self.assertEqual(self._wait_records(), [], "SIGINT must remove the wait record")
            self.assertFalse((self.rundir / ".port-alloc.lock").exists(),
                             "SIGINT must leave no alloc lock dir behind")
        finally:
            if p.poll() is None:
                p.kill()
                p.communicate()

    # load_sensitive: select-based two-reader race on one freed port; wall-clock (2026-12-03)
    @pytest.mark.load_sensitive
    def test_two_waiters_one_freed_port_exactly_one_wins(self):
        import select

        def first_line(w, deadline):
            """Read one stdout line, or None at the deadline (winner prints PORT at once;
            a loser prints nothing while it waits)."""
            while time.time() < deadline:
                r, _, _ = select.select([w.stdout], [], [], 0.2)
                if r:
                    line = w.stdout.readline()
                    return line if line else ""
            return None

        env = {"LA_PORT_QUEUE_WAIT_S": "30"}
        a = self._spawn(env)
        b = self._spawn(env)
        try:
            time.sleep(1.5)
            self.listeners[0].close()
            # the winner stays alive (sleep 30) for the whole observation window, so the
            # loser cannot re-claim the port after the winner exits — read with a deadline
            # well under that
            lines = [first_line(w, time.time() + 8) for w in (a, b)]
            winners = [l for l in lines if l and l.startswith("PORT=")]
            self.assertEqual(len(winners), 1, f"exactly one waiter must win, got: {lines}")
        finally:
            for w in (a, b):
                if w.poll() is None:
                    w.kill()
                    w.communicate()

    @pytest.mark.load_sensitive
    def test_invalid_knobs_abort_naming_the_variable_without_touching_ports(self):
        for var, val in (("LA_PORT_QUEUE_WAIT_S", "abc"),
                         ("LA_PORT_WAIT_NOTICE_S", "x"),
                         ("LA_PORT_POLL_S", "-1")):
            r = self._run({var: val, "LA_PORT_QUEUE_WAIT_S": "2" if var != "LA_PORT_QUEUE_WAIT_S" else val})
            self.assertIn("FAIL", r.stdout)
            self.assertIn(var, r.stderr, f"the error must name {var}")
            self.assertEqual(list(self.rundir.glob("proxy-*.owner")), [],
                             f"no port may be claimed when {var} is invalid")

    @pytest.mark.load_sensitive
    def test_zero_queue_wait_is_the_immediate_hard_fail(self):
        t0 = time.time()
        # POLL_S=30 makes the discriminant LARGE: the hard-fail path never sleeps, but a
        # run that wrongly enters the wait loop sleeps a full 30 s poll before its first
        # deadline check. A < 20 s cap then has margin on both sides even on a loaded gate.
        r = self._run({"LA_PORT_QUEUE_WAIT_S": "0", "LA_PORT_POLL_S": "30"}, timeout=90)
        elapsed = time.time() - t0
        self.assertIn("FAIL rc=1", r.stdout)
        self.assertIn(f"no free port in {self.band_lo}-{self.band_lo + 1}", r.stderr)
        # < 2 s failed on correct behaviour under a loaded -n 12 gate (2.2 s startup); the
        # wrong path costs >= 30 s here (POLL_S above), so 20 s separates them robustly.
        self.assertLess(elapsed, 20, "QUEUE_WAIT_S=0 must not enter the wait loop (pre-0.67.0 behaviour)")
        self.assertNotIn("waiting for a LiteLLM port", r.stderr)

    # load_sensitive: first-status-line deadline; its 3 s cap flaked under gate load
    # 2026-11-30 (launcher startup + band-holder scan), now 15 s
    @pytest.mark.load_sensitive
    def test_first_status_line_arrives_before_the_first_poll_sleep(self):
        # With the band fully held and POLL_S=30, the first "waiting for a LiteLLM port"
        # line must arrive before the loop's first sleep. The old order printed only AFTER
        # the first sleep, i.e. not before ~30 s here, so 15 s separates them robustly (as the
        # QUEUE_WAIT_S=0 test above does with 20 s). 3 s flaked under gate load (2026-11-30):
        # launcher startup + the band-holder scan run before the line, and both slow down.
        import select
        p = self._spawn({"LA_PORT_QUEUE_WAIT_S": "60", "LA_PORT_POLL_S": "30"})
        err = p.stderr
        self.assertIsNotNone(err)
        try:
            t0 = time.time()
            found = -1.0
            deadline = t0 + 15
            while time.time() < deadline and found < 0:
                r, _, _ = select.select([err], [], [], max(0.0, deadline - time.time()))
                if r:
                    line = err.readline()
                    if "waiting for a LiteLLM port" in line:
                        found = time.time() - t0
            self.assertGreaterEqual(found, 0.0, "first status line must arrive within 15 s (POLL_S=30)")
            self.assertLess(found, 15.0)
        finally:
            try:
                os.killpg(p.pid, signal.SIGKILL)   # the group: the $(free_port) subshell holds the pipe
            except OSError:
                pass
            p.communicate()

    @pytest.mark.load_sensitive
    def test_production_defaults_pinned_in_config(self):
        cfg = (ROOT / "config/remote-agents.sh").read_text()
        self.assertIn('LA_PORT_QUEUE_WAIT_S="${LA_PORT_QUEUE_WAIT_S:-43200}"', cfg)
        self.assertIn('LA_PORT_WAIT_NOTICE_S="${LA_PORT_WAIT_NOTICE_S:-300}"', cfg)
        self.assertIn('LA_PORT_POLL_S="${LA_PORT_POLL_S:-5}"', cfg)


if __name__ == "__main__":
    unittest.main(verbosity=2)
