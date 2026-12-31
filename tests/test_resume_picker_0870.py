#!/usr/bin/env python3
"""Task 4 (picker half): the resume flow through the REAL picker — panel first,
relaunch launches with the resume args, Pick preselects the last model, Escape
cancels, and a second pick from the same picker is a plain new session.

Runs under the picker venv's python (PilotCase skips without textual).
Assertions read the RENDERED DOM (memory textual-optionlist-highlight-reset) and
the launcher argv the stub launchers recorded to PICKER_LOG.
"""
import json
import os
import sys
import time
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "tests"))
from picker_harness import PilotCase  # noqa: E402


SID = "8f14e45f-ceea-413a-b85b-e2b6e9b1a0aa"
INFO = {
    "session_id": SID,
    "path": f"/tmp/sessions/{SID}.jsonl",
    "title": "Fix the resume flow",
    "kind": "free_api",
    "model_alias": "nvidia-a",          # a row in the harness REMOTE_INV stub
    "display": "NVIDIA A",              # the stub's display column
    "effort": "max",
    "lane": "remote",
    "other_cwd": None,
}
ARGS = ["--resume", SID]


def _resume_env(info=None, args=None):
    return {"CSL_RESUME_INFO": json.dumps(info or INFO),
            "CSL_CLAUDE_ARGS": json.dumps(ARGS if args is None else args)}


class ResumePickerTests(PilotCase):
    def _arm(self, info=None, args=None):
        for k, v in _resume_env(info, args).items():
            os.environ[k] = v
            self.addCleanup(os.environ.pop, k, None)

    async def _panel(self, app):
        return app.screen

    # load_sensitive: drives the real picker in pilot/PTY processes (0.92.1 gate flaked this family at load ~21-27)
    @pytest.mark.load_sensitive
    def test_panel_first_screen(self):
        self._arm()
        self.run_picker(self._scenario_panel)

    async def _scenario_panel(self, app, pilot, h):
        import session_picker as sp
        panel = await self._panel(app)
        assert isinstance(panel, sp.ConfirmPanel), type(panel).__name__
        # RENDERED text, not the model's string field (a rewording that never reaches
        # the screen would pass a model-level assert)
        question = app.screen.query_one("#cp-question")
        assert '↻ Resume "Fix the resume flow"' in str(question.renderable)
        assert "last ran on NVIDIA A @ max" in str(
            app.screen.query_one("#cp-detail").renderable)
        choices = [str(o.prompt) for o in app.screen.query_one("#cp-choices").options]
        assert choices == ["Relaunch on NVIDIA A @ max", "Pick another model…", "Cancel"]

    # load_sensitive: drives the real picker in pilot/PTY processes (0.92.1 gate flaked this family at load ~21-27)
    @pytest.mark.load_sensitive
    def test_relaunch_launches(self):
        self._arm()
        self.run_picker(self._scenario_relaunch)

    async def _scenario_relaunch(self, app, pilot, h):
        await h.settle()
        await pilot.press("enter")                       # panel default: Relaunch
        for _ in range(40):
            if self.launches():
                break
            await pilot.pause()
            time.sleep(0.05)
        launches = self.launches()
        launches = self.launches()
        assert launches, "nothing launched after Relaunch"
        argv = launches[-1]["argv"]
        # exact: effort rides the relaunch (a drop-effort mutation must fail here)
        assert "--effort" in argv and argv[argv.index("--effort") + 1] == "max", argv
        assert argv[argv.index("--effort") + 2] == "nvidia-a", argv
        assert "--resume" in argv and argv[argv.index("--resume") + 1] == SID, argv

    # load_sensitive: drives the real picker in pilot/PTY processes (0.92.1 gate flaked this family at load ~21-27)
    @pytest.mark.load_sensitive
    def test_pick_preselects(self):
        self._arm()
        self.run_picker(self._scenario_pick)

    async def _scenario_pick(self, app, pilot, h):
        await h.settle()
        await pilot.press("down")                        # panel: move to "Pick"
        await pilot.press("enter")
        for _ in range(40):
            if isinstance(app.screen_model, self.m.RemoteScreen):
                break
            await pilot.pause()
            time.sleep(0.05)
        assert isinstance(app.screen_model, self.m.RemoteScreen), type(app.screen_model).__name__
        banner = " ".join(app.state_notices)
        assert '↻ Resuming "Fix the resume flow"' in banner, app.state_notices
        assert "last ran on NVIDIA A @ max" in banner, app.state_notices
        rows = app.screen.query_one("#rows")
        assert rows.highlighted is not None, "no preselected row after Pick"
        option = rows.get_option_at_index(rows.highlighted)
        assert option.id == "i:nvidia-a", option   # item rows are prefixed (groups: g:<id>)

    # load_sensitive: drives the real picker in pilot/PTY processes (0.92.1 gate flaked this family at load ~21-27)
    @pytest.mark.load_sensitive
    def test_escape_cancels(self):
        self._arm()
        self.run_picker(self._scenario_escape)

    async def _scenario_escape(self, app, pilot, h):
        await h.settle()
        self.exited = False
        await pilot.press("escape")
        for _ in range(20):
            if not app.is_running:
                self.exited = True
                break
            await pilot.pause()
            time.sleep(0.05)
        # spec §3: "Cancel exits csl with nothing launched" — and the resume args
        # must not survive into any later launch (the escape-then-pick leak).
        assert self.exited, "Cancel must exit the picker"
        assert self.launches() == [], "Escape must not launch anything"
        assert "CSL_CLAUDE_ARGS" not in os.environ, "resume args must not survive Cancel"

    # load_sensitive: drives the real picker in pilot/PTY processes (0.92.1 gate flaked this family at load ~21-27)
    @pytest.mark.load_sensitive
    def test_back_to_home_keeps_resume(self):
        self._arm()
        self.run_picker(self._scenario_back_home)

    async def _scenario_back_home(self, app, pilot, h):
        await h.settle()
        await pilot.press("down")                        # panel: Pick
        await pilot.press("enter")
        for _ in range(40):
            if isinstance(app.screen_model, self.m.RemoteScreen):
                break
            await pilot.pause()
            time.sleep(0.05)
        await pilot.press("b")                           # back to Home
        for _ in range(20):
            if isinstance(app.screen_model, self.m.HomeScreen):
                break
            await pilot.pause()
            time.sleep(0.05)
        banner = " ".join(app.state_notices)
        assert '↻ Resuming "Fix the resume flow"' in banner, app.state_notices
        # background --models/--inventory prefetch calls are legitimate; what must
        # NOT happen is a SESSION launch (with or without the resume args) on `b`
        for rec in self.launches():
            argv = rec.get("argv") or []
            if "--models" in argv or "--inventory" in argv:
                continue
            assert False, f"b launched a session: {argv}"

    # load_sensitive: drives the real picker in pilot/PTY processes (0.92.1 gate flaked this family at load ~21-27)
    @pytest.mark.load_sensitive
    def test_second_launch_is_plain(self):
        self._arm()
        self.run_picker(self._scenario_second)

    async def _scenario_second(self, app, pilot, h):
        await h.settle()
        await pilot.press("enter")                       # resume launch #1
        for _ in range(40):
            if self.launches():
                break
            await pilot.pause()
            time.sleep(0.05)
        await pilot.press("r")                           # pick again from the same picker
        for _ in range(20):
            if isinstance(app.screen_model, self.m.RemoteScreen):
                break
            await pilot.pause()
            time.sleep(0.05)
        await pilot.press("enter")                       # launch the highlighted row
        for _ in range(40):
            if len(self.launches()) >= 2:
                break
            await pilot.pause()
            time.sleep(0.05)
        launches = self.launches()
        assert len(launches) >= 2, launches
        second = launches[1]["argv"]
        assert "--resume" not in second and SID not in second, second


class CommandForResumeArgsTests(PilotCase):
    """The resume args reach BOTH lanes' command_for exactly once, survive a JSON
    round trip (a name with spaces), and are gone after the first call — a second
    pick from the same picker builds a plain command."""

    def _cf(self, lane, argv):
        import session_picker as sp
        req = self.m.LaunchRequest(lane=lane, argv=argv, env={}, selected_id=argv[1])
        return sp.command_for(req)

    # load_sensitive: drives the real picker in pilot/PTY processes (0.92.1 gate flaked this family at load ~21-27)
    @pytest.mark.load_sensitive
    def test_command_for_appends_once_local(self):
        os.environ["CSL_CLAUDE_ARGS"] = json.dumps(ARGS)
        self.addCleanup(os.environ.pop, "CSL_CLAUDE_ARGS", None)
        first = self._cf("local", ["x", "nvidia-a", "max"])
        assert "--resume" in first and SID in first, first
        second = self._cf("local", ["x", "nvidia-a", "max"])
        assert "--resume" not in second, second

    # load_sensitive: drives the real picker in pilot/PTY processes (0.92.1 gate flaked this family at load ~21-27)
    @pytest.mark.load_sensitive
    def test_command_for_appends_once_remote(self):
        os.environ["CSL_CLAUDE_ARGS"] = json.dumps(ARGS)
        self.addCleanup(os.environ.pop, "CSL_CLAUDE_ARGS", None)
        first = self._cf("remote", ["x", "nvidia-a", "max"])
        assert "--resume" in first and SID in first, first
        second = self._cf("remote", ["x", "nvidia-a", "max"])
        assert "--resume" not in second, second

    # load_sensitive: drives the real picker in pilot/PTY processes (0.92.1 gate flaked this family at load ~21-27)
    @pytest.mark.load_sensitive
    def test_args_with_space_roundtrip(self):
        named = ["--name", "my restart", "--resume", SID]
        os.environ["CSL_CLAUDE_ARGS"] = json.dumps(named)
        self.addCleanup(os.environ.pop, "CSL_CLAUDE_ARGS", None)
        cmd = self._cf("remote", ["x", "nvidia-a", "max"])
        i = cmd.index("--name")
        assert cmd[i + 1] == "my restart", cmd
        assert SID in cmd, cmd