#!/usr/bin/env python3
"""0.67.0 Task 4 — ONE definition of the proxy band and every consumer reads it.

config/remote-agents.sh holds LA_REMOTE_PROXY_PORT_MIN/MAX (default 4141-4190) and
la_in_proxy_band <port> (0 inside, 1 outside, 2 non-numeric). Consumers: la-evict.sh
(exclusion = HULL of the shipped default band and the configured band), la-session-identity.sh
and la-telemetry-remote-tokrate.sh (free_api iff loopback host + la_in_proxy_band port).
A scan asserts no hard-coded old-band glob arm (414[1-9]|415[01]) survives under
bin/ hooks/ config/ skills/ (portable/ is regenerated from these by build-portable.py).

Tests drive the REAL scripts. No fixed sandbox ports: derived by bind-probe. The live
band 4141-4210 is never bound by a test — --port refusals and URL parsing only.
"""
import os
import re
import socket
import subprocess
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
CODE_PATTERN = re.compile(r"414\[1-9\]\|415\[01\]")


def bash(script, env=None):
    return subprocess.run(["bash", "-c", script], env=env, text=True,
                          capture_output=True, cwd=str(ROOT))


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


class BandSingleSourceTests(unittest.TestCase):
    def test_la_in_proxy_band_contract(self):
        base = dict(os.environ)
        r = bash('. config/remote-agents.sh; for p in 4190 4191 abc; do la_in_proxy_band "$p"; echo "$p rc=$?"; done', base)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("4190 rc=0", r.stdout)
        self.assertIn("4191 rc=1", r.stdout)
        self.assertIn("abc rc=2", r.stdout)
        env = dict(base, LA_REMOTE_PROXY_PORT_MIN="5000", LA_REMOTE_PROXY_PORT_MAX="5010")
        r = bash('. config/remote-agents.sh; for p in 5005 4141; do la_in_proxy_band "$p"; echo "$p rc=$?"; done', env)
        self.assertIn("5005 rc=0", r.stdout)
        self.assertIn("4141 rc=1", r.stdout)

    def test_evict_refuses_band_ports_and_hull_never_shrinks(self):
        tmp = tempfile.mkdtemp(prefix="fa-evict-test-")
        env = dict(os.environ, LA_EVICT_STATE=os.path.join(tmp, "state"),
                   LA_EVICT_LOG_DIR=tmp)
        # default band: 4190 refused, 4191 is not a band refusal (it is outside the scan range)
        r = bash('bin/la-evict.sh --port 4190 2>&1; echo "rc=$?"', env)
        # the exact refusal LINE (the usage text also names the band, so a bare substring
        # match would pass even when the refusal did not happen)
        self.assertIn("refusing --port 4190: 4141-4190 is the LiteLLM proxy band", r.stdout)
        self.assertIn("rc=2", r.stdout)
        r = bash('bin/la-evict.sh --port 4191 2>&1; echo "rc=$?"', env)
        # 4191 is outside the band: refused for being outside the SCAN range, not as a band port
        self.assertIn("--port 4191 is outside the local-model port range", r.stdout)
        self.assertNotIn("refusing --port 4191:", r.stdout)
        # disjoint override: hull still protects 4141-4190 AND the configured 5000-5010
        env2 = dict(env, LA_REMOTE_PROXY_PORT_MIN="5000", LA_REMOTE_PROXY_PORT_MAX="5010")
        for port in ("4180", "5005"):
            r = bash(f'bin/la-evict.sh --port {port} 2>&1; echo "rc=$?"', env2)
            self.assertIn("rc=2", r.stdout)
            self.assertIn(f"refusing --port {port}: 4141-5010 is the LiteLLM proxy band", r.stdout)
        # NARROWER override (4150-4160): the hull must still protect the full shipped band —
        # 4141 and 4190 are outside the configured band but inside the default 4141-4190
        env3 = dict(env, LA_REMOTE_PROXY_PORT_MIN="4150", LA_REMOTE_PROXY_PORT_MAX="4160")
        for port in ("4141", "4190"):
            r = bash(f'bin/la-evict.sh --port {port} 2>&1; echo "rc=$?"', env3)
            self.assertIn("rc=2", r.stdout)
            self.assertIn(f"refusing --port {port}: 4141-4190 is the LiteLLM proxy band", r.stdout)

    def test_evict_scan_excludes_configured_band_listeners(self):
        tmp = tempfile.mkdtemp(prefix="fa-evict-scan-")
        env = dict(os.environ, LA_EVICT_STATE=os.path.join(tmp, "state"),
                   LA_EVICT_LOG_DIR=tmp)
        lo, held = hold_free_ports(60)
        band_lo, band_hi = lo + 10, lo + 19          # configured proxy band (derived)
        scan_lo, scan_hi = lo, lo + 49               # scan range covers both
        in_band = lo + 12
        outside = lo + 40
        listeners = [held[in_band - lo], held[outside - lo]]   # keep the two planted ports bound
        for sk in held:
            if sk not in listeners:
                sk.close()
        for sk in listeners:
            sk.listen(1)
        try:
            env2 = dict(env, LA_PORT_START=str(scan_lo), LA_PORT_MAX=str(scan_hi),
                        LA_REMOTE_PROXY_PORT_MIN=str(band_lo), LA_REMOTE_PROXY_PORT_MAX=str(band_hi),
                        LA_EVICT_EXTRA_PORTS="")
            r = bash('bin/la-evict.sh --dry-run 2>&1; echo "rc=$?"', env2)
            self.assertIn("rc=0", r.stdout, r.stdout + r.stderr)
            self.assertNotIn(str(in_band), r.stdout,
                             "a listener inside the configured proxy band must be excluded")
            self.assertIn(str(outside), r.stdout,
                          "a listener in the scan range but outside the band must be a candidate")
        finally:
            for sk in listeners:
                sk.close()

    def test_identity_classifies_band_ports_free_api(self):
        tmp = tempfile.mkdtemp(prefix="fa-ident-test-")
        env = dict(os.environ, HOME=tmp, CLAUDE_CONFIG_DIR=os.path.join(tmp, "cc"))

        def kind(url, extra=None):
            e = dict(env, ANTHROPIC_BASE_URL=url)
            if extra:
                e.update(extra)
            r = subprocess.run(["bash", "bin/la-session-identity.sh"], env=e, text=True,
                               capture_output=True, cwd=str(ROOT))
            self.assertEqual(r.returncode, 0, r.stderr)
            import json
            return json.loads(r.stdout)["session_kind"]

        self.assertEqual(kind("http://localhost:4160"), "free_api")
        self.assertEqual(kind("http://127.0.0.1:4190/"), "free_api")
        self.assertEqual(kind("http://localhost:4191"), "unknown")
        self.assertEqual(kind("http://localhost:8005"), "local")
        self.assertEqual(kind("https://llmgw.example:4160"), "cloud")
        ov = {"LA_REMOTE_PROXY_PORT_MIN": "5000", "LA_REMOTE_PROXY_PORT_MAX": "5010"}
        self.assertEqual(kind("http://localhost:5005", ov), "free_api")
        self.assertEqual(kind("http://localhost:4141", ov), "unknown")

    def test_no_hard_coded_old_band_glob_arm_survives(self):
        def matches(f):
            if not f.is_file() or f.suffix not in (".sh", ".py", ".md", ".txt", ".json"):
                return False
            try:
                return bool(CODE_PATTERN.search(f.read_bytes().decode("utf-8", "ignore")))
            except OSError:
                return False

        hits = [str(f.relative_to(ROOT)) for sub in ("bin", "hooks", "config", "skills")
                for f in (ROOT / sub).rglob("*") if matches(f)]
        # planted positive first: the scan must be able to fire
        probe = ROOT / "bin" / "__scan_positive_probe.py"
        probe.write_text("x = 'http://localhost:414[1-9]|415[01]'\n")
        try:
            probe_hits = [str(f.relative_to(ROOT)) for f in (ROOT / "bin").rglob("*") if matches(f)]
            self.assertIn("bin/__scan_positive_probe.py", probe_hits, "scan did not fire on the planted positive")
        finally:
            probe.unlink()
        self.assertEqual(hits, [], f"hard-coded old-band glob arms survive: {hits}")


PROSE_PATTERN = re.compile(r"4141-4151|4141–4151")


class BandExportAndProseTests(unittest.TestCase):
    """0.67.0 Task 7: the launcher exports the band into the session (dry-run shows it),
    no old-band prose literal survives under bin/ hooks/ config/ skills/, and the hermetic
    test env passes the LA_PORT_QUEUE_WAIT_S cap through."""

    def test_dry_run_shows_exported_band(self):
        tmp = tempfile.mkdtemp(prefix="fa-dryrun-")
        keys = os.path.join(tmp, "keys")
        os.mkdir(keys)
        open(os.path.join(keys, "nvidia"), "w").write("fixture-not-a-real-key")
        env = dict(os.environ, HOME=tmp, TMPDIR=tmp, LA_API_KEYS_DIR=keys)
        env.pop("LA_REMOTE_PROXY_PORT_MIN", None)
        env.pop("LA_REMOTE_PROXY_PORT_MAX", None)
        r = subprocess.run(["bash", str(ROOT / "bin/remote-session.sh"), "--dry-run",
                            "nvidia-nemotron-ultra"],
                           env=env, text=True, capture_output=True, timeout=60, cwd=str(ROOT))
        self.assertEqual(r.returncode, 0, r.stderr[-2000:])
        self.assertIn("4141-4190", r.stdout)
        self.assertIn("LA_REMOTE_PROXY_PORT_MIN", r.stdout)
        # the export must actually exist on the launch path, not just in prose
        src = (ROOT / "bin/remote-session.sh").read_text()
        self.assertIn("export LA_REMOTE_PROXY_PORT_MIN LA_REMOTE_PROXY_PORT_MAX", src)

    def test_no_old_band_prose_literal_survives(self):
        def matches(f):
            if not f.is_file() or f.suffix not in (".sh", ".py", ".md", ".txt", ".json"):
                return False
            try:
                return bool(PROSE_PATTERN.search(f.read_bytes().decode("utf-8", "ignore")))
            except OSError:
                return False

        hits = [str(f.relative_to(ROOT)) for sub in ("bin", "hooks", "config", "skills")
                for f in (ROOT / sub).rglob("*") if matches(f)]
        probe = ROOT / "skills" / "__prose_probe.md"
        probe.write_text("never touch 4141-4151\n")
        try:
            probe_hits = [str(f.relative_to(ROOT)) for f in (ROOT / "skills").rglob("*") if matches(f)]
            self.assertIn("skills/__prose_probe.md", probe_hits, "scan did not fire on the planted positive")
        finally:
            probe.unlink()
        self.assertEqual(hits, [], f"old-band prose literals survive: {hits}")

    def test_hermetic_env_passes_the_queue_wait_cap(self):
        env = dict(os.environ, LA_PORT_QUEUE_WAIT_S="600")
        r = subprocess.run(["python3", "-c",
                            "import sys; sys.path.insert(0, 'tests/lib'); "
                            "import hermetic_env as h; print(h.hermetic_env().get('LA_PORT_QUEUE_WAIT_S'))"],
                           env=env, text=True, capture_output=True, cwd=str(ROOT))
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(r.stdout.strip(), "600")


if __name__ == "__main__":
    unittest.main(verbosity=2)
