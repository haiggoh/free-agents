"""Task 4 (model half): ResumeOffer copy + the csl wrong-folder pre-check.

No Textual here: resume_offer() is pure data (session_picker_model), and the
csl pre-check runs csl as a subprocess against a copied bin farm whose
session-picker is a stub — if the picker ever starts, the stub leaves a marker
and the test fails.
"""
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