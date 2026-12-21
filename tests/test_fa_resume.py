"""Task 3: fa_resume resolver + model_alias in the identity marker.

Fixtures under tests/fixtures/resume/ carry real transcript record shapes
(type/cwd/message, system-marker records with FREE_AGENTS_SESSION_IDENTITY_V1|{json}).
Each fixture's records declare which folder the session ran in: local/remote_old/
two_markers/paid/free_spoof ran in /tmp/proj-a, remote_new in /tmp/proj-b (it is
also the newer-in-another-folder decoy for the --continue test).
"""
import json
import os
import subprocess
import sys
import uuid
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
BIN = REPO / "bin"
sys.path.insert(0, str(BIN))

import fa_resume  # noqa: E402

FIXTURES = Path(__file__).resolve().parent / "fixtures" / "resume"
CWD_A = "/tmp/proj-a"
CWD_B = "/tmp/proj-b"

FIXTURE_CWD = {
    "local": CWD_A,
    "remote_new": CWD_B,
    "remote_old": CWD_A,
    "two_markers": CWD_A,
    "paid": CWD_A,
    "free_spoof": CWD_A,
}


def make_projects(tmp_path, *names):
    """Copy fixtures into a projects root as <root>/<slug>/<uuid>.jsonl."""
    root = tmp_path / "projects"
    mapping = {}
    for name in names:
        sid = str(uuid.uuid4())
        d = root / f"slug-{name}"
        d.mkdir(parents=True)
        (d / f"{sid}.jsonl").write_text((FIXTURES / f"{name}.jsonl").read_text())
        mapping[name] = sid
    return root, mapping


def sid_of(mapping, name):
    return mapping[name]


def test_last_marker_wins(tmp_path):
    root, m = make_projects(tmp_path, "two_markers")
    info = fa_resume.resolve(sid_of(m, "two_markers"), CWD_A, projects_root=root)
    assert info.kind == "free_api", info
    assert info.model_alias == "nvidia-mistral-large4", info
    assert info.lane == "remote", info
    assert info.effort == "max", info


def test_paid_named_from_message_model(tmp_path):
    root, m = make_projects(tmp_path, "paid")
    info = fa_resume.resolve(sid_of(m, "paid"), CWD_A, projects_root=root)
    assert info.kind == "paid", info
    assert "claude-opus-5-5" in info.display, info
    assert info.lane == "remote", info


def test_spoof_is_not_paid(tmp_path):
    # free sessions write a claude-* spoof into message.model — the MARKER,
    # never message.model, decides paid vs free
    root, m = make_projects(tmp_path, "free_spoof")
    info = fa_resume.resolve(sid_of(m, "free_spoof"), CWD_A, projects_root=root)
    assert info.kind == "free_api", info


def test_alias_new_marker(tmp_path):
    root, m = make_projects(tmp_path, "remote_new")
    info = fa_resume.resolve(sid_of(m, "remote_new"), CWD_B, projects_root=root)
    assert info.model_alias == "nvidia-mistral-large4", info
    # the recorded alias wins even over an ambiguous catalog
    ambiguous = [("a1", "nvidia", "mistral-large-4-1t-a52b"),
                 ("a2", "nvidia", "mistral-large-4-1t-a52b")]
    assert fa_resume.alias_for(info, ambiguous) == "nvidia-mistral-large4"


def test_alias_old_marker_unique(tmp_path):
    root, m = make_projects(tmp_path, "remote_old")
    info = fa_resume.resolve(sid_of(m, "remote_old"), CWD_A, projects_root=root)
    assert info.model_alias is None, info
    rows = [("nvidia-mistral-large4", "nvidia", "mistral-large-4-1t-a52b")]
    assert fa_resume.alias_for(info, rows) == "nvidia-mistral-large4"


def test_alias_old_marker_ambiguous(tmp_path):
    root, m = make_projects(tmp_path, "remote_old")
    info = fa_resume.resolve(sid_of(m, "remote_old"), CWD_A, projects_root=root)
    rows = [("a1", "nvidia", "mistral-large-4-1t-a52b"),
            ("a2", "nvidia", "mistral-large-4-1t-a52b")]
    assert fa_resume.alias_for(info, rows) is None


def test_wrong_cwd(tmp_path):
    root, m = make_projects(tmp_path, "local")
    sid = sid_of(m, "local")
    info = fa_resume.resolve(sid, "/tmp/somewhere-else", projects_root=root)
    assert info.path is None, info
    assert info.other_cwd == CWD_A, info
    # CLI: rc 2, message names the folder to run csl from
    r = subprocess.run(
        [sys.executable, str(BIN / "fa_resume.py"), "--json", sid],
        capture_output=True, text=True, timeout=60,
        cwd=tmp_path, env={**os.environ, "FA_RESUME_PROJECTS_ROOT": str(root)},
    )
    assert r.returncode == 2, (r.stdout[-500:], r.stderr[-500:])
    assert CWD_A in r.stderr, r.stderr[-500:]
    assert "run csl from there" in r.stderr, r.stderr[-500:]


def test_not_found_anywhere(tmp_path):
    root, _m = make_projects(tmp_path, "local")
    r = subprocess.run(
        [sys.executable, str(BIN / "fa_resume.py"), "--json", str(uuid.uuid4())],
        capture_output=True, text=True, timeout=60,
        cwd=tmp_path, env={**os.environ, "FA_RESUME_PROJECTS_ROOT": str(root)},
    )
    assert r.returncode == 2, (r.stdout[-500:], r.stderr[-500:])


def test_continue_picks_newest_in_cwd(tmp_path):
    root, m = make_projects(tmp_path, "local", "remote_new")
    # make the other-folder transcript NEWER: --continue must still pick the
    # newest transcript belonging to the CURRENT folder
    other = next(root.glob("*/" + sid_of(m, "remote_new") + ".jsonl"))
    st = other.stat()
    os.utime(other, (st.st_atime + 60, st.st_mtime + 60))
    info = fa_resume.resolve(None, CWD_A, continue_=True, projects_root=root)
    assert info.kind == "local", info
    assert info.model_alias == "qwen-3.8-operator", info
    info_b = fa_resume.resolve(None, CWD_B, continue_=True, projects_root=root)
    assert info_b.kind == "free_api", info_b


def test_identity_emits_model_alias():
    # the marker gains model_alias (additive, schema stays V1): the launcher alias
    # is recorded directly, while actual_model_id stays the provider model id
    env = {**os.environ,
           "MODEL_ALIAS": "nvidia-glm53",
           "ANTHROPIC_BASE_URL": "http://127.0.0.1:4141",
           "LA_REMOTE_MODEL": "nvidia_nim/mistral-large-4-1t-a52b",
           "LA_REMOTE_PROVIDER": "nvidia"}
    r = subprocess.run(["bash", str(BIN / "la-session-identity.sh")],
                       capture_output=True, text=True, timeout=60, env=env)
    assert r.returncode == 0, r.stderr[-800:]
    marker = json.loads(r.stdout.strip().splitlines()[-1])
    assert marker.get("model_alias") == "nvidia-glm53", marker
    assert marker.get("actual_model_id") == "mistral-large-4-1t-a52b", marker


def test_cli_help():
    r = subprocess.run([sys.executable, str(BIN / "fa_resume.py"), "--help"],
                       capture_output=True, text=True, timeout=60)
    assert r.returncode == 0
    assert "--continue" in r.stdout
    assert "FA_RESUME_PROJECTS_ROOT" in r.stdout


def test_cli_unknown_flag():
    r = subprocess.run([sys.executable, str(BIN / "fa_resume.py"), "--frobnicate"],
                       capture_output=True, text=True, timeout=60)
    assert r.returncode == 2
