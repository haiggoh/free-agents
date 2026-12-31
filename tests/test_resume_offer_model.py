"""Task 4 (model half): ResumeOffer copy + the csl wrong-folder pre-check.

No Textual here: resume_offer() is pure data (session_picker_model), and the
csl pre-check runs csl as a subprocess against a copied bin farm whose
session-picker is a stub — if the picker ever starts, the stub leaves a marker
and the test fails.
"""
import json
import os
import shutil
import subprocess
import sys
import uuid
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[1]
BIN = REPO / "bin"
sys.path.insert(0, str(BIN))

import session_picker_model as m  # noqa: E402

FIXTURE = Path(__file__).resolve().parent / "fixtures" / "resume" / "local.jsonl"


def launchable_info(**over):
    info = {"session_id": "8f14e45f", "title": "Fix the resume flow",
            "kind": "free_api", "model_alias": "nvidia-mistral-large4",
            "display": "Mistral Large 4 (Le Chonk)", "effort": "max",
            "lane": "remote", "other_cwd": None}
    info.update(over)
    return info


def yes(_lane, _alias):
    return True


def no(_lane, _alias):
    return False


def test_offer_launchable():
    offer = m.resume_offer(launchable_info(), yes)
    assert offer.question == '↻ Resume "Fix the resume flow"'
    assert offer.detail == "last ran on Mistral Large 4 (Le Chonk) @ max"
    assert offer.choices == [
        ("relaunch", "Relaunch on Mistral Large 4 (Le Chonk) @ max"),
        ("pick", "Pick another model…"),
        ("cancel", "Cancel"),
    ]
    assert (offer.lane, offer.alias, offer.effort) == ("remote", "nvidia-mistral-large4", "max")


def test_offer_paid():
    offer = m.resume_offer(
        launchable_info(kind="paid", model_alias=None, display="claude-opus-5-5", effort=None), no)
    assert offer.choices == [("pick", "Pick a model…"), ("cancel", "Cancel")]
    assert offer.detail == "last ran on claude-opus-5-5 (paid) — not available in csl"
    assert offer.lane == "remote"  # a paid session lands on the Remote list


@pytest.mark.parametrize("info_kwargs", [
    {"kind": "free_api", "model_alias": "retired-alias"},          # retired from catalog
    {"kind": "local", "lane": "local", "model_alias": "not-on-disk"},
    {"kind": "free_api", "model_alias": "keyless-alias", "lane": None},
])
def test_offer_unavailable_never_raises(info_kwargs):
    offer = m.resume_offer(launchable_info(**info_kwargs), no)
    assert [cid for cid, _ in offer.choices] == ["pick", "cancel"]
    assert offer.detail.endswith("— not available in csl"), offer.detail


def test_offer_skip_preselection():
    info = launchable_info(model_alias=None, display="Mistral Large 4 (Le Chonk)")
    offer = m.resume_offer(info, yes)  # launchable must NOT re-add relaunch from a hint
    assert offer.alias is None
    assert [cid for cid, _ in offer.choices] == ["pick", "cancel"]


def test_offer_never_raises_when_probe_fails():
    # the availability probe MUST NOT crash the resume question: a failing
    # roster read degrades to Pick / Cancel, never a stack trace
    def boom(_lane, _alias):
        raise RuntimeError("roster read failed")
    offer = m.resume_offer(launchable_info(), boom)
    assert [cid for cid, _ in offer.choices] == ["pick", "cancel"], offer
    assert offer.alias is None, offer
    assert offer.detail.endswith("— not available in csl"), offer.detail


def _bin_farm(tmp_path: Path) -> Path:
    """A copy of bin/ with session-picker replaced by a stub that leaves a marker."""
    repo = BIN.parent
    farm = tmp_path / "bin"
    shutil.copytree(BIN, farm)
    for extra in ("config", "lib", "hooks"):
        src = repo / extra
        if src.is_dir() and not (tmp_path / extra).exists():
            (tmp_path / extra).symlink_to(src, target_is_directory=True)
    stub = farm / "session-picker"
    stub.write_text("#!/usr/bin/env bash\ntouch \"$PICKER_MARKER\"\nexit 0\n")
    stub.chmod(0o755)
    return farm


def test_csl_wrong_folder(tmp_path):
    # The id lives under a FAKE projects root whose records say cwd=<sluga>;
    # csl runs from a different folder -> rc 2 before the picker starts, and the
    # stub session-picker must NOT run (its marker would fail the test).
    projects = tmp_path / "projects"
    slug = projects / "slug-a"
    slug.mkdir(parents=True)
    sid = str(uuid.uuid4())
    (slug / f"{sid}.jsonl").write_text(FIXTURE.read_text())

    workdir = tmp_path / "other folder"
    workdir.mkdir()
    marker = tmp_path / "PICKER_STARTED"
    env = {**os.environ,
           "FA_RESUME_PROJECTS_ROOT": str(projects),
           "PICKER_MARKER": str(marker),
           "PATH": f"{tmp_path / 'bin'}:{os.environ['PATH']}"}
    r = subprocess.run(
        ["bash", str(_bin_farm(tmp_path) / "csl"), "--resume", sid],
        capture_output=True, text=True, timeout=120, env=env, cwd=workdir)
    assert r.returncode == 2, (r.stdout[-600:], r.stderr[-600:])
    assert "run csl from there" in r.stderr, r.stderr[-600:]
    assert "/tmp/proj-a" in r.stderr, r.stderr[-600:]
    assert not marker.exists(), "csl started the picker despite the wrong-folder id"

def _fixture_in(workdir):
    """The local fixture, its records' cwd rewritten to `workdir` (a real path —
    macOS /tmp is a symlink, and resolve() compares against os.getcwd())."""
    return FIXTURE.read_text().replace("/tmp/proj-a", str(workdir))


def _csl_farm(tmp_path):
    """bin/ copy with session-picker replaced by a stub that DUMPS the resume env
    vars csl exports, plus recorders standing in for the launchers."""
    repo = BIN.parent
    farm = tmp_path / "bin"
    shutil.copytree(BIN, farm)
    for extra in ("config", "lib", "hooks"):
        src = repo / extra
        if src.is_dir() and not (tmp_path / extra).exists():
            (tmp_path / extra).symlink_to(src, target_is_directory=True)
    picker = farm / "session-picker"
    picker.write_text(
        "#!/usr/bin/env bash\n"
        "{ printf 'ARGS %s\\n' \"$*\"; } >>\"$DUMP\"\n"
        "printf 'CSL_CLAUDE_ARGS %s\\n' \"${CSL_CLAUDE_ARGS:-}\" >>\"$DUMP\"\n"
        "printf 'CSL_RESUME_INFO %s\\n' \"${CSL_RESUME_INFO:-}\" >>\"$DUMP\"\n"
        "exit 0\n")
    picker.chmod(0o755)
    return farm / "csl"


def test_csl_exports_resume_env(tmp_path):
    # M2 finding 1: the csl HOP was uninstrumented — hand-set env vars in the picker
    # tests meant dropping either export stayed green. A stub picker now dumps them.
    csl = _csl_farm(tmp_path)
    workdir = tmp_path / "folder-a"
    workdir.mkdir(parents=True, exist_ok=True)
    projects = tmp_path / "projects"
    slug = projects / "slug-a"
    slug.mkdir(parents=True)
    sid = str(uuid.uuid4())
    (slug / f"{sid}.jsonl").write_text(_fixture_in(workdir))
    workdir = tmp_path / "folder-a"
    workdir.mkdir(parents=True, exist_ok=True)
    dump = tmp_path / "dump.txt"
    env = {**os.environ, "FA_RESUME_PROJECTS_ROOT": str(projects), "DUMP": str(dump)}
    r = subprocess.run(["bash", str(csl), "--resume", sid],
                       capture_output=True, text=True, timeout=120, env=env, cwd=workdir)
    assert r.returncode == 0, (r.stdout[-600:], r.stderr[-600:])
    out = dump.read_text()
    args_line = next(l for l in out.splitlines() if l.startswith("ARGS"))
    info_line = next(l for l in out.splitlines() if l.startswith("CSL_RESUME_INFO"))
    ca_line = next(l for l in out.splitlines() if l.startswith("CSL_CLAUDE_ARGS"))
    assert ca_line == f'CSL_CLAUDE_ARGS ["--resume", "{sid}"]', ca_line
    info = json.loads(info_line[len("CSL_RESUME_INFO "):])
    assert info["session_id"] == sid, info
    assert info["model_alias"] == "qwen-3.8-operator", info
    assert info["kind"] == "local", info


def test_csl_exports_continue_env(tmp_path):
    # M2 finding 1b: the csl --continue branch was uninstrumented — deleting it
    # stayed green. The stub dumps the newest-in-cwd resolution.
    csl = _csl_farm(tmp_path)
    workdir = tmp_path / "folder-a"
    workdir.mkdir(parents=True, exist_ok=True)
    projects = tmp_path / "projects"
    slug = projects / "slug-a"
    slug.mkdir(parents=True)
    sid = str(uuid.uuid4())
    (slug / f"{sid}.jsonl").write_text(_fixture_in(workdir))
    other = projects / "slug-b"
    other.mkdir(parents=True)
    newer = str(uuid.uuid4())
    (other / f"{newer}.jsonl").write_text(
        (Path(__file__).resolve().parent / "fixtures" / "resume" / "remote_new.jsonl")
        .read_text().replace("/tmp/proj-a", str(workdir / "other")))
    import time as _t
    _t.sleep(0.05)                                     # strictly newer mtime for slug-b
    os.utime(other / f"{newer}.jsonl", (10 ** 9, 10 ** 9))
    dump = tmp_path / "dump.txt"
    env = {**os.environ, "FA_RESUME_PROJECTS_ROOT": str(projects), "DUMP": str(dump)}
    r = subprocess.run(["bash", str(csl), "--continue"],
                       capture_output=True, text=True, timeout=120, env=env, cwd=workdir)
    assert r.returncode == 0, (r.stdout[-600:], r.stderr[-600:])
    info_line = next(l for l in dump.read_text().splitlines() if l.startswith("CSL_RESUME_INFO"))
    info = json.loads(info_line[len("CSL_RESUME_INFO "):])
    assert info["session_id"] == sid, f"--continue must resolve the CURRENT folder's newest: {info}"
    assert info["model_alias"] == "nvidia-mistral-large4" or info["kind"] == "local"


def test_csl_exports_name_with_space(tmp_path):
    # M2 finding 1c: the JSON env var must carry a name WITH A SPACE intact
    csl = _csl_farm(tmp_path)
    workdir = tmp_path / "folder-a"
    workdir.mkdir(parents=True, exist_ok=True)
    projects = tmp_path / "projects"
    slug = projects / "slug-a"
    slug.mkdir(parents=True)
    sid = str(uuid.uuid4())
    (slug / f"{sid}.jsonl").write_text(_fixture_in(workdir))
    workdir = tmp_path / "folder-a"
    workdir.mkdir(parents=True, exist_ok=True)
    dump = tmp_path / "dump.txt"
    env = {**os.environ, "FA_RESUME_PROJECTS_ROOT": str(projects), "DUMP": str(dump)}
    r = subprocess.run(["bash", str(csl), "--name", "my restart", "--resume", sid],
                       capture_output=True, text=True, timeout=120, env=env, cwd=workdir)
    assert r.returncode == 0, (r.stdout[-600:], r.stderr[-600:])
    ca_line = next(l for l in dump.read_text().splitlines() if l.startswith("CSL_CLAUDE_ARGS"))
    parsed = json.loads(ca_line[len("CSL_CLAUDE_ARGS "):])
    assert parsed == ["--name", "my restart", "--resume", sid], parsed


def test_csl_picker_launch_local_shape(tmp_path):
    # M2 premortem #6: the local relaunch command is `csl --picker-launch <alias>
    # <effort> --resume <id>` — pin the argv the launcher receives.
    csl = _csl_farm(tmp_path)
    dump = tmp_path / "dump.txt"
    sid = str(uuid.uuid4())
    rec = tmp_path / "RECORD-ARGV"
    env = {**os.environ, "CSL_LAUNCHER": str(rec), "DUMP": str(dump)}
    rec.write_text('#!/usr/bin/env bash\nprintf "LAUNCHER %s\\n" "$*" >>"$DUMP"\nexit 0\n')
    rec.chmod(0o755)
    r = subprocess.run(
        ["bash", str(csl), "--picker-launch", "qwen-3.8-operator", "high", "--resume", sid],
        capture_output=True, text=True, timeout=120, env=env)
    assert r.returncode == 0, (r.stdout[-600:], r.stderr[-600:])
    line = next(l for l in dump.read_text().splitlines() if l.startswith("LAUNCHER"))
    assert line == f"LAUNCHER qwen-3.8-operator high --resume {sid}", line


# --- 0.92.1 review fixes (F1-F3, review of 0.88.0 on 2026-12-21) ---------------------------

def test_csl_eq_form_resume(tmp_path):
    # F1: the menu path rejected `--resume=<id>` as "unrecognised option" while the space
    # form worked (spec Review Focus #1). The = form must reach the picker unchanged AND
    # still drive the resume pre-check (CSL_RESUME_INFO resolved from the id after '=').
    csl = _csl_farm(tmp_path)
    workdir = tmp_path / "folder-a"
    workdir.mkdir(parents=True, exist_ok=True)
    projects = tmp_path / "projects"
    (projects / "slug-a").mkdir(parents=True)
    sid = str(uuid.uuid4())
    (projects / "slug-a" / f"{sid}.jsonl").write_text(_fixture_in(workdir))
    dump = tmp_path / "dump.txt"
    env = {**os.environ, "FA_RESUME_PROJECTS_ROOT": str(projects), "DUMP": str(dump)}
    r = subprocess.run(["bash", str(csl), f"--resume={sid}", "--name=my restart"],
                       capture_output=True, text=True, timeout=120, env=env, cwd=workdir)
    assert r.returncode == 0, (r.stdout[-600:], r.stderr[-600:])
    lines = dump.read_text().splitlines()
    ca = json.loads(next(l for l in lines if l.startswith("CSL_CLAUDE_ARGS"))[len("CSL_CLAUDE_ARGS "):])
    assert ca == [f"--resume={sid}", "--name=my restart"], ca
    info = json.loads(next(l for l in lines if l.startswith("CSL_RESUME_INFO"))[len("CSL_RESUME_INFO "):])
    assert info["session_id"] == sid, info


def test_csl_eq_form_wrong_folder(tmp_path):
    # F1, other half: the id after '=' must hit the same wrong-folder pre-check.
    projects = tmp_path / "projects"
    (projects / "slug-a").mkdir(parents=True)
    sid = str(uuid.uuid4())
    (projects / "slug-a" / f"{sid}.jsonl").write_text(FIXTURE.read_text())
    workdir = tmp_path / "other folder"
    workdir.mkdir()
    marker = tmp_path / "PICKER_STARTED"
    env = {**os.environ, "FA_RESUME_PROJECTS_ROOT": str(projects), "PICKER_MARKER": str(marker)}
    r = subprocess.run(["bash", str(_bin_farm(tmp_path) / "csl"), f"--resume={sid}"],
                       capture_output=True, text=True, timeout=120, env=env, cwd=workdir)
    assert r.returncode == 2, (r.stdout[-600:], r.stderr[-600:])
    assert "run csl from there" in r.stderr, r.stderr[-600:]
    assert not marker.exists()


@pytest.mark.parametrize("argv,flag", [
    (["--model", "x"], "--model"),
    (["--model=x"], "--model"),
    (["--permission-mode", "plan"], "--permission-mode"),
])
def test_csl_menu_refused_flag_names_reason(tmp_path, argv, flag):
    # F2: a launcher-owned flag on the menu path was refused as "unrecognised option";
    # it must get the shared gate's explanation, and the picker must not start.
    marker = tmp_path / "PICKER_STARTED"
    env = {**os.environ, "PICKER_MARKER": str(marker)}
    r = subprocess.run(["bash", str(_bin_farm(tmp_path) / "csl"), *argv],
                       capture_output=True, text=True, timeout=120, env=env, cwd=tmp_path)
    assert r.returncode == 2, (r.stdout[-600:], r.stderr[-600:])
    assert f"{flag} is set by the free launcher" in r.stderr, r.stderr[-600:]
    assert "unrecognised option" not in r.stderr, r.stderr[-600:]
    assert not marker.exists()


def test_csl_unknown_flag_still_unrecognised(tmp_path):
    # The F2 fix must not turn every unknown flag into a pass-through.
    marker = tmp_path / "PICKER_STARTED"
    env = {**os.environ, "PICKER_MARKER": str(marker)}
    r = subprocess.run(["bash", str(_bin_farm(tmp_path) / "csl"), "--bogus-flag=1"],
                       capture_output=True, text=True, timeout=120, env=env, cwd=tmp_path)
    assert r.returncode == 2
    assert "unrecognised option: --bogus-flag=1" in r.stderr, r.stderr[-600:]
    assert not marker.exists()


def test_flag_gate_runs_directly():
    # F3: the gate documents running it directly (--help / --check); mode 644 made that rc 126.
    gate = BIN / "fa-claude-flags.sh"
    assert os.access(gate, os.X_OK), "bin/fa-claude-flags.sh must be executable"
    r = subprocess.run([str(gate), "--help"], capture_output=True, text=True, timeout=30)
    assert r.returncode == 0 and "--fork-session" in r.stdout, (r.returncode, r.stderr[-300:])
