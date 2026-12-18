"""tournament_merge.py — splice a targeted re-run (bigger budget) into the original row, keeping the originals."""
import os, subprocess, sys

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "bin"))
import pytest  # noqa: E402
import tournament_merge as tm  # noqa: E402


def task(i, cat, score, status="ok", toks=100):
    return {"id": i, "category": cat, "score": score, "status": status, "out_tokens": toks, "latency_s": 1.0, "raw": "r", "calls": []}


BASE = {"alias": "m-think", "status": "tested", "suite": {"suite_sha": "s1", "by_category": {"code": 0.5, "reason": 0.5}, "tasks": [
    task("code-01", "code", 1.0), task("code-02", "code", 0.0, "truncated", 16384),
    task("reason-01", "reason", 1.0), task("reason-02", "reason", 0.0, "wrong", 900)]}}
RERUN = {"alias": "m-think", "status": "tested", "suite": {"suite_sha": "s1", "by_category": {"code": 1.0}, "tasks": [
    task("code-02", "code", 1.0, "ok", 30000)]}, "rerun_budget": {"max_tokens": 49152, "timeout_s": 3600}}


def test_merge_replaces_only_the_rerun_tasks_and_keeps_the_original_result():
    m = tm.merge(BASE, RERUN)["suite"]
    by = {t["id"]: t for t in m["tasks"]}
    assert by["code-02"]["score"] == 1.0 and by["code-02"]["status"] == "ok"
    assert by["code-02"]["rerun"] == {"max_tokens": 49152, "timeout_s": 3600,
                                      "original": {"score": 0.0, "status": "truncated", "out_tokens": 16384}}
    assert by["reason-02"]["status"] == "wrong" and "rerun" not in by["reason-02"]   # not truncated, never touched
    assert m["by_category"] == {"code": 1.0, "reason": 0.5}                            # recomputed from the merged tasks
    assert BASE["suite"]["tasks"][1]["status"] == "truncated"                          # inputs are not mutated


def test_merge_refuses_another_suite_version_an_unknown_task_or_a_non_truncated_target():
    other = {**RERUN, "suite": {**RERUN["suite"], "suite_sha": "s2"}}
    with pytest.raises(ValueError, match="suite_sha"):
        tm.merge(BASE, other)
    ghost = {**RERUN, "suite": {**RERUN["suite"], "tasks": [task("code-99", "code", 1.0)]}}
    with pytest.raises(ValueError, match="code-99"):
        tm.merge(BASE, ghost)
    wrong = {**RERUN, "suite": {**RERUN["suite"], "tasks": [task("reason-02", "reason", 1.0)]}}
    with pytest.raises(ValueError, match="reason-02.*truncated"):    # a rerun may only replace a budget cut-off
        tm.merge(BASE, wrong)


def test_cli_help_lists_flags(tmp_path):
    h = subprocess.run([sys.executable, tm.__file__, "--help"], capture_output=True, text=True)
    assert h.returncode == 0 and "--base" in h.stdout and "--rerun" in h.stdout
    bad = subprocess.run([sys.executable, tm.__file__, "--base", str(tmp_path / "nope.json"), "--rerun", "x", "--out", "y"], capture_output=True, text=True)
    assert bad.returncode != 0 and "nope.json" in bad.stderr
