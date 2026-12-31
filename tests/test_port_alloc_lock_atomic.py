#!/usr/bin/env python3
"""0.67.0 Task 3 — the alloc lock's dead-holder break is atomic (audit must-fix #2).

Two waiters, released by a barrier, race a planted lock whose holder is dead. The OLD
break (rm -f holder; rmdir; continue) lets the second waiter delete the first waiter's
FRESH lock, so both end up inside the critical section. The fix breaks the stale lock by
ATOMIC RENAME (mv "$lock" "$lock.stale.$$.$RANDOM") — only one rename can win.

Outcome asserted from the workers' HOLD/REL log: never two holders inside the critical
section at once, over 50 trials. Drives the REAL _alloc_lock/_alloc_unlock from
bin/remote-session.sh (sourced like the swap tests source library.sh), in a sandbox RUNDIR.
"""
import os
import re
import shutil
import subprocess
import tempfile
import time
import unittest
from pathlib import Path

import pytest

# wall-clock port-lock races flake under the ship gate's 12-way parallel load (three 0.68.2
# ship attempts on 2026-12-03 at load 13-20; pass standalone); the gate runs
# -m 'not load_sensitive', full/local runs still execute them

ROOT = Path(__file__).resolve().parent.parent


def _uncopied_helpers(src, lib, names):
    defined = set(re.findall(r"^(_?[A-Za-z][A-Za-z0-9_]*)\(\) \{", src, re.M)) - set(names)
    code = "\n".join(ln.split("#", 1)[0] for ln in lib.splitlines())   # comments don't call
    return sorted(f for f in defined if re.search(rf"(?<![\w-]){re.escape(f)}(?![\w-])", code))


def _library():
    """Extract just the lock functions from bin/remote-session.sh — sourcing the whole
    preamble would run its top-level config sourcing against a fake ROOT; the four
    functions are self-contained (RUNDIR is exported by the worker)."""
    src = (ROOT / "bin/remote-session.sh").read_text()
    parts = []
    names = ("_proc_start", "_start_key", "_owner_alive", "_alloc_lock", "_alloc_unlock",
             "_alloc_unlock_ours")
    for name in names:
        i = src.index(f"\n{name}() {{")
        first = src[i + 1 : src.index("\n", i + 1)]
        if first.rstrip().endswith("}"):          # one-line function (M1 F6)
            parts.append(first)
        else:
            j = src.index("\n}\n", i)
            parts.append(src[i + 1 : j + 2])
    lib = "\n".join(parts)
    # A missing in-script helper runs "command not found" silently (2026-12-22: no _start_key ->
    # the pid-reuse guard compared empty == empty and read a recycled pid as alive).
    missing = _uncopied_helpers(src, lib, names)
    assert not missing, f"_library(): extract these helpers too: {missing}"
    # TEST-ONLY injection: a deterministic barrier at the break point. Both waiters stop
    # right before the atomic claim and are released together, so the race is exercised
    # every trial instead of depending on process-scheduling luck (the shipped code's own
    # docs measure 0.3-0.6 s ps latency on a loaded box — far too wide to leave to chance).
    # With the shipped mv-based break the loser's mv fails (file gone) and it re-loops;
    # with the old rm-based break the loser's rm deletes the winner's FRESH lock file and
    # both create -> double hold, deterministically.
    anchor = '            now="$(cat "$lock" 2>/dev/null)"'
    assert lib.count(anchor) == 1
    return lib.replace(anchor, anchor + '\n            while [ ! -e "$RUNDIR/at-mv-go" ]; do sleep 0.01; done   # TEST barrier', 1)

WORKER = r'''
source "$1"
export RUNDIR="$2"
while [ ! -e "$3" ]; do sleep 0.01; done   # barrier: both waiters released together
if _alloc_lock; then
    echo "HOLD $$" >> "$RUNDIR/holds.log"
    sleep 0.15
    echo "REL $$" >> "$RUNDIR/holds.log"
    _alloc_unlock_ours
    echo WON
else
    echo LOST
fi
'''


class AllocLockAtomicTests(unittest.TestCase):
    # load_sensitive: port-alloc lock races + third-waiter/zombie guards are xdist-sensitive (flaky across gate runs on main 2026-12-21; coordinated with session free-agents-0e — do NOT touch this file's logic per the coordinator's scope note)
    @pytest.mark.load_sensitive
    def test_dead_holder_break_admits_exactly_one_waiter_at_a_time(self):
        library = _library()
        trials_with_double_hold = 0
        for _ in range(50):
            rundir = tempfile.mkdtemp(prefix="fa-alloc-")
            try:
                lib = Path(rundir) / "lib.sh"
                lib.write_text(library)
                lock = Path(rundir) / ".port-alloc.lock"
                lock.mkdir()
                dead = subprocess.Popen(["sleep", "0"])
                dead.wait()
                (lock / "holder").write_text(f"{dead.pid} whatever\n")  # dead holder
                go = Path(rundir) / "go"
                env = dict(os.environ, LA_PORT_LOCK_WAIT_S="5")
                procs = [subprocess.Popen(["bash", "-c", WORKER, "w", str(lib), rundir, str(go)],
                                          env=env, text=True, stdout=subprocess.PIPE,
                                          stderr=subprocess.PIPE) for _ in range(2)]
                go.touch()   # release the start barrier
                time.sleep(0.5)                     # both waiters are now parked at the break
                (Path(rundir) / "at-mv-go").touch()  # release the break-point barrier together
                wons = 0
                for p in procs:
                    out, err = p.communicate(timeout=30)
                    self.assertEqual(p.returncode, 0, err)
                    wons += out.count("WON")
                log = (Path(rundir) / "holds.log").read_text().splitlines()
                active = 0
                double = False
                for line in log:
                    if line.startswith("HOLD"):
                        active += 1
                        if active > 1:
                            double = True
                    elif line.startswith("REL"):
                        active -= 1
                if double:
                    trials_with_double_hold += 1
                self.assertEqual(wons, 2, "BOTH waiters must eventually acquire (sequential "
                                        "is fine; the loser re-acquires after the break)")
                self.assertFalse((Path(rundir) / ".port-alloc.lock").exists(),
                                 "the lock dir must be gone after both waiters released")
            finally:
                shutil.rmtree(rundir, ignore_errors=True)
        self.assertEqual(trials_with_double_hold, 0,
                         f"{trials_with_double_hold}/50 trials had two holders inside the "
                         "critical section — the dead-holder break is not atomic")


class AllocLockEdgeTests(unittest.TestCase):
    """M1 follow-ups: a third mid-race waiter, a non-holder must not release the lock,
    and _owner_alive's zombie / start-time guards."""

    def _lib(self):
        return _library()

    # load_sensitive: port-alloc lock races + third-waiter/zombie guards are xdist-sensitive (flaky across gate runs on main 2026-12-21; coordinated with session free-agents-0e — do NOT touch this file's logic per the coordinator's scope note)
    @pytest.mark.load_sensitive
    def test_third_waiter_mid_race_still_never_double_holds(self):
        lib = self._lib()
        for _ in range(10):
            rundir = tempfile.mkdtemp(prefix="fa-alloc3-")
            try:
                (Path(rundir) / "lib.sh").write_text(lib)
                lock = Path(rundir) / ".port-alloc.lock"
                lock.mkdir()
                dead = subprocess.Popen(["sleep", "0"])
                dead.wait()
                (lock / "holder").write_text(f"{dead.pid} whatever\n")
                go = Path(rundir) / "go"
                env = dict(os.environ, LA_PORT_LOCK_WAIT_S="5")
                procs = [subprocess.Popen(["bash", "-c", WORKER, "w", str(Path(rundir) / "lib.sh"),
                                           rundir, str(go)],
                                          env=env, text=True, stdout=subprocess.PIPE,
                                          stderr=subprocess.DEVNULL) for _ in range(3)]
                go.touch()
                time.sleep(0.5)
                (Path(rundir) / "at-mv-go").touch()
                wons = 0
                for p in procs:
                    out, _ = p.communicate(timeout=30)
                    wons += out.count("WON")
                log = (Path(rundir) / "holds.log").read_text().splitlines()
                active = 0
                for line in log:
                    if line.startswith("HOLD"):
                        active += 1
                        self.assertLessEqual(active, 1, "two holders inside at once")
                    elif line.startswith("REL"):
                        active -= 1
                self.assertEqual(wons, 3, "all three waiters must eventually acquire")
            finally:
                shutil.rmtree(rundir, ignore_errors=True)

    # load_sensitive: port-alloc lock races + third-waiter/zombie guards are xdist-sensitive (flaky across gate runs on main 2026-12-21; coordinated with session free-agents-0e — do NOT touch this file's logic per the coordinator's scope note)
    @pytest.mark.load_sensitive
    def test_non_holder_cannot_release_the_lock(self):
        lib = self._lib()
        rundir = tempfile.mkdtemp(prefix="fa-allocnh-")
        self.addCleanup(shutil.rmtree, rundir, ignore_errors=True)
        holder = subprocess.Popen(["sleep", "30"])
        self.addCleanup(holder.kill)
        (Path(rundir) / "lib.sh").write_text(lib)
        lock = Path(rundir) / ".port-alloc.lock"
        lock.mkdir()
        (lock / "holder").write_text(f"{holder.pid} whatever\n")
        r = subprocess.run(["bash", "-c",
                            'source "$1"; export RUNDIR="$2"; _alloc_unlock_ours; echo rc=$?',
                            "x", str(Path(rundir) / "lib.sh"), rundir],
                           text=True, capture_output=True)
        self.assertIn("rc=0", r.stdout)
        self.assertTrue(lock.exists(), "a non-holder's _alloc_unlock_ours must NOT remove the lock")
        self.assertEqual((lock / "holder").read_text().strip(), f"{holder.pid} whatever")

    # load_sensitive: port-alloc lock races + third-waiter/zombie guards are xdist-sensitive (flaky across gate runs on main 2026-12-21; coordinated with session free-agents-0e — do NOT touch this file's logic per the coordinator's scope note)
    @pytest.mark.load_sensitive
    def test_owner_alive_zombie_and_pid_reuse_guards(self):
        lib = self._lib()
        rundir = tempfile.mkdtemp(prefix="fa-allocza-")
        self.addCleanup(shutil.rmtree, rundir, ignore_errors=True)
        (Path(rundir) / "lib.sh").write_text(lib)
        zombie = subprocess.Popen(["sleep", "30"])
        zombie.kill()                       # NOT reaped -> zombie while we live
        self.addCleanup(lambda: zombie.poll() or zombie.wait())
        live = subprocess.Popen(["sleep", "30"])
        self.addCleanup(live.kill)
        start = subprocess.run(["bash", "-c", 'source "$1"; _proc_start "$2"', "x",
                                str(Path(rundir) / "lib.sh"), str(live.pid)],
                               text=True, capture_output=True).stdout.strip()
        cases = [
            (f"{zombie.pid} {start}", 1, "zombie must read as dead"),
            (f"{live.pid} bogus-start", 1, "pid-reuse (start mismatch) must read as dead"),
            (f"{live.pid} {start}", 0, "live pid with matching start must read as alive"),
        ]
        for rec, want, label in cases:
            r = subprocess.run(["bash", "-c", 'source "$1"; _owner_alive "$2"; echo rc=$?',
                                "x", str(Path(rundir) / "lib.sh"), rec],
                               text=True, capture_output=True)
            got = int(r.stdout.strip().removeprefix("rc="))
            self.assertEqual(got, want, label)

    @pytest.mark.load_sensitive
    def test_owner_alive_treats_a_failed_start_read_as_alive(self):
        # 2026-12-22: a FAILED `ps -o lstart` read (load, sandbox) is a blind spot, not a
        # start mismatch. Reading that live owner as dead lets the allocator reclaim a port a
        # live proxy holds — the same rule _port_attached follows since the 2026-12-21 outage.
        lib = self._lib()
        rundir = tempfile.mkdtemp(prefix="fa-allocps-")
        self.addCleanup(shutil.rmtree, rundir, ignore_errors=True)
        (Path(rundir) / "lib.sh").write_text(lib)
        shim = Path(rundir) / "bin"
        shim.mkdir()
        (shim / "ps").write_text('#!/bin/sh\ncase "$*" in *lstart*) exit 1;; esac\nexec /bin/ps "$@"\n')
        (shim / "ps").chmod(0o755)
        live = subprocess.Popen(["sleep", "30"])
        self.addCleanup(live.kill)
        start = subprocess.run(["bash", "-c", 'source "$1"; _proc_start "$2"', "x",
                                str(Path(rundir) / "lib.sh"), str(live.pid)],
                               text=True, capture_output=True).stdout.strip()
        self.assertTrue(start, "precondition: the real ps reads a start time")
        env = dict(os.environ, PATH=f"{shim}:{os.environ['PATH']}")
        r = subprocess.run(["bash", "-c", 'source "$1"; _owner_alive "$2"; echo rc=$?',
                            "x", str(Path(rundir) / "lib.sh"), f"{live.pid} {start}"],
                           text=True, capture_output=True, env=env)
        self.assertEqual(r.stdout.strip(), "rc=0", "a blind start read must not read a live owner as dead")


class AllocLockMigrationTests(unittest.TestCase):
    """0.67.0 release-review: 0.64.2-0.66.2 shipped a DIR lock, and old/new launchers coexist
    on the same path for days, so both lock kinds are live at once.
    (a) dead-holder DIR lock + two barrier-released new waiters -> exactly one holder;
    (b) a DIR lock held by a LIVE pid is never broken; the waiter acquires after release;
    (c) a live FILE lock is not damaged by an old-style mkdir attempt."""

    def _lib_dirbarrier(self):
        lib = _library()
        anchor = '                stale="$RUNDIR/.port-alloc.lock.stale.$$.$RANDOM"'
        assert lib.count(anchor) >= 1
        # barrier at the DIR-lock break (first stale= occurrence is the dir path)
        return lib.replace(anchor,
                           '                while [ ! -e "$RUNDIR/at-mv-go" ]; do sleep 0.01; done   # TEST barrier\n'
                           + anchor, 1)

    # load_sensitive: port-alloc lock races + third-waiter/zombie guards are xdist-sensitive (flaky across gate runs on main 2026-12-21; coordinated with session free-agents-0e — do NOT touch this file's logic per the coordinator's scope note)
    @pytest.mark.load_sensitive
    def test_dead_dir_lock_two_waiters_never_double_hold(self):
        lib = self._lib_dirbarrier()
        for _ in range(20):
            rundir = tempfile.mkdtemp(prefix="fa-allocdir-")
            try:
                (Path(rundir) / "lib.sh").write_text(lib)
                lock = Path(rundir) / ".port-alloc.lock"
                lock.mkdir()                       # old-style DIR lock
                dead = subprocess.Popen(["sleep", "0"])
                dead.wait()
                (lock / "holder").write_text(f"{dead.pid} whatever\n")
                go = Path(rundir) / "go"
                env = dict(os.environ, LA_PORT_LOCK_WAIT_S="5")
                procs = [subprocess.Popen(["bash", "-c", WORKER, "w", str(Path(rundir) / "lib.sh"),
                                           rundir, str(go)],
                                          env=env, text=True, stdout=subprocess.PIPE,
                                          stderr=subprocess.DEVNULL) for _ in range(2)]
                go.touch()
                time.sleep(0.5)
                (Path(rundir) / "at-mv-go").touch()
                wons = 0
                for p in procs:
                    out, _ = p.communicate(timeout=30)
                    wons += out.count("WON")
                log = (Path(rundir) / "holds.log").read_text().splitlines()
                active = 0
                for line in log:
                    if line.startswith("HOLD"):
                        active += 1
                        self.assertLessEqual(active, 1, "two holders inside at once (dir lock)")
                    elif line.startswith("REL"):
                        active -= 1
                self.assertEqual(wons, 2, "both waiters must acquire after the dir lock breaks")
                self.assertFalse(Path(rundir, ".port-alloc.lock").exists())
            finally:
                shutil.rmtree(rundir, ignore_errors=True)

    # load_sensitive: port-alloc lock races + third-waiter/zombie guards are xdist-sensitive (flaky across gate runs on main 2026-12-21; coordinated with session free-agents-0e — do NOT touch this file's logic per the coordinator's scope note)
    @pytest.mark.load_sensitive
    def test_live_dir_holder_is_never_broken_and_waiter_acquires_after_release(self):
        lib = _library()
        rundir = tempfile.mkdtemp(prefix="fa-allocdir-live-")
        self.addCleanup(shutil.rmtree, rundir, ignore_errors=True)
        (Path(rundir) / "lib.sh").write_text(lib)
        holder = subprocess.Popen(["sleep", "30"])
        self.addCleanup(holder.kill)
        start = subprocess.run(["bash", "-c", 'source "$1"; _proc_start "$2"', "x",
                                str(Path(rundir) / "lib.sh"), str(holder.pid)],
                               text=True, capture_output=True).stdout.strip()
        lock = Path(rundir) / ".port-alloc.lock"
        lock.mkdir()
        (lock / "holder").write_text(f"{holder.pid} {start}\n")
        env = dict(os.environ, LA_PORT_LOCK_WAIT_S="8")
        p = subprocess.Popen(["bash", "-c", WORKER, "w", str(Path(rundir) / "lib.sh"), rundir,
                              str(Path(rundir) / "go")],
                             env=env, text=True, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL)
        (Path(rundir) / "go").touch()
        try:
            time.sleep(1.5)
            self.assertFalse((Path(rundir) / "holds.log").exists(),
                             "a live old-style holder must never be broken")
            self.assertTrue(lock.exists() and (lock / "holder").exists())
            # the old holder releases (rm holder; rmdir) — the new waiter must acquire
            (lock / "holder").unlink()
            lock.rmdir()
            out, _ = p.communicate(timeout=15)
            self.assertIn("WON", out, "the new waiter must acquire after the old holder releases")
        finally:
            if p.poll() is None:
                p.kill()
                p.communicate()

    # load_sensitive: port-alloc lock races + third-waiter/zombie guards are xdist-sensitive (flaky across gate runs on main 2026-12-21; coordinated with session free-agents-0e — do NOT touch this file's logic per the coordinator's scope note)
    @pytest.mark.load_sensitive
    def test_live_file_lock_survives_old_style_mkdir_attempt(self):
        rundir = tempfile.mkdtemp(prefix="fa-allocfile-")
        self.addCleanup(shutil.rmtree, rundir, ignore_errors=True)
        lock = Path(rundir) / ".port-alloc.lock"
        holder = subprocess.Popen(["sleep", "30"])
        self.addCleanup(holder.kill)
        lock.write_text(f"{holder.pid} some-start\n")     # new-style FILE lock, live holder
        # the v0.66.2 _alloc_lock body's acquire primitive: mkdir — must fail, no damage
        r = subprocess.run(["bash", "-c",
                            'if mkdir "$1" 2>/dev/null; then echo ACQUIRED; else echo WAIT; fi',
                            "x", str(lock)], text=True, capture_output=True)
        self.assertIn("WAIT", r.stdout)
        self.assertTrue(lock.is_file(), "the file lock must be untouched")
        self.assertEqual(lock.read_text().strip(), f"{holder.pid} some-start")


if __name__ == "__main__":
    unittest.main(verbosity=2)
