"""The broker keeps Desktop's availableModels allow-list in step with the free routes it serves
(user 2026-12-29, "Broker setup adds them": every "· NVIDIA"/"· local" row was greyed out because
~/.claude/settings.json allowed only haiku/opus/sonnet/...)."""
from __future__ import annotations

import json
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO / "bin"))
import fa_broker_allowlist as al  # noqa: E402

USER = ["haiku", "opus", "sonnet", "gpt-astra", "gpt-astra[1m]"]


def _settings(tmp_path, data) -> Path:
    p = tmp_path / "settings.json"
    p.write_text(json.dumps(data, indent=2) + "\n")
    return p


def test_free_routes_are_added_and_the_users_entries_kept(tmp_path):
    p = _settings(tmp_path, {"availableModels": USER, "theme": "dark"})
    msg = al.sync(p, ["claude-free-bbbb0002", "claude-free-aaaa0001"], env={})
    data = json.loads(p.read_text())
    assert data["availableModels"] == USER + ["claude-free-aaaa0001", "claude-free-bbbb0002"]
    assert data["theme"] == "dark", "an unrelated setting was lost"
    assert msg and "2" in msg


def test_stale_free_routes_are_pruned_but_only_the_brokers_own(tmp_path):
    p = _settings(tmp_path, {"availableModels": USER + ["claude-free-dead0000"]})
    al.sync(p, ["claude-free-aaaa0001"], env={})
    assert json.loads(p.read_text())["availableModels"] == USER + ["claude-free-aaaa0001"]


def test_no_allow_list_means_nothing_is_restricted_and_nothing_is_written(tmp_path):
    p = _settings(tmp_path, {"theme": "dark"})
    before = p.read_text()
    assert al.sync(p, ["claude-free-aaaa0001"], env={}) is None
    assert p.read_text() == before


def test_an_unchanged_list_is_not_rewritten(tmp_path):
    p = _settings(tmp_path, {"availableModels": USER + ["claude-free-aaaa0001"]})
    mtime = p.stat().st_mtime_ns
    assert al.sync(p, ["claude-free-aaaa0001"], env={}) is None
    assert p.stat().st_mtime_ns == mtime
    assert not list(tmp_path.glob("settings.json.bak-*"))


def test_every_change_leaves_a_backup_first(tmp_path):
    p = _settings(tmp_path, {"availableModels": USER})
    original = p.read_text()
    al.sync(p, ["claude-free-aaaa0001"], env={})
    backups = list(tmp_path.glob("settings.json.bak-*"))
    assert len(backups) == 1 and backups[0].read_text() == original


def test_the_opt_out_leaves_the_file_alone(tmp_path):
    p = _settings(tmp_path, {"availableModels": USER})
    before = p.read_text()
    assert al.sync(p, ["claude-free-aaaa0001"], env={"FA_BROKER_ALLOWLIST": "0"}) is None
    assert p.read_text() == before


def test_an_unreadable_settings_file_is_left_alone_and_never_raises(tmp_path):
    p = tmp_path / "settings.json"
    p.write_text("{ not json")
    assert al.sync(p, ["claude-free-aaaa0001"], env={}) is None
    assert p.read_text() == "{ not json"


def test_the_settings_path_follows_claude_config_dir(tmp_path):
    assert al.settings_path({"CLAUDE_CONFIG_DIR": str(tmp_path)}) == tmp_path / "settings.json"
