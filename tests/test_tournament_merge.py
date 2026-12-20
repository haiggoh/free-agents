import json, os, subprocess, sys

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "bin"))
import pytest  # noqa: E402
import tournament_merge as tm  # noqa: E402


def task(i, cat, score, status="ok", toks=100):
    return {"id": i, "category": cat, "score": score, "status": status, "out_tokens": toks,
            "latency_s": 1.0, "raw": "r", "calls": [], "finish_reason": "stop"}


# BASE carries a truncated task the re-run does NOT cover (reason-03): an uncovered cut-off must
# survive the merge untouched and keep dragging the category, exactly the second-rerun case.
BASE = {"alias": "m-think", "status": "tested", "suite": {"suite_sha": "s1", "by_category": {"code": 0.5, "reason": 0.25}, "tasks": [
    task("code-01", "code", 1.0), task("code-02", "code", 0.0, "truncated", 16384),
    task("reason-01", "reason", 1.0), task("reason-02", "reason", 0.0, "wrong", 900),
    task("reason-03", "reason", 0.0, "truncated", 16384)]}}
RERUN = {"alias": "m-think", "status": "tested", "suite": {"suite_sha": "s1", "by_category": {"code": 1.0}, "tasks": [
    task("code-02", "code", 1.0, "ok", 30000)]}, "rerun_budget": {"max_tokens": 49152, "timeout_s": 3600}}


def test_merge_replaces_only_the_rerun_tasks_and_keeps_the_original_result():
    m = tm.merge(BASE, RERUN)["suite"]
    by = {t["id"]: t for t in m["tasks"]}
    assert by["code-02"]["score"] == 1.0 and by["code-02"]["status"] == "ok"
    assert by["code-02"]["rerun"] == {"max_tokens": 49152, "timeout_s": 3600,
                                      "original": {"score": 0.0, "status": "truncated", "out_tokens": 16384}}
    assert by["reason-02"]["status"] == "wrong" and "rerun" not in by["reason-02"]   # not truncated, never touched
    assert by["reason-03"]["status"] == "truncated" and by["reason-03"]["score"] == 0.0  # uncovered cut-off survives
    assert m["by_category"] == {"code": 1.0, "reason": 0.3333}                       # recomputed from the merged tasks
    assert BASE["suite"]["tasks"][1]["status"] == "truncated"                         # inputs are not mutated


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


def test_merge_replaces_a_runtime_error_row_and_records_it_but_never_a_wrong_or_ok_one():
    # a Rapid HTTP 504 (server-side time limit under load) is a NON-result, not a model answer:
    # re-running it at low load must be spliceable, and the original stays under rerun.original.
    base = {"alias": "m", "status": "tested", "suite": {"suite_sha": "s1", "by_category": {}, "tasks": [
        task("code-03", "code", 0.0, "runtime-error", 0), task("code-04", "code", 1.0),
        task("reason-02", "reason", 0.0, "wrong", 900)]}}
    rerun = {"alias": "m", "status": "tested", "suite": {"suite_sha": "s1", "by_category": {}, "tasks": [
        task("code-03", "code", 1.0, "ok", 4000)]}, "rerun_budget": {"max_tokens": 49152, "timeout_s": 3600}}
    by = {t["id"]: t for t in tm.merge(base, rerun)["suite"]["tasks"]}
    assert by["code-03"]["status"] == "ok" and by["code-03"]["score"] == 1.0
    assert by["code-03"]["rerun"]["original"] == {"score": 0.0, "status": "runtime-error", "out_tokens": 0}
    assert by["code-04"]["status"] == "ok" and "rerun" not in by["code-04"]
    for keep in ("code-04", "reason-02"):      # an answered task (right or wrong) is never replaced
        bad = {**rerun, "suite": {**rerun["suite"], "tasks": [task(keep, "code", 1.0)]}}
        with pytest.raises(ValueError, match=keep):
            tm.merge(base, bad)


def test_merge_refuses_a_suite_less_row_by_name():
    # run_one returns rows without a suite for MISSING_ON_DISK / FAILED_to_start / low-memory skips
    for key in ("suite",):
        dead = {**RERUN}
        dead[key] = None            # the real shape: "suite": null (agents-a1-kimi rows carry exactly this)
        with pytest.raises(ValueError, match="no suite") as e:
            tm.merge(BASE, dead)
        assert "m-think" in str(e.value) and "tested" in str(e.value)   # names the offender, not just the shape
    nodict = {k: v for k, v in RERUN.items() if k != "suite"}
    with pytest.raises(ValueError, match="no suite"):
        tm.merge(BASE, nodict)


def test_cli_exits_non_zero_naming_the_offender_on_a_merge_refusal(tmp_path):
    (tmp_path / "base.json").write_text(json.dumps([BASE]))
    bad = {**RERUN, "suite": {**RERUN["suite"], "tasks": [task("reason-02", "reason", 1.0)]}}
    (tmp_path / "rerun.json").write_text(json.dumps([bad]))
    r = subprocess.run([sys.executable, tm.__file__, "--base", str(tmp_path / "base.json"),
                        "--rerun", str(tmp_path / "rerun.json"), "--out", str(tmp_path / "out.json")],
                       capture_output=True, text=True)
    assert r.returncode != 0 and "reason-02" in r.stderr, f"a policy violation must exit non-zero naming it: {r.stderr}"
    assert not (tmp_path / "out.json").exists()


def test_cli_help_lists_flags(tmp_path):
    h = subprocess.run([sys.executable, tm.__file__, "--help"], capture_output=True, text=True)
    assert h.returncode == 0 and "--base" in h.stdout and "--rerun" in h.stdout
    bad = subprocess.run([sys.executable, tm.__file__, "--base", str(tmp_path / "nope.json"), "--rerun", "x", "--out", "y"], capture_output=True, text=True)
    assert bad.returncode != 0 and "nope.json" in bad.stderr