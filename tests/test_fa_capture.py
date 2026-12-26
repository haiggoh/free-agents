"""Tests for bin/fa_capture.py — the capture-package builder (plan v2 Task 1.2)."""
import hashlib
import json
import os
import re
import subprocess
from datetime import datetime, timezone
from pathlib import Path

import pytest

import fa_capture

FIX = Path(__file__).parent / "fixtures" / "transcripts"
NOW = datetime(2026, 11, 19, 4, 0, 0, tzinfo=timezone.utc)
# M3 F10: git-init in tests must not read user/system git config
GIT_ENV = {**os.environ, "GIT_CONFIG_GLOBAL": "/dev/null", "GIT_CONFIG_SYSTEM": "/dev/null"}


def build(tmp_path, fixture="duplicates.jsonl", **kw):
    kwargs = dict(
        cwd=str(tmp_path),
        dest_route="nvidia-glm53",
        dest_window_tokens=1_000_000,
        base_overhead_tokens=200,
        reason="budget wall (API error at transcript line 2)",
        scanner=None,
        now=NOW,
    )
    kwargs.update(kw)
    return fa_capture.build_package(str(FIX / fixture), **kwargs)


# --- Step 1 pinned tests -----------------------------------------------------

def test_package_keeps_duplicate_instructions(tmp_path):
    pkg = build(tmp_path, "duplicates.jsonl")
    assert pkg.manifest["counts"]["instructions"] == 2
    # §3 carries every instruction, numbered, with line refs (fixture lines 1 and 3)
    sec3 = pkg.handoff_md.split("## 3. The goal, verbatim", 1)[1].split("## 4.", 1)[0]
    assert sec3.count("do the same thing") == 2
    assert "(line 1)" in sec3 and "(line 3)" in sec3


def test_refuses_when_instructions_exceed_budget(tmp_path):
    with pytest.raises(fa_capture.CaptureRefused) as e:
        build(tmp_path, "duplicates.jsonl", dest_window_tokens=10_000, base_overhead_tokens=0)
    assert e.value.code == "over_budget"


def test_secret_finding_refuses(tmp_path):
    def scanner(text):
        return ["sk-ant-live-key-found"]
    with pytest.raises(fa_capture.CaptureRefused) as e:
        build(tmp_path, "duplicates.jsonl", scanner=scanner)
    assert e.value.code == "secret_findings"
    pkg = build(tmp_path, "duplicates.jsonl", scanner=scanner, allow_findings=True)
    assert pkg.manifest["secret_scan"] == {"ran": True, "findings": ["sk-ant-live-key-found"]}


def test_git_state_recorded(tmp_path):
    repo = tmp_path / "repo"
    repo.mkdir()
    env = dict(os.environ, GIT_CONFIG_GLOBAL="/dev/null", GIT_CONFIG_SYSTEM="/dev/null")
    subprocess.run(["git", "-C", str(repo), "init", "-b", "main"], check=True, env=env,
                   capture_output=True)
    subprocess.run(["git", "-C", str(repo), "config", "user.email", "t@t"], check=True, env=env)
    subprocess.run(["git", "-C", str(repo), "config", "user.name", "t"], check=True, env=env)
    (repo / "tracked.txt").write_text("v1")
    subprocess.run(["git", "-C", str(repo), "add", "tracked.txt"], check=True, env=env)
    subprocess.run(["git", "-C", str(repo), "commit", "-m", "init"], check=True, env=env,
                   capture_output=True)
    (repo / "tracked.txt").write_text("v2")          # modified
    (repo / "untracked.txt").write_text("new")       # untracked
    pkg = build(tmp_path, "duplicates.jsonl", cwd=str(repo))
    g = pkg.manifest["git"]
    assert g["is_repo"] is True
    assert g["branch"] == "main"
    head = subprocess.run(["git", "-C", str(repo), "rev-parse", "HEAD"], check=True,
                          capture_output=True, text=True, env=env).stdout.strip()
    assert g["head"] == head
    assert set(g["porcelain_paths"]) == {"tracked.txt", "untracked.txt"}


def test_not_a_repo(tmp_path):
    pkg = build(tmp_path, "duplicates.jsonl", cwd=str(tmp_path / "plain"))
    g = pkg.manifest["git"]
    assert g["is_repo"] is False
    assert g["head"] is None and g["porcelain_paths"] == []


def test_write_modes_and_no_overwrite(tmp_path):
    pkg = build(tmp_path, "duplicates.jsonl")
    root = tmp_path / "takeovers"
    out = fa_capture.write_package(pkg, root)
    assert out == root / pkg.takeover_id
    assert (out.stat().st_mode & 0o777) == 0o700
    for name in ("manifest.json", "handoff.md"):
        p = out / name
        assert p.exists()
        assert (p.stat().st_mode & 0o777) == 0o600
    assert json.loads((out / "manifest.json").read_text()) == pkg.manifest
    assert (out / "handoff.md").read_text() == pkg.handoff_md
    with pytest.raises(Exception):
        fa_capture.write_package(pkg, root)  # same id twice: refused, never overwritten


def test_tool_output_not_inlined(tmp_path):
    t = tmp_path / "t.jsonl"
    t.write_text(
        '{"type":"user","uuid":"u1","sessionId":"s","timestamp":"2026-11-19T03:00:00Z",'
        '"message":{"role":"user","content":"run it"}}\n'
        '{"type":"assistant","uuid":"a1","sessionId":"s","timestamp":"2026-11-19T03:00:01Z",'
        '"message":{"role":"assistant","content":[{"type":"tool_use","id":"t1","name":"Bash",'
        '"input":{"command":"cat secret"}}]}}\n'
        '{"type":"user","uuid":"u2","sessionId":"s","timestamp":"2026-11-19T03:00:02Z",'
        '"message":{"role":"user","content":[{"type":"tool_result","tool_use_id":"t1",'
        '"content":"PLANTED-TOOL-OUTPUT-SECRET"}]}}\n'
    )
    pkg = fa_capture.build_package(str(t), cwd=str(tmp_path), dest_route="r",
                                   dest_window_tokens=1_000_000, base_overhead_tokens=200,
                                   reason="test", scanner=None, now=NOW)
    assert "PLANTED-TOOL-OUTPUT-SECRET" not in pkg.handoff_md


def test_nonce_line_present_and_hash_in_manifest(tmp_path):
    pkg = build(tmp_path, "duplicates.jsonl")
    lines = [line for line in pkg.handoff_md.splitlines() if line.startswith("TAKEOVER-NONCE: ")]
    assert len(lines) == 1
    nonce = lines[0].split(": ", 1)[1]
    assert len(nonce) == 16 and all(c in "0123456789abcdef" for c in nonce)
    assert pkg.manifest["nonce_sha256"] == hashlib.sha256(nonce.encode()).hexdigest()
    assert pkg.takeover_id.startswith("tk-20261119")
    import re
    # 0.71.0 Task 3: tk-<stamp>-<hex8> prefix kept, -<project>-<slug> appended
    assert re.fullmatch(r"tk-\d{14}-[0-9a-f]{8}(-[a-z0-9-]+){2}", pkg.takeover_id)


# --- interface coverage ------------------------------------------------------

def test_transcript_missing_refused(tmp_path):
    with pytest.raises(fa_capture.CaptureRefused) as e:
        fa_capture.build_package(str(tmp_path / "nope.jsonl"), cwd=str(tmp_path),
                                 dest_route="r", dest_window_tokens=1_000_000,
                                 base_overhead_tokens=200, reason="x", now=NOW)
    assert e.value.code == "transcript_missing"


def test_no_instructions_refused(tmp_path):
    t = tmp_path / "t.jsonl"
    t.write_text('{"type":"assistant","uuid":"a1","message":{"role":"assistant",'
                 '"content":[{"type":"text","text":"hi"}]}}\n')
    with pytest.raises(fa_capture.CaptureRefused) as e:
        fa_capture.build_package(str(t), cwd=str(tmp_path), dest_route="r",
                                 dest_window_tokens=1_000_000, base_overhead_tokens=200,
                                 reason="x", now=NOW)
    assert e.value.code == "no_instructions"


def test_estimate_tokens():
    assert fa_capture.estimate_tokens("") == 0
    assert fa_capture.estimate_tokens("abcd") == 1
    assert fa_capture.estimate_tokens("abcde") == 2


def test_manifest_schema_and_budget_math(tmp_path):
    pkg = build(tmp_path, "budget_wall.jsonl", base_overhead_tokens=200,
                dest_window_tokens=1_000_000)
    m = pkg.manifest
    assert m["schema_version"] == 1
    assert set(m) >= {"schema_version", "takeover_id", "nonce_sha256", "created_at", "reason",
                      "source", "dest", "counts", "git", "completeness", "secret_scan"}
    assert m["dest"]["budget_tokens"] == 1_000_000 - max(200, 40_000) - 8_000
    assert m["dest"]["route"] == "nvidia-glm53" and m["dest"]["window_tokens"] == 1_000_000
    src = m["source"]
    assert src["line_count"] == 2 and src["malformed"] == 0
    raw = (FIX / "budget_wall.jsonl").read_bytes()
    assert src["transcript_sha256"] == hashlib.sha256(raw).hexdigest()
    assert src["session_id"] == "sess-bw"
    assert m["completeness"]["instructions_complete"] is True
    assert m["secret_scan"] == {"ran": False, "findings": []}
    # §1 names the reason and the API-error line
    assert "budget wall" in pkg.handoff_md
    assert "line 2" in pkg.handoff_md and "budget_wall" in pkg.handoff_md


def test_state_section_marks_pending_tools_unknown(tmp_path):
    pkg = build(tmp_path, "pending_tool.jsonl")
    assert "OUTCOME UNKNOWN — inspect, never re-run blindly" in pkg.handoff_md
    assert "toolu_pending" in pkg.handoff_md and "Bash" in pkg.handoff_md
    assert "/tmp/x.py" in pkg.handoff_md  # files touched
    assert pkg.manifest["counts"]["pending_tools"] == 1
    assert pkg.manifest["counts"]["files_touched"] == 1  # plan schema v1: counts are counts


def test_recent_exchange_bounded_newest_first_then_chronological(tmp_path):
    t = tmp_path / "big.jsonl"
    lines = ['{"type":"user","uuid":"u0","sessionId":"s","timestamp":"2026-11-19T03:00:00Z",'
             '"message":{"role":"user","content":"go"}}']
    for i in range(10):
        lines.append(
            '{"type":"assistant","uuid":"a%d","sessionId":"s","timestamp":"2026-11-19T03:0%d:00Z",'
            '"message":{"role":"assistant","content":[{"type":"text","text":"%s"}]}}'
            % (i, i % 10, ("reply-%02d-" % i) + "x" * 10_000))
    t.write_text("\n".join(lines) + "\n")
    pkg = fa_capture.build_package(str(t), cwd=str(tmp_path), dest_route="r",
                                   dest_window_tokens=60_000, base_overhead_tokens=0,
                                   reason="wall", scanner=None, now=NOW)
    # budget = 60_000 - 40_000 - 8_000 = 12_000 tokens; each reply ~2_503 tokens -> 4 fit
    assert pkg.manifest["completeness"]["recent_truncated"] is True
    assert pkg.manifest["counts"]["recent_records"] == 4
    appendix = pkg.handoff_md.split("## 6. Appendix", 1)[1]
    # newest-first fill, printed chronological: reply-09 (newest) filled first but printed last
    assert appendix.index("reply-06") < appendix.index("reply-07") < appendix.index("reply-08") < appendix.index("reply-09")
    assert "reply-05" not in appendix


def test_handoff_fixed_headings_and_standing_rules(tmp_path):
    pkg = build(tmp_path, "duplicates.jsonl")
    h = pkg.handoff_md
    for heading in ("## 1. Why this exists", "## 2. State", "## 3. The goal, verbatim",
                    "## 4. Standing rules", "## 5. Next action", "## 6. Appendix"):
        assert heading in h
    assert "read-only" in h
    assert "## Takeover reconciliation" in h
    assert "WAIT" in h
    assert "Produce the reconciliation, then wait" in h


def test_git_porcelain_rename_with_unstaged_edit(tmp_path):
    repo = tmp_path / "repo"
    repo.mkdir()
    env = dict(os.environ, GIT_CONFIG_GLOBAL="/dev/null", GIT_CONFIG_SYSTEM="/dev/null")
    subprocess.run(["git", "-C", str(repo), "init", "-b", "main"], check=True, env=env,
                   capture_output=True)
    subprocess.run(["git", "-C", str(repo), "config", "user.email", "t@t"], check=True, env=env)
    subprocess.run(["git", "-C", str(repo), "config", "user.name", "t"], check=True, env=env)
    (repo / "orig.txt").write_text("v1")
    subprocess.run(["git", "-C", str(repo), "add", "orig.txt"], check=True, env=env)
    subprocess.run(["git", "-C", str(repo), "commit", "-m", "init"], check=True, env=env,
                   capture_output=True)
    subprocess.run(["git", "-C", str(repo), "mv", "orig.txt", "renamed.txt"], check=True,
                   env=env, capture_output=True)
    (repo / "renamed.txt").write_text("v2")  # RM: renamed in index, modified in worktree
    pkg = build(tmp_path, "duplicates.jsonl", cwd=str(repo))
    paths = pkg.manifest["git"]["porcelain_paths"]
    assert paths == ["renamed.txt"]  # no truncated garbage from the -z orig field


def test_completeness_bytes_included_never_exceeds_total(tmp_path):
    pkg = build(tmp_path, "budget_wall.jsonl")
    c = pkg.manifest["completeness"]
    assert 0 <= c["bytes_included"] <= c["bytes_total"]


STUB_SCANNER = Path(__file__).parent / "fixtures" / "stub_redact_secret.py"


def test_scanner_failure_fails_closed(tmp_path, monkeypatch):
    """Final review finding 1c: a scanner that errors must never read as 'clean'.
    Hermetic (PR #7 review): a stub scanner via FA_SECRET_SCANNER, never the real cache."""
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.setenv("FA_SECRET_SCANNER", str(STUB_SCANNER))
    monkeypatch.setenv("STUB_SCANNER_RC", "1")
    scan = fa_capture.external_secret_scanner()
    assert scan is not None
    findings = scan("some text with sk-ant-api03-aaa")
    assert findings and findings[0].startswith("<secret-scanner failed")


def test_real_output_format_findings_refuse(tmp_path, monkeypatch):
    """The stub prints the REAL redact-secret.py line format; the parser must catch it."""
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.setenv("FA_SECRET_SCANNER", str(STUB_SCANNER))
    t = tmp_path / "t.jsonl"
    t.write_text(json.dumps({"type": "user", "uuid": "u1", "message": {
        "role": "user", "content": "use key sk-ant-test-dummy-123"}}) + "\n")
    with pytest.raises(fa_capture.CaptureRefused) as ei:
        fa_capture.build_package(str(t), cwd=None, dest_route="r", dest_window_tokens=200_000,
                                 base_overhead_tokens=0, reason="t",
                                 scanner=fa_capture.require_scanner(), now=NOW)
    assert ei.value.code == "secret_findings"


def test_require_scanner_refuses_when_none(tmp_path, monkeypatch):
    monkeypatch.setenv("HOME", str(tmp_path))  # empty HOME: no plugin cache
    monkeypatch.delenv("FA_SECRET_SCANNER", raising=False)
    with pytest.raises(fa_capture.CaptureRefused) as ei:
        fa_capture.require_scanner()
    assert ei.value.code == "no_scanner"


def test_invalid_scanner_override_fails_loudly(tmp_path, monkeypatch):
    monkeypatch.setenv("FA_SECRET_SCANNER", str(tmp_path / "missing.py"))
    with pytest.raises(ValueError, match="FA_SECRET_SCANNER"):
        fa_capture.external_secret_scanner()


def test_harness_injections_never_enter_handoff(tmp_path):
    """Real-shape injections (task-notification, bash-stdout, compaction summary) are
    neither instructions nor recent exchange."""
    pkg = fa_capture.build_package(str(FIX / "harness_injections.jsonl"), cwd=None,
                                   dest_route="r", dest_window_tokens=200_000,
                                   base_overhead_tokens=0, reason="t", now=NOW)
    for planted in ("FAKE-STDOUT", "FAKE SUMMARY", "<task-notification>", "git status",
                    "[Request interrupted"):
        assert planted not in pkg.handoff_md, planted
    assert pkg.manifest["counts"]["instructions"] == 4


def test_write_package_sweeps_stale_tmp(tmp_path):
    pkg = build(tmp_path, "duplicates.jsonl")
    root = tmp_path / "takeovers"
    stale = root / ".tmp-old-abc"
    stale.mkdir(parents=True)
    (stale / "junk").write_text("x")
    fa_capture.write_package(pkg, root)
    assert not stale.exists()          # swept
    assert (root / pkg.takeover_id).is_dir()


def test_source_path_is_realpath(tmp_path):
    real = tmp_path / "real.jsonl"
    real.write_text((FIX / "duplicates.jsonl").read_text())
    link = tmp_path / "link.jsonl"
    link.symlink_to(real)
    pkg = fa_capture.build_package(str(link), cwd=str(tmp_path), dest_route="r",
                                   dest_window_tokens=1_000_000, base_overhead_tokens=200,
                                   reason="x", scanner=None, now=NOW)
    assert pkg.manifest["source"]["transcript_path"] == str(real.resolve())


def test_default_root_override_and_invalid_override(tmp_path, monkeypatch):
    monkeypatch.delenv("FA_TAKEOVER_DIR", raising=False)
    monkeypatch.setenv("XDG_STATE_HOME", str(tmp_path / "xdg"))
    assert fa_capture.default_root() == tmp_path / "xdg" / "free-agents" / "takeovers"
    monkeypatch.setenv("FA_TAKEOVER_DIR", str(tmp_path / "custom"))
    assert fa_capture.default_root() == tmp_path / "custom"
    monkeypatch.setenv("FA_TAKEOVER_DIR", "/nonexistent/x/y")
    with pytest.raises(ValueError) as e:
        fa_capture.default_root()
    assert "FA_TAKEOVER_DIR" in str(e.value)


# --- PR #7 review: the default SESSION route comes from config/session-preferences.json ---
# (its "order" is the measured full-session order; dispatch-first models must never lead a
# session). The roster line order matched it only by accident.

def _prefs(tmp_path, monkeypatch, order):
    p = tmp_path / "session-preferences.json"
    p.write_text(json.dumps({"order": order}))
    monkeypatch.setattr(fa_capture, "SESSION_PREFS_FILE", p)


def test_default_route_follows_session_preferences_not_roster_order(tmp_path, monkeypatch):
    roster = [a for a, *_ in fa_capture._roster_entries()]
    hidden = fa_capture._hidden_aliases()
    usable = [a for a in roster if a not in hidden]
    assert len(usable) >= 2
    _prefs(tmp_path, monkeypatch, [usable[1], usable[0]])  # deliberately NOT roster order
    assert fa_capture.resolve_takeover_route(None).alias == usable[1]


def test_default_route_skips_hidden_and_unknown_preferences(tmp_path, monkeypatch):
    roster = [a for a, *_ in fa_capture._roster_entries()]
    hidden = sorted(fa_capture._hidden_aliases() & set(roster))
    usable = [a for a in roster if a not in fa_capture._hidden_aliases()]
    _prefs(tmp_path, monkeypatch, (hidden[:1]) + ["no-such-alias"] + [usable[-1]])
    assert fa_capture.resolve_takeover_route(None).alias == usable[-1]


def test_default_route_without_usable_preference_fails_loudly(tmp_path, monkeypatch):
    _prefs(tmp_path, monkeypatch, ["no-such-alias"])
    with pytest.raises(ValueError, match="session-preferences"):
        fa_capture.resolve_takeover_route(None)


# --- 0.71.0 Task 3: human-legible takeovers (title precedence, project, names) -----

def _tr(tmp_path, recs):
    p = tmp_path / "t.jsonl"
    p.write_text("".join(json.dumps(r) + "\n" for r in recs))
    return p


def _user(text="keep going", **kw):
    r = {"type": "user", "uuid": "u1", "sessionId": "sess-t",
         "timestamp": "2026-11-19T03:00:00.000Z", "message": {"role": "user", "content": text}}
    r.update(kw)
    return r


def _wall():
    return {"type": "assistant", "uuid": "a1", "sessionId": "sess-t",
            "timestamp": "2026-11-19T03:00:01.000Z", "isApiErrorMessage": True,
            "apiErrorStatus": 422,
            "message": {"role": "assistant", "model": "claude-opus-5-5",
                        "content": [{"type": "text",
                                     "text": "API Error: 422 Budget has been exceeded! Key=Test-Key"}]}}


def _build(tmp_path, tr, **kw):
    kwargs = dict(cwd=str(tmp_path), dest_route="nvidia-glm53", dest_window_tokens=1_000_000,
                  base_overhead_tokens=200, reason="t", scanner=None, now=NOW)
    kwargs.update(kw)
    return fa_capture.build_package(str(tr), **kwargs)


def test_topic_uses_ai_title_when_no_custom_title(tmp_path):
    """The common paid-session case: only an aiTitle record -> that title, not session <id8>."""
    tr = _tr(tmp_path, [_user(),
                        {"type": "ai-title", "sessionId": "sess-t", "aiTitle": "Paid provider research"},
                        _wall()])
    pkg = _build(tmp_path, tr)
    src = pkg.manifest["source"]
    assert src["title"] == "Paid provider research"
    assert src["title_source"] == "ai"
    assert src["project"] == tmp_path.name  # cwd not a repo -> cwd basename
    assert src["branch"] is None
    assert src["cwd"] == str(tmp_path)


def test_topic_precedence_matches_the_resume_picker(tmp_path):
    base = [_user("first prompt here"),
            {"type": "summary", "sessionId": "sess-t", "summary": "the summary title"},
            {"type": "ai-title", "sessionId": "sess-t", "aiTitle": "the ai title"},
            dict(_user("second prompt", uuid="u2"), customTitle="My custom title"),
            _wall()]
    records, _m = fa_capture.fa_transcript.load_records(_tr(tmp_path, base))
    assert fa_capture.session_title(records, "sess-t") == ("My custom title", "custom")
    no_custom = [r for r in base if not r.get("customTitle")]
    records, _m = fa_capture.fa_transcript.load_records(_tr(tmp_path, no_custom))
    assert fa_capture.session_title(records, "sess-t") == ("the ai title", "ai")
    no_ai = [r for r in no_custom if r.get("type") != "ai-title"]
    records, _m = fa_capture.fa_transcript.load_records(_tr(tmp_path, no_ai))
    assert fa_capture.session_title(records, "sess-t") == ("the summary title", "summary")
    no_summary = [r for r in no_ai if "summary" not in r]
    records, _m = fa_capture.fa_transcript.load_records(_tr(tmp_path, no_summary))
    assert fa_capture.session_title(records, "sess-t") == ("first prompt here", "prompt")


def test_topic_prefers_ai_title_over_generic_custom_title(tmp_path):
    import getpass
    user = getpass.getuser()
    tr = _tr(tmp_path, [dict(_user(), customTitle=f"{user}-2d"),
                        {"type": "ai-title", "sessionId": "sess-t", "aiTitle": "Real ai title"},
                        _wall()])
    records, _m = fa_capture.fa_transcript.load_records(str(tr))
    assert fa_capture.session_title(records, "sess-t") == ("Real ai title", "ai")


def test_topic_falls_back_to_first_prompt_then_id(tmp_path):
    tr = _tr(tmp_path, [_user('  <command-name>deploy</command-name> do the thing  '), _wall()])
    records, _m = fa_capture.fa_transcript.load_records(str(tr))
    assert fa_capture.session_title(records, "sess-t") == ("do the thing", "prompt")
    assert fa_capture.session_title([(2, _wall())], "sess-t") == ("session sess-t", "id")


def test_project_from_tool_file_path_when_cwd_is_home(tmp_path):
    repo = tmp_path / "proj-repo"
    repo.mkdir()
    subprocess.run(["git", "init", "-q", "-b", "topic-branch"], cwd=repo, check=True, env=GIT_ENV)
    f = repo / "src.py"
    f.write_text("x")
    recs = [_user(),
            {"type": "assistant", "sessionId": "sess-t",
             "message": {"role": "assistant", "content": [
                 {"type": "tool_use", "id": "t1", "name": "Edit", "input": {"file_path": str(f)}}]}},
            _wall()]
    pkg = _build(tmp_path, _tr(tmp_path, recs))  # cwd=tmp_path is NOT a repo
    src = pkg.manifest["source"]
    assert src["project"] == "proj-repo"
    assert src["branch"] == "topic-branch"
    # M3 F6: the with-branch H1 follows the plan's literal format
    assert pkg.handoff_md.splitlines()[0] == \
        "# Takeover of keep going (proj-repo, topic-branch) — from session sess-t"


def _repo(tmp_path, name, branch):
    repo = tmp_path / name
    repo.mkdir()
    subprocess.run(["git", "init", "-q", "-b", branch], cwd=repo, check=True, env=GIT_ENV)
    f = repo / "src.py"
    f.write_text("x")
    return f


def _edit(fp, ts, tid):
    return {"type": "assistant", "sessionId": "sess-t", "timestamp": ts,
            "message": {"role": "assistant", "content": [
                {"type": "tool_use", "id": tid, "name": "Edit", "input": {"file_path": str(fp)}}]}}


def test_project_ignores_a_stale_file_edit(tmp_path):
    """2026-12-25: a coordinator that edited a tournament worktree on 12-22, then only ran
    commands from a non-repo cwd, was briefed "Continue fa-tournament-battery
    (feat/tournament-battery)" — an edit days older than the wall is not the current work."""
    f = _repo(tmp_path, "old-work", "feat/old-work")
    recs = [_user(), _edit(f, "2026-11-17T03:00:00.000Z", "t1"), _wall()]  # 2 days before
    src = _build(tmp_path, _tr(tmp_path, recs)).manifest["source"]
    assert src["project"] == tmp_path.name  # the cwd basename, not the stale repo
    assert src["branch"] is None


def test_project_follows_the_last_touched_file(tmp_path):
    """The newest EDIT wins, not the newest first-touch: A, B, then A again -> A."""
    a = _repo(tmp_path, "repo-a", "br-a")
    b = _repo(tmp_path, "repo-b", "br-b")
    recs = [_user(), _edit(a, "2026-11-19T02:00:00.000Z", "t1"),
            _edit(b, "2026-11-19T02:10:00.000Z", "t2"),
            _edit(a, "2026-11-19T02:20:00.000Z", "t3"), _wall()]
    src = _build(tmp_path, _tr(tmp_path, recs)).manifest["source"]
    assert (src["project"], src["branch"]) == ("repo-a", "br-a")


def test_project_from_a_tilde_file_path(tmp_path, monkeypatch):
    """2026-12-26: sessions write ~/ paths (house rule), and os.path.isabs('~/x') is False, so
    the relative-path guard skipped every recent edit and only old absolute paths could win."""
    _repo(tmp_path, "tilde-repo", "br-t")
    monkeypatch.setenv("HOME", str(tmp_path))
    recs = [_user(), _edit("~/tilde-repo/src.py", "2026-11-19T02:00:00.000Z", "t1"), _wall()]
    src = _build(tmp_path, _tr(tmp_path, recs)).manifest["source"]
    assert (src["project"], src["branch"]) == ("tilde-repo", "br-t")


def test_relative_file_path_never_names_the_project(tmp_path, monkeypatch):
    """M3 F5: a relative path would resolve against the INVOKER's cwd, not the session's."""
    _repo(tmp_path, "rel-repo", "br-r")
    monkeypatch.chdir(tmp_path)  # the relative path WOULD resolve here
    recs = [_user(), _edit("rel-repo/src.py", "2026-11-19T02:00:00.000Z", "t1"), _wall()]
    src = _build(tmp_path, _tr(tmp_path, recs)).manifest["source"]
    assert (src["project"], src["branch"]) == (tmp_path.name, None)


def test_package_name_keeps_tk_prefix_and_adds_slug(tmp_path):
    tr = _tr(tmp_path, [_user(),
                        {"type": "ai-title", "sessionId": "sess-t", "aiTitle": "Fix Parser Timeout! 2026"},
                        _wall()])
    pkg = _build(tmp_path, tr)
    tid = pkg.takeover_id
    assert re.fullmatch(r"tk-\d{14}-[0-9a-f]{8}-[a-z0-9-]+-[a-z0-9-]+", tid), tid
    pslug = re.sub(r"[^a-z0-9-]+", "-", tmp_path.name.lower()).strip("-")[:30]
    assert tid.endswith(f"-{pslug}-fix-parser-timeout-2026")


def test_new_names_still_found_by_lookup(tmp_path):
    root = tmp_path / "takeovers"
    old = root / "tk-20200101000000-deadbeef"  # old-style name, no slug
    old.mkdir(parents=True)
    (old / "manifest.json").write_text(json.dumps({"source": {"session_id": "sess-bw"}}))
    pkg = _build(tmp_path, FIX / "budget_wall.jsonl")
    fa_capture.write_package(pkg, root)
    names = sorted(d.name for d in root.glob("tk-*"))
    assert names == ["tk-20200101000000-deadbeef", pkg.takeover_id]
    assert fa_capture.latest_package_for_session(root, "sess-bw") == pkg.takeover_id


def test_project_name_is_secret_scanned(tmp_path):
    """M5 F6: the project (git toplevel / cwd basename) goes into the package dir name and
    the window title — a secret-shaped name is replaced, fail closed."""
    secret_dir = tmp_path / "sk-ant-secretproject"
    secret_dir.mkdir()

    def scanner(text):
        return ["sk-ant-live"] if "sk-ant-" in text else []
    tr = _tr(tmp_path, [_user(), _wall()])
    pkg = _build(secret_dir, tr, scanner=scanner)  # cwd = the secret-named dir
    assert pkg.manifest["source"]["project"] == "unknown"
    assert "sk-ant-" not in pkg.takeover_id


def test_subject_is_secret_scanned(tmp_path):
    """A key-shaped string in the title never reaches the manifest, the dir name or the H1."""
    def scanner(text):
        return ["sk-ant-live"] if "sk-ant-" in text else []
    tr = _tr(tmp_path, [_user(),
                        {"type": "ai-title", "sessionId": "sess-t", "aiTitle": "deploy with sk-ant-abc123 now"},
                        _wall()])
    pkg = _build(tmp_path, tr, scanner=scanner)
    src = pkg.manifest["source"]
    assert src["title"] == "session sess-t" and src["title_source"] == "id"
    assert "sk-ant-" not in pkg.takeover_id
    assert "sk-ant-" not in json.dumps(src)
    assert "sk-ant-" not in pkg.handoff_md.splitlines()[0]
