"""tests/picker_harness.py — shared fixtures for driving the session picker in tests.

Two drivers, one per layer:
  * PilotCase  — Textual's own test pilot (App.run_test). Reads widget state directly, so a
                 label or layout change breaks only the test that is about that label. Use it
                 for navigation, settings, persistence and the inline prompts.
  * PTYCase    — the real picker binary in a pseudo-terminal. Use it ONLY for what lives at
                 the terminal edge: entry points, Ctrl-C restoring the tty, exit codes.

Both run against stub launchers that record argv/cwd/env and exit, so no model, proxy,
provider or browser is ever touched (LA_URL_OPENER points at a recorder too).
"""
import asyncio
import contextlib
import json
import os
import pty
import re
import select
import signal
import sys
import tempfile

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import loadscale   # load-scaled waits: idle-machine 8 s flakes under shared load
import time
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
VENV_PY = Path(os.environ.get("LA_PICKER_VENV", Path.home() / ".local/share/free-agents/picker-venv")) / "bin/python"
ANSI = re.compile(r"\x1b\[[0-9;?]*[ -/]*[@-~]|\x1b[()][0-9A-Za-z]|\x1b[=>]|\x1b\][^\x07]*\x07")
KEYS = {"down": "\x1b[B", "up": "\x1b[A", "right": "\x1b[C", "left": "\x1b[D",
        "enter": "\r", "esc": "\x1b", "space": " ", "ctrl-c": "\x03"}

RECORDER = r"""#!/bin/sh
python3 - "$0" "$@" <<'PY'
import json, os, sys
rec = {"prog": os.path.basename(sys.argv[1]), "argv": sys.argv[2:], "cwd": os.getcwd(),
       "tty": os.isatty(0),
       "env": {k: os.environ.get(k) for k in ("LA_AUTO_MODE", "LA_BLIND_AUTO", "LA_TELEMETRY",
               "LA_QUEUE_STOP_HOOK", "LA_ENABLE_MCP", "CSL_WATCH", "LA_FREE_AGENTS_VERSION")}}
with open(os.environ["PICKER_LOG"], "a") as fh:
    fh.write(json.dumps(rec) + "\n")
PY
echo "CHILD-RAN $(basename "$0")"
exit "${STUB_RC:-0}"
"""

LOCAL_INV = "\n".join(f"{a}\trapid\thigh\t\t" for a in (
    "qwen-3.8-operator", "qwen-3.6-thinking", "deepseek-r1-architect", "devstral-2-123b",
    "codestral-25", "gemma-4-26b", "ornith-1.5-35b", "mystery-model", "llama-4-scout",
    "qwen-3.8-thinking", "mistral-small-4", "glm-5-air")) + "\n"
REMOTE_INV = ("nvidia-a\tnvidia\tNVIDIA A\tunknown\t0\t1\n"
              "gemini-flash\tgemini\tGemini Flash\trenewing_free\t0\t1\n"
              "cerebras-oss\tcerebras\tCerebras OSS\ttrial\t0\t1\n")
DL_INV = ("qwen-3.8-operator\tABSENT\t16\tsession\tq/q\n"
          "gemma-4-26b\tABSENT\t14\tsession\tg/g\n#disk\t500\t100\n")


def inventory_stub(text):
    return "#!/bin/sh\nfor a in \"$@\"; do [ \"$a\" = --inventory ] && { cat <<'EOF'\n" + text + \
        "EOF\nexit 0; }; done\n" + RECORDER.split("\n", 1)[1]


def _norm(s: str) -> str:
    """0.55.2: cycle rows render "name: ◀ value ▶" — normalize so old "name: value" needles
    still match: drop the glyphs and the padding they bring (0.55.4: slim ❮ ❯ with centered
    values, so the value's lead pad sits between the colon and the value — a `: ` followed by
    more spaces collapses to ": "). Other spacing (e.g. "0.16.1  (installed)") is preserved."""
    for left, right in (("❮", "❯"), ("◀", "▶")):
        s = s.replace(f"{left} ", "").replace(f" {right}", "").replace(left, "").replace(right, "")
    return re.sub(r":\s{2,}", ": ", s)


class _StubbedEnv(unittest.TestCase):
    """Temp dir with recorder stubs, a private config dir, a 700 keys dir, a workdir."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        t = Path(self.tmp.name).resolve()          # resolved: the key Store refuses symlinks
        self.log = t / "launches.jsonl"
        self.cfg = t / "config"
        self.cfg.mkdir()
        self.keys = t / "api_keys"
        self.keys.mkdir(mode=0o700)
        self.themes = t / "themes"
        self.themes.mkdir()
        stubs = t / "stubs"
        stubs.mkdir()
        for name, text in (("csl", LOCAL_INV), ("remote-session.sh", REMOTE_INV),
                           ("download-models.sh", DL_INV)):
            (stubs / name).write_text(inventory_stub(text))
            (stubs / name).chmod(0o755)
        (stubs / "url-opener").write_text(RECORDER)
        (stubs / "url-opener").chmod(0o755)
        self.workdir = t / "project dir with spaces"
        self.workdir.mkdir()
        self.env = {"PICKER_LOG": str(self.log), "CSL_SELF": str(stubs / "csl"),
                    "CSL_REMOTE_LAUNCHER": str(stubs / "remote-session.sh"),
                    "LA_DOWNLOADER": str(stubs / "download-models.sh"),
                    "LA_URL_OPENER": str(stubs / "url-opener"),
                    "LA_API_KEYS_DIR": str(self.keys),
                    "FREE_AGENTS_CONFIG_DIR": str(self.cfg),
                    "FA_CSL_SWEEP_OFF": "1",
                    "LA_THEME_CONFIG_DIR": str(self.themes),
                    # Catalog rows never reach Hugging Face from a test, nor its real cache.
                    "LA_PICKER_HF_LOOKUP": "0",
                    # 0.67.10: the hardware the estimator judges by, as a launcher exports it —
                    # never a real la-hw-detect.sh run (a 1-2 s bash child that delayed the
                    # roster past settle's window) and never the host's own RAM. The values
                    # are the authoring Mac's, so verdict-dependent tests keep their outcomes.
                    "LA_HARDWARE": "mlx", "LA_SYSTEM_RAM_GB": "128", "LA_VRAM_GB": "",
                    "LA_HF_PARAMS_CACHE": str(t / "hf-params.json"),
                    # Nor does the eager per-provider catalog warm-up run: a dozen PTY
                    # contract tests assert what a picker start may call, and the warm-up
                    # IS calls. The eager tests re-enable it in their own setUp.
                    "LA_EAGER_CATALOGS": "0",
                    # Nor may a picker start run la-evict (the Home orphan poll): tests inject counts.
                    "LA_ORPHAN_POLL": "0",
                    # The catalog disk cache (T2) reads and writes at picker runtime: tests
                    # must never see nor poison the user's real ~/.local/state catalogs.
                    "LA_REMOTE_CATALOG_CACHE_DIR": str(t / "catalog-cache"),
                    # The picker reads AND (0.42.0, stale security-review cleanup) writes Claude
                    # Code's settings.json at startup: never the user's real ~/.claude.
                    "CLAUDE_CONFIG_DIR": str(t / "claude-config")}

    def launches(self):
        if not self.log.exists():
            return []
        return [json.loads(x) for x in self.log.read_text().splitlines()]

    def saved_state(self):
        return json.loads((self.cfg / "session-menu.local.json").read_text())


@unittest.skipUnless(VENV_PY.exists(), "picker venv missing: run install/setup-session-picker.sh")
class PilotCase(_StubbedEnv):
    """Drive the picker in-process with Textual's pilot. Needs textual importable, i.e. run
    under the picker venv's python; skips otherwise."""

    def setUp(self):
        try:
            import textual  # noqa: F401
        except ImportError:
            self.skipTest("textual not importable: run under the picker venv python")
        super().setUp()
        self._saved_env = {k: os.environ.get(k) for k in self.env}
        os.environ.update(self.env)
        self.addCleanup(self._restore_env)
        sys.path.insert(0, str(ROOT / "bin"))
        import session_picker
        self.sp = session_picker
        import session_picker_model
        self.m = session_picker_model

    def _restore_env(self):
        for k, v in self._saved_env.items():
            if v is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = v

    def run_picker(self, scenario, start="home", notifications=False, **flags):
        """Run `await scenario(app, pilot, h)` inside a picker started at `start`. Children run
        with the real suspend() disabled (no terminal to hand over) but are still executed.
        notifications=True mounts Textual's toast rack (run_test disables notifications by
        default — 0.55.4's toast-geometry test is the first that needs the real widget)."""
        import argparse
        args = argparse.Namespace(screen=start, include_trials=False, exclude_trials=False,
                                  local_capable_shown=False)
        for k, v in flags.items():
            setattr(args, k, v)
        cwd = os.getcwd()
        os.chdir(self.workdir)
        self.addCleanup(os.chdir, cwd)
        # run_child(pause=True) waits on input("Press Enter to return…"); answer it at once.
        import builtins
        real_input = builtins.input
        builtins.input = lambda *a, **k: ""
        self.addCleanup(setattr, builtins, "input", real_input)

        async def main():
            app = self.sp.Picker(start, args)
            app.suspend = contextlib.nullcontext
            async with app.run_test(size=(120, 50), notifications=notifications) as pilot:
                h = PilotHelper(self, app, pilot)
                await h.settle()
                await scenario(app, pilot, h)
            # 0.53.0: stop and join the daemon background threads BEFORE the tempdir cleanup
            # (addCleanup) runs — a live stats thread racing rmtree was the Errno 66 flake.
            app.stop_background()
            return app
        return asyncio.run(main())


class PilotHelper:
    """Small vocabulary over the pilot: wait for state, read labels, move to a row by id."""

    def __init__(self, case, app, pilot):
        self.case, self.app, self.pilot = case, app, pilot

    async def settle(self, secs=1.5):
        """Let background inventory loads land (they post back via call_from_thread).
        0.57.3 (waypoint recurring-pty-gate-flakes): the settle window is load-scaled like
        the other PTY waits — a fixed 1.5 s under gate load cut scenarios off mid-load and
        produced the pass/fail flips on pristine main."""
        secs *= loadscale.current_scale()
        end = time.time() + secs
        while time.time() < end:
            await self.pilot.pause(0.1)
            if not getattr(self.app, "_loading", set()):
                break
        await self.pilot.pause(0.2 * loadscale.current_scale())

    async def press(self, *keys, gap=0.15):
        for k in keys:
            await self.pilot.press(k)
            await self.pilot.pause(gap)

    def title(self):
        from textual.widgets import Static
        return str(self.app.query_one("#title", Static).render())

    def status(self):
        from textual.widgets import Static
        return str(self.app.query_one("#status", Static).render())

    def labels(self, which="actions"):
        from textual.widgets import OptionList
        ol = self.app.query_one(f"#{which}", OptionList)
        return [_norm(str(ol.get_option_at_index(i).prompt)) for i in range(ol.option_count)]

    def text(self):
        return "\n".join([self.title(), *self.labels("actions"), *self.labels("rows"), self.status()])

    def panel(self):
        """The open ConfirmPanel (a modal screen), or None. Its widgets live on their own
        screen, so app.query_one — which searches the ACTIVE screen — cannot see the main
        list while it is open; read the panel through this instead."""
        scr = self.app.screen
        return scr if type(scr).__name__ == "ConfirmPanel" else None

    def panel_text(self):
        from textual.widgets import OptionList, Static
        p = self.panel()
        if p is None:
            return ""
        ol = p.query_one("#cp-choices", OptionList)
        sl = p.query_one("#cp-pick", OptionList)
        return "\n".join([str(p.query_one("#cp-question", Static).render()),
                          str(p.query_one("#cp-detail", Static).render()),
                          # the RENDERED text, not the prompt: a str prompt "[x] a" is parsed
                          # as markup and draws " a" (user 2026-10-16 saw blank ticks), while
                          # str(prompt) still read "[x] a" and the test passed.
                          *(sl._get_visual(sl.get_option_at_index(i)).plain for i in range(sl.option_count)),
                          *(str(ol.get_option_at_index(i).prompt) for i in range(ol.option_count))])

    async def wait_panel(self, needle, secs=8):
        await self.wait_for(lambda: needle in self.panel_text(), f"panel showing {needle!r}", secs)

    def screen(self):
        return type(self.app.screen_model).__name__

    async def wait_for(self, pred, what, secs=8):
        secs *= loadscale.current_scale()                     # waypoint pty-litellm-venv-tests-flake: load-scaled
        end = time.time() + secs
        while time.time() < end:
            if pred():
                return
            await self.pilot.pause(0.1)
        self.case.fail(f"timed out waiting for {what}; screen={self.screen()}\n{self.text()}")

    async def wait_text(self, needle, secs=8):
        await self.wait_for(lambda: _norm(needle) in self.text(), repr(needle), secs)

    async def wait_screen(self, name, secs=8):
        await self.wait_for(lambda: self.screen() == name, f"screen {name}", secs)

    async def expand_settings(self, secs=8):
        """Open BOTH collapsed harmonica groups (0.47.2 waypoint picker-collapsed-settings-
        group; 0.48.0: "Model settings" and "Advanced" are both folded by default)."""
        from textual.widgets import OptionList
        for header in ("▸ Model settings", "▸ Advanced"):
            await self.wait_text(header, secs)
            ol = self.app.query_one("#actions", OptionList)
            for i in range(ol.option_count):
                if header in str(ol.get_option_at_index(i).prompt):
                    ol.highlighted = i
                    break
            await self.pilot.press("enter")
            await self.wait_text(header.replace("▸", "▾"), secs)

    async def goto_row(self, kind, row_id, max_steps=60):
        """Move down until the highlighted row is (kind, row_id), opening its group if needed.
        Navigation by IDENTITY, never by counting key presses."""
        for _ in range(max_steps):
            h = self.app._highlighted()
            if h == (kind, row_id):
                return
            await self.press("down", gap=0.05)
        self.case.fail(f"never reached {kind}:{row_id}; last highlight {self.app._highlighted()}")

    async def open_group(self, group_id):
        acc = self.app.screen_model.accordion
        if acc.open_group != group_id:
            await self.goto_row("group", group_id)
            await self.press("enter")


def action_by_key(app, key):
    """The Action for a shortcut key on the current screen."""
    return next(a for a in app.action_ids if a.key == key)


def assert_glyphs_for(case, text, a):
    """Knob branch (0.56.x): a binary two-choice row renders the sliding knob (●/○ on its
    track) with NO ❮❯; other cycle rows keep ❮…❯ around the value; plain rows have neither.
    Imports the render rule itself (session_picker._is_binary) — never a re-typed copy."""
    from session_picker import _is_binary
    if a.step is None:
        case.assertNotIn("❮", text, f"plain row {a.key} gained ❮: {text!r}")
        case.assertNotIn("❯", text, f"plain row {a.key} gained ❯: {text!r}")
    elif _is_binary(a):
        case.assertTrue("●" in text or "○" in text,
                        f"knob row {a.key} missing knob glyph: {text!r}")
        case.assertNotIn("❮", text, f"binary toggle {a.key} must not render ❮: {text!r}")
        case.assertNotIn("❯", text, f"binary toggle {a.key} must not render ❯: {text!r}")
    else:
        case.assertIn("❮", text, f"cycle row {a.key} missing ❮: {text!r}")
        case.assertIn("❯", text, f"cycle row {a.key} missing ❯: {text!r}")
        if ": " in text:
            case.assertGreater(text.index("❮"), text.rindex(": "),
                               f"❮ must sit before the value, not the row: {text!r}")
        case.assertLess(text.index("❮"), text.rindex("❯"), text)


@unittest.skipUnless(VENV_PY.exists(), "picker venv missing: run install/setup-session-picker.sh")
class PTYCase(_StubbedEnv):
    """The real binary in a pseudo-terminal, for terminal-edge behaviour only."""

    def setUp(self):
        super().setUp()
        self.env = dict(os.environ, **self.env, TERM="xterm-256color", COLUMNS="100", LINES="40")
        self.env.pop("NO_COLOR", None)

    def spawn(self, *args, entry=None):
        cmd = entry or [str(ROOT / "bin/session-picker"), *args]
        pid, fd = pty.fork()
        if pid == 0:
            os.chdir(self.workdir)
            os.execve(cmd[0], cmd, self.env)
        self.pid, self.fd, self.buf = pid, fd, ""
        self.addCleanup(self._reap)
        return fd

    def _reap(self):
        try:
            os.kill(self.pid, signal.SIGKILL)
        except ProcessLookupError:
            pass
        try:
            os.waitpid(self.pid, 0)
        except ChildProcessError:
            pass

    def wait_until(self, pred, secs=10, what="condition"):
        """Condition-based wait (0.56.7 L2): pump the pty until pred() is true, else fail with
        the screen tail. Replaces fixed pump(N) sleeps on the flaky terminal paths."""
        end = time.time() + secs * loadscale.current_scale()
        while time.time() < end:
            if pred():
                return
            self.pump(0.1)
        self.fail(f"never saw {what} within {secs}s; screen tail: {self.screen()[-400:]}")

    def pump(self, secs=0.4):
        end = time.time() + secs
        while time.time() < end:
            r, _, _ = select.select([self.fd], [], [], 0.05)
            if r:
                try:
                    self.buf += os.read(self.fd, 65536).decode("utf-8", "replace")
                except OSError:
                    return

    def screen(self):
        return ANSI.sub("", self.buf)

    def wait_for(self, text, secs=15):
        secs *= loadscale.current_scale()                     # load-scaled PTY wait
        end = time.time() + secs
        while time.time() < end:
            self.pump(0.2)
            if text in self.screen():
                return
        self.fail(f"never saw {text!r}; tail:\n{self.screen()[-1500:]}")

    def send(self, *keys, gap=0.25):
        gap *= loadscale.current_scale()                      # key-processing gap scales with load too
        for k in keys:
            os.write(self.fd, str(KEYS.get(k, k)).encode())
            self.pump(gap)

    def exit_code(self, secs=10):
        secs *= loadscale.current_scale()
        end = time.time() + secs
        while time.time() < end:
            self.pump(0.1)
            pid, status = os.waitpid(self.pid, os.WNOHANG)
            if pid:
                return os.waitstatus_to_exitcode(status)
        self.fail("picker did not exit")
