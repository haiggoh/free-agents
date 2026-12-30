#!/usr/bin/env python3
"""A NEW top-level session never inherits another session's identity (0.67.13).

Claude Code exports its session identity (CLAUDE_CODE_CHILD_SESSION, the session id, pid,
messaging socket/token, ...) into every shell it spawns. Measured 2026-12-01: a session process
cold-started Terminal.app through `osascript ... do script`, Terminal.app kept that environment,
and EVERY later window started with it — an auto-takeover successor ran with transcript saving
OFF ("inherited CLAUDE_CODE_CHILD_SESSION marker") and another session's id and keys.

Two guards, both pinned here against the REAL start paths (stub claude / stub osascript record
the env they receive):
  * every interactive session start scrubs the identity set (remote-session.sh, la_memguard_claude);
    a headless `-p` child keeps it — it IS a child;
  * fa-takeover runs osascript without the identity set, so a cold start cannot seed Terminal.app.

Usage: python3 -m pytest tests/test_session_identity_scrub.py -v
Environment: none required; stubs, keys and TMPDIR live in a temp dir; proxy ports are
bind-probed per launch (never the live 4141-4190 band: measured 2026-12-21, two live
sessions' proxies held the old fixed 4175/4179 and the child launch timed out, serially too).
"""
import importlib.machinery
import importlib.util
import os
import re
import socket
import subprocess
import tempfile
import unittest
from pathlib import Path

import pytest

# Marks are PER CLASS/TEST here (rtc-test-gate-deselects-all): a module-level mark would
# deselect the pure-logic classes (TakeoverWindowOpensWithoutTheIdentity, OneIdentityList)
# and the local-launch class with no flake evidence. RemoteLaunchScrubsTheIdentity keeps
# its documented class mark (lsof/poll-heavy launch choreography, 180 s budget, measured
# failures at load ~25-27); the rest run IN the gate — all green under -n 6 xdist
# (population run 2026-12-22, loadavg ~7-12).

ROOT = Path(__file__).resolve().parents[1]
BIN = ROOT / "bin"
IDENTITY = ("CLAUDE_CODE_CHILD_SESSION", "CLAUDE_CODE_SESSION_ID", "CLAUDE_PID", "CLAUDECODE",
            "CLAUDE_CODE_ENTRYPOINT", "CLAUDE_CODE_MESSAGING_SOCKET", "CLAUDE_CODE_MESSAGING_TOKEN",
            "CLAUDE_CODE_SESSION_ATTENDED", "CLAUDE_CODE_CHILD_NOTES_DIR", "CLAUDE_PROJECT_DIR")
PLANTED = {k: f"planted-{k.lower()}" for k in IDENTITY}

# A stub that records the NAMES of the environment it was started with (never the values).
RECORDER = ('#!/bin/sh\n'
            'if [ "${1:-}" = "--version" ] || [ "${1:-}" = "-v" ]; then echo "2.1.304 (Claude Code)"; exit 0; fi\n'
            'env | cut -d= -f1 | sort > "$ENV_NAMES_LOG"\n'
            'exit 0\n')
STUB_PROXY = ('#!/usr/bin/env python3\nimport sys\nport = 4170\nargs = sys.argv[1:]\n'
              'for i, a in enumerate(args):\n    if a == "--port" and i + 1 < len(args):\n'
              '        port = int(args[i + 1])\nimport http.server\n'
              'http.server.test(HandlerClass=http.server.SimpleHTTPRequestHandler, port=port, bind="127.0.0.1")\n')


class _Sandbox(unittest.TestCase):
    def setUp(self):
        self.t = Path(tempfile.mkdtemp(prefix="fa-idscrub-"))
        self.addCleanup(self._cleanup)
        (self.t / "stubs").mkdir()
        self.names_log = self.t / "env-names.txt"
        # The spawn kit (rtc 1.19.0) prefers a Herdr tab whenever Herdr answers. These tests are about
        # the TERMINAL route's environment, and the machine running them may really have Herdr, so
        # model "installed but not answering": the kit announces it and opens a Terminal window.
        self.stub("hc", "#!/bin/sh\nexit 1\n")

    def _cleanup(self):
        subprocess.run(["pkill", "-f", str(self.t / "stubs" / "litellm")], check=False)
        subprocess.run(["rm", "-rf", str(self.t)], check=False)

    def stub(self, name, text):
        p = self.t / "stubs" / name
        p.write_text(text)
        p.chmod(0o755)
        return p

    def names(self):
        self.assertTrue(self.names_log.exists(), "the stub never ran: the test exercised nothing")
        return set(self.names_log.read_text().split())

    def env(self, **extra):
        e = {**os.environ, **PLANTED, "PATH": f"{self.t / 'stubs'}:{os.environ['PATH']}",
             "ENV_NAMES_LOG": str(self.names_log), **extra}
        # test-the-spawn-seam primer: the runner's Herdr markers are INPUTS of the spawn
        # kit's auto detection — a gate run from a Herdr tab (HC_TERMINAL_ID set) silently
        # takes the herdr branch and never calls the osascript stub (measured 2026-12-14:
        # test_osascript_never_receives_the_session_identity red on pristine main for
        # exactly this reason). CLAUDE_CODE_ENTRYPOINT stays planted: it is itself an
        # IDENTITY var the headless-child tests assert is kept, and the kit's desktop
        # route falls back to terminal anyway.
        for k in ("HC_TERMINAL_ID", "SPAWN_HC_BIN"):
            e.pop(k, None)
        return e


class RemoteLaunchScrubsTheIdentity(_Sandbox):
    """remote-session.sh: the real launch choreography with a stub proxy and a stub claude."""

    # load_sensitive (0.92.1): the launch choreography is lsof/poll-heavy in the shared
    # proxy band and its 180 s subprocess budget false-times-out on the loaded shared
    # box — measured 2026-12-21: TimeoutExpired at load ~27 on the feature branch AND on
    # pristine origin/main, while the same tests passed at load ~24 that morning.
    # Raising the test timeout instead was considered and rejected: it trades the flake
    # for up to 20 min of extra gate time per ship. The gate deselects load_sensitive
    # items; full local runs still execute them. (The band-contention half of this got a
    # root-cause fix below: the proxy port is bind-probed above the band, so a busy band
    # no longer hangs the launch — the mark stays for the other load axes.)
    # NOTE: no module-wide pytestmark here — that would deselect every test in the file,
    # including test_a_headless_child_keeps_the_identity, which the port bind-probe above
    # already fixed so it runs in the gate. Only the evidenced flaky test keeps the mark.
    # (rtc-test-gate-deselects-all: never mark a whole module.)

    def _free_claim_port(self):
        # bind-probe, above the live proxy band (cf. tests/test_proxy_band_single_source.py:
        # "No fixed sandbox ports: derived by bind-probe; the live band is never bound by a
        # test"). A lost close-then-rebind race fails fast — remote-session.sh prints
        # "no free port in p-p" — it cannot hang the launch.
        s = socket.socket()
        s.bind(("127.0.0.1", 0))
        port = max(20000, s.getsockname()[1])
        s.close()
        return str(port)

    def _launch(self, *passthrough):
        proxy_port = self._free_claim_port()
        self.stub("claude", RECORDER)
        self.stub("litellm", STUB_PROXY)
        keys = self.t / "keys"
        keys.mkdir()
        (keys / "nvidia").write_text("sk-test-fixture-not-a-real-key\n")
        (keys / "nvidia").chmod(0o600)
        argv = ["bash", str(BIN / "remote-session.sh"), "nvidia-glm53"]
        if passthrough:
            argv += ["--", *passthrough]
        subprocess.run(argv, env=self.env(LA_LITELLM_CMD=str(self.t / "stubs" / "litellm"),
                                          LA_API_KEYS_DIR=str(keys), TMPDIR=str(self.t),
                                          LA_REMOTE_PROXY_PORT_MIN=proxy_port,
                                          LA_REMOTE_PROXY_PORT_MAX=proxy_port),
                       stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                       stderr=subprocess.DEVNULL, timeout=180)
        return self.names()

    # load_sensitive: a full stub-proxy launch with a 180 s cap; failed the 0.92.1 gate at load ~25.
    @pytest.mark.load_sensitive
    def test_an_interactive_remote_session_starts_without_another_sessions_identity(self):
        leaked = sorted(set(IDENTITY) & self._launch())
        self.assertEqual(leaked, [], f"identity vars reached the interactive claude: {leaked}")

    def test_a_headless_child_keeps_the_identity(self):
        # port bind-probed: the old fixed 4175/4179 sat inside the live proxy band, where
        # other sessions' proxies squat (2026-12-21 gate failure, 180 s child timeout).
        kept = set(IDENTITY) & self._launch("-p", "hello")
        self.assertEqual(kept, set(IDENTITY), "a headless -p child must stay a child")


class LocalLaunchScrubsTheIdentity(_Sandbox):
    """la_memguard_claude: the ONE start of every local launcher (direct mode, LA_MEMGUARD=0)."""

    def _start(self, *claude_args):
        self.stub("claude", RECORDER)
        script = (f'LAUNCH_DIR="{BIN}"; . "{BIN}/la-memguard-run.sh"; '
                  'la_memguard_claude mlx 8000 test-model -- "$@"')
        subprocess.run(["bash", "-c", script, "_", *claude_args],
                       env=self.env(LA_MEMGUARD="0"), stdin=subprocess.DEVNULL,
                       stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=60)
        return self.names()

    def test_an_interactive_local_session_starts_without_another_sessions_identity(self):
        leaked = sorted(set(IDENTITY) & self._start("--model", "m"))
        self.assertEqual(leaked, [], f"identity vars reached the interactive claude: {leaked}")

    def test_a_headless_local_child_keeps_the_identity(self):
        self.assertEqual(set(IDENTITY) & self._start("-p", "hi"), set(IDENTITY))


class TakeoverWindowOpensWithoutTheIdentity(_Sandbox):
    """fa-takeover's ONE window-open path runs osascript without the identity set, so a
    cold-started Terminal.app is not seeded with this session's environment."""

    def test_osascript_never_receives_the_session_identity(self):
        # K5a: the spawn kit treats an empty osascript reply as FAILED (CONTRACT: a window id)
        self.stub("osascript", RECORDER[:-len("exit 0\n")] + 'echo "tab 1 of window id 4242"\nexit 0\n')
        loader = importlib.machinery.SourceFileLoader("fa_takeover_idscrub", str(BIN / "fa-takeover"))
        spec = importlib.util.spec_from_loader(loader.name, loader)
        mod = importlib.util.module_from_spec(spec)
        loader.exec_module(mod)
        saved = dict(os.environ)
        planted = self.env(SSH_AUTH_SOCK="/tmp/agent.sock", LANG="de_DE.UTF-8")   # before clear()
        try:
            os.environ.clear()
            os.environ.update(planted)
            os.environ.pop("FA_NOTIFY_SINK", None)
            mod._open_terminal_window(["echo", "probe"])
        finally:
            os.environ.clear()
            os.environ.update(saved)
        got = self.names()
        self.assertEqual(sorted(set(IDENTITY) & got), [], "osascript got the session identity")
        for keep in ("HOME", "PATH", "LANG", "SSH_AUTH_SOCK"):
            self.assertIn(keep, got, f"the scrub dropped {keep} (a cold-started Terminal needs it)")


class OneIdentityList(unittest.TestCase):
    def test_the_bash_and_python_lists_are_this_list(self):
        sh = (BIN / "la-scrub-inherited-session.sh").read_text()
        m = re.search(r'^LA_SESSION_IDENTITY_VARS="([^"]+)"', sh, re.M)
        self.assertIsNotNone(m, "la-scrub-inherited-session.sh defines no LA_SESSION_IDENTITY_VARS")
        self.assertEqual(tuple(m.group(1).split()), IDENTITY)
        loader = importlib.machinery.SourceFileLoader("fa_takeover_list", str(BIN / "fa-takeover"))
        spec = importlib.util.spec_from_loader(loader.name, loader)
        mod = importlib.util.module_from_spec(spec)
        loader.exec_module(mod)
        self.assertEqual(tuple(mod.SESSION_IDENTITY_VARS), IDENTITY)


if __name__ == "__main__":
    unittest.main()
