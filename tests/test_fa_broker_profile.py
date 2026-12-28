#!/usr/bin/env python3
"""fa_broker_profile: the broker is written as its OWN Desktop profile; Default and appliedId never change
(plan 2026-12-28 Task 3, D1-D4). Temp libraries only — the live configLibrary is never touched."""

from __future__ import annotations

import hashlib
import json
import sys
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO / "bin"))
import fa_broker_profile as fp  # noqa: E402

DEFAULT_ID = "4196162b-1a08-480e-b0eb-6bf262342eeb"
SECRET = "synthetic-broker-key-" + "z" * 20
ENTRY = {"inferenceGatewayBaseUrl": "http://127.0.0.1:4135", "inferenceGatewayApiKey": SECRET}


def _lib(tmp: Path, with_broker: bool = False) -> Path:
    lib = tmp / "configLibrary"
    lib.mkdir()
    (lib / f"{DEFAULT_ID}.json").write_text(json.dumps({"inferenceGatewayBaseUrl": "https://paid.example"}))
    rows = [{"id": DEFAULT_ID, "name": "Default"}]
    if with_broker:
        rows.append({"id": "b-1", "name": fp.PROFILE_NAME})
        (lib / "b-1.json").write_text("{}")
    (lib / "_meta.json").write_text(json.dumps({"appliedId": DEFAULT_ID, "entries": rows}))
    (lib / "_meta.json").chmod(0o600)
    return lib


def _shas(lib: Path, skip=()) -> dict:
    return {p.name: hashlib.sha256(p.read_bytes()).hexdigest() for p in sorted(lib.iterdir())
            if p.name not in skip and ".bak-" not in p.name}


def _off():
    return False


def test_a_new_profile_adds_one_file_and_one_meta_row_and_nothing_else(tmp_path):
    lib = _lib(tmp_path)
    before = _shas(lib, skip=("_meta.json",))
    res = fp.install(lib, ENTRY, running=_off, stamp="T")
    meta = json.loads((lib / "_meta.json").read_text())
    assert meta["appliedId"] == DEFAULT_ID, "D2: appliedId never changes"
    assert meta["entries"][0] == {"id": DEFAULT_ID, "name": "Default"}
    assert meta["entries"][1] == {"id": res["id"], "name": fp.PROFILE_NAME} and len(meta["entries"]) == 2
    after = _shas(lib, skip=("_meta.json", f"{res['id']}.json"))
    assert after == before, "D1: no other profile file changed"
    written = lib / f"{res['id']}.json"
    assert json.loads(written.read_text()) == ENTRY and (written.stat().st_mode & 0o777) == 0o600
    assert (lib / "_meta.json").stat().st_mode & 0o777 == 0o600
    assert (lib / "_meta.json.bak-T").exists()


def test_an_existing_profile_is_updated_in_place_and_meta_is_left_alone(tmp_path):
    lib = _lib(tmp_path, with_broker=True)
    meta_before = (lib / "_meta.json").read_bytes()
    res = fp.install(lib, ENTRY, running=_off, stamp="T")
    assert res["id"] == "b-1" and not res["new"]
    assert (lib / "_meta.json").read_bytes() == meta_before
    assert (lib / "b-1.json.bak-T").read_text() == "{}"
    again = fp.install(lib, ENTRY, running=_off, stamp="U")
    assert again["writes"] == [] and not (lib / "b-1.json.bak-U").exists(), "idempotent: an equal entry writes nothing"


def test_refuses_while_desktop_runs_and_writes_nothing(tmp_path):
    lib = _lib(tmp_path)
    before = _shas(lib)
    with pytest.raises(fp.ProfileError, match="running"):
        fp.install(lib, ENTRY, running=lambda: True)
    assert _shas(lib) == before


def test_the_default_profile_can_never_be_the_target(tmp_path):
    lib = _lib(tmp_path)
    before = _shas(lib)
    with pytest.raises(fp.ProfileError, match="unaltered"):
        fp.install(lib, ENTRY, name="Default", running=_off)
    meta = json.loads((lib / "_meta.json").read_text())
    meta["entries"].append({"id": DEFAULT_ID, "name": fp.PROFILE_NAME})  # a broker row pointing at Default's id
    (lib / "_meta.json").write_text(json.dumps(meta))
    with pytest.raises(fp.ProfileError):
        fp.install(lib, ENTRY, running=_off)
    assert _shas(lib, skip=("_meta.json",)) == {k: v for k, v in before.items() if k != "_meta.json"}


def test_not_a_library_is_refused(tmp_path):
    with pytest.raises(fp.ProfileError, match="_meta.json"):
        fp.install(tmp_path, ENTRY, running=_off)


def test_errors_never_carry_the_key(tmp_path):
    lib = _lib(tmp_path)
    for kw in ({"running": lambda: True}, {"name": "Default", "running": _off}):
        with pytest.raises(fp.ProfileError) as exc:
            fp.install(lib, ENTRY, **kw)
        assert SECRET not in str(exc.value)


# -- CLI seam: the real `fa-broker install-profile` against a temp library (rule test-the-spawn-seam) --------------

def _cli_env(tmp: Path, lib: Path) -> dict:
    sys.path.insert(0, str(REPO / "tests"))
    from test_fa_broker_cli import base_env
    env = base_env(tmp)
    env["FA_BROKER_CONFIG_LIBRARY"] = str(lib)
    env["FA_BROKER_DESKTOP_PROCESS"] = "fa-no-such-desktop-process"
    return env


def _run(args, env):
    import subprocess
    return subprocess.run([str(REPO / "bin" / "fa-broker"), *args], capture_output=True, text=True, env=env, timeout=120)


def test_cli_install_profile_writes_the_broker_profile_only(tmp_path):
    lib = _lib(tmp_path)
    env = _cli_env(tmp_path, lib)
    before = _shas(lib, skip=("_meta.json",))
    dry = _run(["install-profile", "--dry-run"], env)
    assert dry.returncode == 0, dry.stderr
    assert _shas(lib, skip=("_meta.json",)) == before and len(json.loads((lib / "_meta.json").read_text())["entries"]) == 1
    proc = _run(["install-profile"], env)
    assert proc.returncode == 0, proc.stderr
    meta = json.loads((lib / "_meta.json").read_text())
    assert meta["appliedId"] == DEFAULT_ID and [r["name"] for r in meta["entries"]] == ["Default", fp.PROFILE_NAME]
    entry = json.loads((lib / f"{meta['entries'][1]['id']}.json").read_text())
    assert "inferenceModels" not in entry and entry["inferenceGatewayBaseUrl"].startswith("http://127.0.0.1:")
    key = (tmp_path / "state" / "broker.key").read_text().strip()
    assert entry["inferenceGatewayApiKey"] == key
    for out in (dry.stdout, dry.stderr, proc.stdout, proc.stderr):
        assert key not in out, "D4: the broker key is never printed"
    assert _shas(lib, skip=("_meta.json", f"{meta['entries'][1]['id']}.json")) == before
    assert not list((tmp_path / "state").glob(".install-entry-*")), "the temp render is removed"


def test_cli_install_profile_refuses_while_desktop_runs(tmp_path):
    import subprocess
    lib = _lib(tmp_path)
    env = _cli_env(tmp_path, lib)
    sleeper = subprocess.Popen(["sleep", "30"])
    try:
        env["FA_BROKER_DESKTOP_PROCESS"] = "sleep"  # a live process stands in for Desktop
        before = _shas(lib)
        proc = _run(["install-profile"], env)
    finally:
        sleeper.kill()
    assert proc.returncode == 3 and "running" in proc.stderr
    assert _shas(lib) == before


# -- M2 review (GLM 5.3 Flash, 2026-12-28) -------------------------------------------------------------------------

@pytest.mark.parametrize("bad_id", ["Default", "../escape", "./x", "", "a/b", ".hidden"])
def test_an_unusable_broker_row_id_is_refused_before_any_write(tmp_path, bad_id):
    lib = _lib(tmp_path)
    meta = json.loads((lib / "_meta.json").read_text())
    meta["entries"].append({"id": bad_id, "name": fp.PROFILE_NAME})
    (lib / "_meta.json").write_text(json.dumps(meta))
    before = _shas(lib)
    with pytest.raises(fp.ProfileError, match="unusable id"):
        fp.install(lib, ENTRY, running=_off, lock_dir=tmp_path)
    assert _shas(lib) == before and not (tmp_path / "escape.json").exists()


def test_a_broker_row_without_an_id_is_a_clean_refusal(tmp_path):
    lib = _lib(tmp_path)
    meta = json.loads((lib / "_meta.json").read_text())
    meta["entries"].append({"name": fp.PROFILE_NAME})
    (lib / "_meta.json").write_text(json.dumps(meta))
    with pytest.raises(fp.ProfileError):
        fp.install(lib, ENTRY, running=_off, lock_dir=tmp_path)


def test_a_symlinked_broker_file_is_refused(tmp_path):
    lib = _lib(tmp_path, with_broker=True)
    (lib / "b-1.json").unlink()
    (lib / "b-1.json").symlink_to(lib / f"{DEFAULT_ID}.json")
    before = _shas(lib)
    with pytest.raises(fp.ProfileError, match="plain file"):
        fp.install(lib, ENTRY, running=_off, lock_dir=tmp_path)
    assert _shas(lib) == before


def test_a_second_backup_in_the_same_second_keeps_the_first(tmp_path):
    lib = _lib(tmp_path, with_broker=True)
    fp.install(lib, {"v": 1}, running=_off, stamp="S", lock_dir=tmp_path)
    fp.install(lib, {"v": 2}, running=_off, stamp="S", lock_dir=tmp_path)
    assert (lib / "b-1.json.bak-S").read_text() == "{}"
    assert json.loads((lib / "b-1.json.bak-S-2").read_text()) == {"v": 1}


def test_desktop_starting_mid_install_stops_before_the_next_write(tmp_path):
    lib = _lib(tmp_path)
    calls = iter([False, True])  # free at the start, running before the first write
    before = _shas(lib)
    with pytest.raises(fp.ProfileError, match="started during the install"):
        fp.install(lib, ENTRY, running=lambda: next(calls), lock_dir=tmp_path)
    assert _shas(lib) == before


def test_a_failed_write_leaves_no_temp_file(tmp_path, monkeypatch):
    lib = _lib(tmp_path)
    monkeypatch.setattr(fp.os, "fsync", lambda fd: (_ for _ in ()).throw(OSError("disk full")))
    with pytest.raises(OSError):
        fp.install(lib, ENTRY, running=_off, lock_dir=tmp_path)
    assert not [p for p in lib.iterdir() if ".tmp-" in p.name], "a temp file holding the key was left behind"


def test_desktop_running_sees_a_live_process_by_executable_path(tmp_path):
    import subprocess
    sleeper = subprocess.Popen(["sleep", "30"])
    try:
        assert fp.desktop_running("sleep") is True
    finally:
        sleeper.kill()
    assert fp.desktop_running("fa-no-such-desktop-process") is False


def test_the_payload_reads_the_real_default_fixtures_keys():
    # finding 8: tie models_payload's assumed keys to the Default fixture, not to hand-written rows
    from fa_broker_routes import Route, models_payload
    fixture = json.loads((REPO / "tests" / "fixtures" / "default_entry.sample.json").read_text())
    rows = fixture["inferenceModels"]
    routes = [Route(name=m["name"], label=m["name"], kind="paid", upstream=m["name"], window=None) for m in rows]
    out = {m["id"]: m for m in models_payload(routes, rows)["data"]}
    for m in rows:
        if m.get("labelOverride"):
            assert out[m["name"]]["display_name"] == m["labelOverride"]
        if isinstance(m.get("supports1m"), bool):
            assert out[m["name"]]["supports_1m"] is m["supports1m"]
        if m.get("anthropicFamilyTier"):
            assert out[m["name"]]["anthropic_family_tier"] == m["anthropicFamilyTier"]
    assert any(m.get("anthropicFamilyTier") for m in rows), "the fixture must exercise the tier key"


# -- 2026-12-28 auto-setup plan, Task 3: Desktop seals the key in place; a deferred write -----------------------------

def _seal(lib: Path, pid: str) -> None:
    """What Desktop does while running (measured 14:57:05): the key field is replaced by an encrypted value."""
    p = lib / f"{pid}.json"
    e = json.loads(p.read_text())
    e["inferenceGatewayApiKey"] = "SEALED" + "x" * 204
    p.write_text(json.dumps(e))


def test_a_sealed_key_with_the_same_fingerprint_is_not_a_change(tmp_path):
    lib = _lib(tmp_path)
    rec = tmp_path / "profile.json"
    first = fp.install(lib, ENTRY, running=_off, lock_dir=tmp_path, record=rec)
    _seal(lib, first["id"])
    sealed = (lib / f"{first['id']}.json").read_bytes()
    again = fp.install(lib, ENTRY, running=_off, lock_dir=tmp_path, record=rec, stamp="Z")
    assert again["writes"] == [], "Desktop's sealing must not trigger a rewrite"
    assert (lib / f"{first['id']}.json").read_bytes() == sealed and not list(lib.glob("*.bak-Z*"))
    assert SECRET not in rec.read_text(), "the record holds a fingerprint, never the key"


def test_a_new_key_or_a_changed_field_is_a_change_even_when_sealed(tmp_path):
    lib = _lib(tmp_path)
    rec = tmp_path / "profile.json"
    first = fp.install(lib, ENTRY, running=_off, lock_dir=tmp_path, record=rec)
    _seal(lib, first["id"])
    rotated = dict(ENTRY, inferenceGatewayApiKey="rotated-key-" + "q" * 30)
    assert fp.install(lib, rotated, running=_off, lock_dir=tmp_path, record=rec)["writes"], "a rotated key rewrites"
    _seal(lib, first["id"])
    moved = dict(rotated, inferenceGatewayBaseUrl="http://127.0.0.1:4136")
    assert fp.install(lib, moved, running=_off, lock_dir=tmp_path, record=rec)["writes"], "a changed field rewrites"


def test_an_old_static_model_list_is_a_change(tmp_path):
    lib = _lib(tmp_path, with_broker=True)
    rec = tmp_path / "profile.json"
    (lib / "b-1.json").write_text(json.dumps(dict(ENTRY, inferenceModels=[{"name": "claude-sonnet"}])))
    res = fp.install(lib, ENTRY, running=_off, lock_dir=tmp_path, record=rec)
    assert res["writes"] and "inferenceModels" not in json.loads((lib / "b-1.json").read_text())


def test_when_closed_defers_while_desktop_runs_and_clears_the_marker_later(tmp_path):
    lib = _lib(tmp_path)
    pending = tmp_path / "profile-pending"
    before = _shas(lib)
    res = fp.install_when_closed(lib, ENTRY, running=lambda: True, lock_dir=tmp_path, pending=pending)
    assert res is None and pending.exists() and _shas(lib) == before
    res = fp.install_when_closed(lib, ENTRY, running=_off, lock_dir=tmp_path, pending=pending)
    assert res is not None and res["new"] and not pending.exists()


def test_cli_when_closed_defers_then_writes_and_a_sealed_rerun_writes_nothing(tmp_path):
    import subprocess
    lib = _lib(tmp_path)
    env = _cli_env(tmp_path, lib)
    sleeper = subprocess.Popen(["sleep", "30"])
    try:
        env["FA_BROKER_DESKTOP_PROCESS"] = "sleep"
        before = _shas(lib)
        proc = _run(["install-profile", "--when-closed"], env)
    finally:
        sleeper.kill()
    assert proc.returncode == 0 and "next time" in proc.stdout, proc.stderr
    assert _shas(lib) == before and (tmp_path / "state" / "profile-pending").exists()
    env["FA_BROKER_DESKTOP_PROCESS"] = "fa-no-such-desktop-process"
    proc = _run(["install-profile", "--when-closed"], env)
    assert proc.returncode == 0, proc.stderr
    assert not (tmp_path / "state" / "profile-pending").exists()
    pid = json.loads((lib / "_meta.json").read_text())["entries"][1]["id"]
    _seal(lib, pid)
    sealed = _shas(lib)
    proc = _run(["install-profile", "--when-closed"], env)
    assert proc.returncode == 0 and "0 file(s) written" in proc.stdout, proc.stdout
    assert _shas(lib) == sealed, "Desktop's sealed key is left alone"
    key = (tmp_path / "state" / "broker.key").read_text().strip()
    assert key not in (tmp_path / "state" / "profile.json").read_text()
