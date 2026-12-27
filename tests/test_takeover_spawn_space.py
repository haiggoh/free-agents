"""Tests for the spawn-space routing (route 1 phase 2, user 2026-12-21): FREE takeovers open
in the `free` Herdr space (the vendored kit gets --space free); keyswitched (paid) launches
stay in the source's space — no --space flag at all. The kit's SPAWN_SINK record carries only
the EFFECTIVE session argv, so these tests stub the kit with a recorder that writes its OWN
argv, and pin the assertion to the `open` invocation (the kit is also called for detect)."""
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO / "tests"))
sys.path.insert(0, str(REPO / "bin"))
from test_fa_takeover_auto import auto_env, ft, make_package  # noqa: E402
from test_takeover_paid import _paid_pkg  # noqa: E402

_RECORDER = ("#!/usr/bin/env bash\n"
             "printf '%s\\n' \"$*\" >> \"$SPAWN_ARGV_LOG\"\n"
             "echo 'SPAWNED herdr sink'\n")


def _recorder(tmp_path, monkeypatch):
    p = tmp_path / "spawn-recorder.sh"
    p.write_text(_RECORDER)
    p.chmod(0o755)
    log = tmp_path / "spawn-argv.log"
    monkeypatch.setenv("SPAWN_ARGV_LOG", str(log))
    monkeypatch.setattr(ft, "SPAWN_SH", p)
    return log


def _open_lines(log):
    return [ln for ln in log.read_text().splitlines() if ln.startswith("open ")]


def test_free_takeover_passes_space_free(tmp_path, monkeypatch):
    auto_env(tmp_path, monkeypatch, tmp_path / "sink.jsonl")
    log = _recorder(tmp_path, monkeypatch)
    pkg, _root = make_package(tmp_path)
    assert ft.main(["auto", pkg.takeover_id]) == 0
    opens = _open_lines(log)
    assert opens, "the kit's open was never invoked — the assertion below would be vacuous"
    assert any("--space free" in ln for ln in opens)


def test_paid_takeover_gets_no_space_flag(tmp_path, monkeypatch):
    pkg, *_ = _paid_pkg(tmp_path, monkeypatch)
    log = _recorder(tmp_path, monkeypatch)
    assert ft.main(["auto", pkg.takeover_id]) == 0
    opens = _open_lines(log)
    assert opens, "the kit's open was never invoked — the assertion below would be vacuous"
    assert not any("--space" in ln for ln in opens)
