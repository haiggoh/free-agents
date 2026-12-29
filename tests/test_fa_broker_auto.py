#!/usr/bin/env python3
"""fa_broker_auto.check: automatic broker setup from hooks (plan 2026-12-28-broker-auto-setup-and-restart, Task 4).
Everything is scratch: a temp configLibrary, a temp state dir, a recording spawn — nothing real is started."""

from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO / "bin"))
import fa_broker_auto as fa  # noqa: E402
import fa_broker_agent as ag  # noqa: E402

VERSION = (REPO / "VERSION").read_text().strip()


@pytest.fixture
def box(tmp_path, monkeypatch):
    lib = tmp_path / "configLibrary"
    lib.mkdir()
    (lib / "_meta.json").write_text(json.dumps({"appliedId": "d", "entries": [{"id": "d", "name": "Default"}]}))
    state = tmp_path / "state"
    state.mkdir()
    monkeypatch.setenv("FA_BROKER_AUTO", "1")
    monkeypatch.setenv("FA_BROKER_CONFIG_LIBRARY", str(lib))
    monkeypatch.setenv("FA_BROKER_STATE_DIR", str(state))
    monkeypatch.setenv("HOME", str(tmp_path))  # agent plist + runner paths resolve under the scratch home
    monkeypatch.setattr(fa, "_paid_default_usable", lambda: True)
    calls: list[list[str]] = []
    return {"lib": lib, "state": state, "calls": calls, "spawn": lambda argv, log: calls.append(list(argv))}


def _agent_current(state: Path) -> None:
    ag.plist_path().parent.mkdir(parents=True, exist_ok=True)
    ag.plist_path().write_text("<plist/>")
    ag.runner_path().write_text(ag.RUNNER_TEMPLATE)


def _set_up(box, running: str | None = VERSION) -> None:
    _agent_current(box["state"])
    (box["state"] / "profile.json").write_text('{"id": "b", "key_sha": "x"}')
    (box["state"] / "state.json").write_text('{"port": 4135}')
    (box["state"] / "runtime.json").write_text(json.dumps({"version": running} if running else {}))


def _verbs(calls):
    return [c[1] if c[0].endswith("fa-broker") else Path(c[1]).name for c in calls]


def test_a_fresh_machine_gets_the_agent_and_a_queued_profile(box):
    msg = fa.check(spawn=box["spawn"], now=1000.0)
    assert _verbs(box["calls"]) == ["install-agent", "install-profile"]
    assert box["calls"][1][-1] == "--when-closed", "the profile is never written while Desktop runs"
    assert "keep-alive" in msg and "Desktop is closed" in msg


def test_a_set_up_current_broker_does_nothing(box):
    _set_up(box)
    assert fa.check(spawn=box["spawn"], now=1000.0) == "" and box["calls"] == []


def test_an_older_running_broker_is_restarted_when_idle_once_per_window(box):
    _set_up(box, running="0.0.1")
    msg = fa.check(spawn=box["spawn"], now=1000.0)
    assert box["calls"] == [["/bin/bash", str(REPO / "bin" / "fa-broker-restart.sh"), "--if-stale", "--wait-idle", "600"]]
    assert "once it is idle" in msg
    assert fa.check(spawn=box["spawn"], now=1100.0) == "" and len(box["calls"]) == 1, "throttled inside the window"
    fa.check(spawn=box["spawn"], now=1000.0 + fa.THROTTLE_S + 1)
    assert len(box["calls"]) == 2


def test_a_pre_version_runtime_counts_as_older(box):
    _set_up(box, running=None)
    fa.check(spawn=box["spawn"], now=1000.0)
    assert _verbs(box["calls"]) == ["fa-broker-restart.sh"]


def test_a_stale_runner_is_rewritten_by_install_agent(box):
    _set_up(box)
    ag.runner_path().write_text("#!/usr/bin/env bash\nexec python3 old\n")
    fa.check(spawn=box["spawn"], now=1000.0)
    assert _verbs(box["calls"]) == ["install-agent"]


def test_a_pending_profile_is_retried(box):
    _set_up(box)
    (box["state"] / "profile-pending").touch()
    fa.check(spawn=box["spawn"], now=1000.0)
    assert _verbs(box["calls"]) == ["install-profile"]


def test_no_desktop_or_an_unusable_default_or_opt_out_does_nothing(box, monkeypatch):
    (box["lib"] / "_meta.json").unlink()
    assert fa.check(spawn=box["spawn"], now=1000.0) == "" and box["calls"] == []
    (box["lib"] / "_meta.json").write_text("{}")
    monkeypatch.setattr(fa, "_paid_default_usable", lambda: False)
    assert fa.check(spawn=box["spawn"], now=1000.0) == "" and box["calls"] == [], "never an agent that crash-loops"
    monkeypatch.setattr(fa, "_paid_default_usable", lambda: True)
    monkeypatch.setenv("FA_BROKER_AUTO", "0")
    assert fa.check(spawn=box["spawn"], now=1000.0) == "" and box["calls"] == []


def test_the_per_prompt_path_only_restarts_and_costs_one_stat_inside_the_window(box, monkeypatch):
    _set_up(box, running="0.0.1")
    (box["state"] / "profile-pending").touch()
    fa.check(spawn=box["spawn"], now=1000.0, staleness_only=True)
    assert _verbs(box["calls"]) == ["fa-broker-restart.sh"], "per prompt: never the agent or the profile"
    opened: list[str] = []
    real_read = Path.read_text
    monkeypatch.setattr(Path, "read_text", lambda self, *a, **k: (opened.append(self.name), real_read(self, *a, **k))[1])
    real_is_file = Path.is_file
    monkeypatch.setattr(Path, "is_file", lambda self: (opened.append("stat:" + self.name), real_is_file(self))[1])
    assert fa.check(spawn=box["spawn"], now=1100.0, staleness_only=True) == ""
    assert opened == ["stat:fa_broker.py"], "inside the window: the portable-build probe and the marker stat, nothing else"


def test_the_session_start_hook_prints_one_system_message_and_is_fail_open(box, tmp_path):
    hook = REPO / "hooks" / "broker-setup.py"
    env = {k: v for k, v in __import__("os").environ.items()}
    env["FA_BROKER_AUTO"] = "0"
    r = subprocess.run([sys.executable, str(hook)], input="{}", env=env, capture_output=True, text=True, timeout=10)
    assert (r.returncode, r.stdout) == (0, "")
    r = subprocess.run([sys.executable, str(hook), "--help"], capture_output=True, text=True, timeout=10)
    assert r.returncode == 0 and "SessionStart" in r.stdout
    r = subprocess.run([sys.executable, str(hook), "--bogus"], capture_output=True, text=True, timeout=10)
    assert r.returncode == 2


def test_the_runner_writes_a_pending_profile_before_it_runs_the_broker():
    lines = ag.RUNNER_TEMPLATE.splitlines()
    i = next(n for n, ln in enumerate(lines) if "install-profile --when-closed" in ln)
    j = next(n for n, ln in enumerate(lines) if ln.startswith("exec python3") and ln.endswith(" run"))
    assert i < j and lines[i].rstrip().endswith("|| true"), "a failed profile write must never stop the broker"


def test_a_paid_tier_move_is_announced_once_at_session_start(box):
    _set_up(box)
    (box["state"] / "paid-notice.txt").write_text("opus now serves Claude Opus 5.6 (was Claude Opus 5.5)\n")
    assert "opus now serves Claude Opus 5.6" in fa.check(spawn=box["spawn"], now=1000.0)
    assert fa.check(spawn=box["spawn"], now=1000.0) == "", "shown once"


# M1 review (GLM 5.3, 2026-12-28): a gate for the agent/profile must never stop the restart of an older broker

def test_an_unusable_default_still_lets_an_older_broker_be_restarted(box, monkeypatch):
    _set_up(box, running="0.0.1")
    ag.plist_path().unlink()  # the agent needs an install...
    monkeypatch.setattr(fa, "_paid_default_usable", lambda: False)  # ...which an unusable Default forbids
    fa.check(spawn=box["spawn"], now=1000.0)
    assert _verbs(box["calls"]) == ["fa-broker-restart.sh"], "no agent install, but the running broker is still upgraded"


def test_no_desktop_still_lets_an_older_broker_be_restarted(box):
    _set_up(box, running="0.0.1")
    (box["lib"] / "_meta.json").unlink()
    fa.check(spawn=box["spawn"], now=1000.0)
    assert _verbs(box["calls"]) == ["fa-broker-restart.sh"]


def test_a_tier_notice_survives_a_failed_unlink(box, monkeypatch):
    import fa_broker_paid as fbp
    (box["state"] / "paid-notice.txt").write_text("opus now serves Claude Opus 5.6 (was Claude Opus 5.5)\n")
    real_unlink = Path.unlink

    def refuse(self, *a, **k):
        if self.name == "paid-notice.txt":
            raise PermissionError("read-only")
        return real_unlink(self, *a, **k)

    monkeypatch.setattr(Path, "unlink", refuse)
    assert "Claude Opus 5.6" in fbp.take_tier_notice(box["state"]), "a notice read but not cleared is still shown"
