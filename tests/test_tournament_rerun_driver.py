"""The detached rerun driver (bin/tournament-reruns.sh) — the SHIPPED path, driven for real:
a temp worktree with argv-logging stubs for dispatch and merge, a temp HOME, a real bash run.
Nothing inside the driver is monkeypatched; every assertion is on side effects on disk.
"""
import json, os, subprocess, sys, time

WT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DRIVER = os.path.join(WT, "bin", "tournament-reruns.sh")
STUB_DISPATCH = '''#!/usr/bin/env python3
import json, os, sys, time
args = sys.argv[1:]
open(os.environ["ARGV_LOG"], "a").write("dispatch " + " ".join(args) + "\\n")
if os.environ.get("STUB_SLEEP"): time.sleep(float(os.environ["STUB_SLEEP"]))
row = {"alias": os.environ.get("STUB_ALIAS", "A"), "status": "tested",
       "suite": {"suite_sha": "s1", "by_category": {"code": 1.0}, "tasks": []}}
outdir = os.path.join(os.environ["HOME"], ".claude", "logs",
                      "tournament-" + time.strftime("%Y%m%d", time.gmtime()) + "-suite")
os.makedirs(outdir, exist_ok=True)
json.dump([row], open(os.path.join(outdir, "results.json"), "w"))
'''
STUB_MERGE = '''#!/usr/bin/env python3
import json, os, sys
open(os.environ["ARGV_LOG"], "a").write("merge " + " ".join(sys.argv[1:]) + "\\n")
a = dict(zip(sys.argv[1::2], sys.argv[2::2]))
json.dump({"argv": sys.argv[1:]}, open(a["--out"], "w"))      # the deliverable marker the driver keys on
'''

PART = [{"alias": "A", "status": "tested", "role": "r",
         "suite": {"suite_sha": "s1", "by_category": {"code": 0.5, "reason": 0.25}, "tasks": [
             {"id": "code-01", "category": "code", "score": 1.0, "status": "ok", "out_tokens": 900},
             {"id": "code-02", "category": "code", "score": 0.0, "status": "truncated", "out_tokens": 16384},
             {"id": "reason-01", "category": "reason", "score": 1.0, "status": "ok", "out_tokens": 900},
             {"id": "reason-03", "category": "reason", "score": 0.0, "status": "truncated", "out_tokens": 16384}]}}]


def _tree(tmp_path):
    wt, out = str(tmp_path / "wt"), str(tmp_path / "out")
    (tmp_path / "wt" / "bin").mkdir(parents=True)
    (tmp_path / "out").mkdir()
    for name, body in (("tournament-dispatch.py", STUB_DISPATCH), ("tournament_merge.py", STUB_MERGE)):
        p = tmp_path / "wt" / "bin" / name
        p.write_text(body)
        p.chmod(0o755)
    (tmp_path / "out" / "part-A.json").write_text(json.dumps(PART))
    (tmp_path / "argv.log").write_text("")
    return wt, out


def _run(tmp_path, wt, out, alias="A"):
    env = dict(os.environ, WT=wt, PORT="8021", HOME=str(tmp_path), ARGV_LOG=str(tmp_path / "argv.log"),
               STUB_ALIAS=alias)
    t0 = time.monotonic()
    r = subprocess.run(["bash", DRIVER, out], capture_output=True, text=True, env=env, timeout=120)
    return r, time.monotonic() - t0


def test_driver_reruns_only_the_truncated_ids_and_merges_once_idempotently(tmp_path):
    wt, out = _tree(tmp_path)
    r, _ = _run(tmp_path, wt, out)
    assert r.returncode == 0, r.stdout + r.stderr
    argv = (tmp_path / "argv.log").read_text()
    assert argv.count("dispatch ") == 1
    assert "--tasks code-02,reason-03" in argv                     # exactly the truncated ids, in file order
    assert "--rerun-max-tokens 49152" in argv and "--rerun-timeout 3600" in argv
    assert "--suite" in argv and "--perf-runs" not in argv          # no perf probe on a targeted rerun
    assert argv.count("merge ") == 1, (tmp_path / "out" / "task6-reruns.log").read_text()
    assert "NO-MATCHING" not in (tmp_path / "out" / "task6-reruns.log").read_text()
    assert (tmp_path / "out" / "merged-A.json").exists()
    (tmp_path / "out" / "part-A.json").write_text(json.dumps(PART))  # identical bytes before/after proved by:
    before = (tmp_path / "out" / "part-A.json").read_bytes()
    r2, _ = _run(tmp_path, wt, out)                                 # second run: idempotent on the DELIVERABLE
    assert r2.returncode == 0
    assert (tmp_path / "argv.log").read_text().count("dispatch ") == 1, "a finished alias must not rerun"
    assert (tmp_path / "out" / "part-A.json").read_bytes() == before
    # D1: a failed merge leaves rerun- without merged-; the fixed key RETRIES, the old key dropped the alias forever
    (tmp_path / "out" / "merged-A.json").unlink()
    r3, _ = _run(tmp_path, wt, out)
    assert r3.returncode == 0
    assert (tmp_path / "argv.log").read_text().count("dispatch ") == 2, "a failed merge must retry, not silently skip"
    assert (tmp_path / "out" / "merged-A.json").exists()


def test_driver_never_deletes_a_preexisting_results_file(tmp_path):
    # the 0.99.0 pre-ship review finding: on the FIRST loop iteration PREV picked the newest
    # pre-existing full-suite results.json and `rm -f`'d it — the whole field's rows, gone
    # before any rerun existed to replace them. The alias-verify check already guards
    # misidentification; the driver must never delete.
    wt, out = _tree(tmp_path)
    # _run sets HOME=tmp_path (not tmp_path/home): the driver's glob must actually SEE the plant
    field_dir = tmp_path / ".claude" / "logs" / "tournament-20260101-suite"
    field_dir.mkdir(parents=True)
    planted = field_dir / "results.json"
    planted.write_text(json.dumps([{"alias": "FIELD", "rows": "the whole field run"}]))
    r, _ = _run(tmp_path, wt, out)
    assert r.returncode == 0, r.stderr
    assert json.loads(planted.read_text())[0]["alias"] == "FIELD", \
        "a pre-existing results file must survive the driver run"


def test_driver_never_merges_a_row_for_another_alias(tmp_path):
    wt, out = _tree(tmp_path)                                       # stub dispatch writes a row aliased B
    r, _ = _run(tmp_path, wt, out, alias="B")
    assert r.returncode == 0
    assert not (tmp_path / "out" / "merged-A.json").exists()
    assert (tmp_path / "out" / "rerun-A.json").exists() is False    # nothing carries B's row as A's rerun
    log = (tmp_path / "out" / "task6-reruns.log").read_text()
    assert "B" in log or "NO-MATCH" in log, log                     # the mismatch is logged, not silent


def test_driver_waits_while_another_dispatch_holds_the_scratch_port(tmp_path):
    wt, out = _tree(tmp_path)
    blocker = subprocess.Popen([sys.executable, os.path.join(wt, "bin", "tournament-dispatch.py"), "--blocker"],
                               env=dict(os.environ, ARGV_LOG=str(tmp_path / "argv.log"),
                                        STUB_SLEEP="3", STUB_ALIAS="A", HOME=str(tmp_path)),
                               stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    try:
        time.sleep(0.8)
        r, elapsed = _run(tmp_path, wt, out)
        assert r.returncode == 0, r.stdout + r.stderr
        assert elapsed >= 3.0, f"driver started while the scratch port was held (elapsed {elapsed:.1f}s)"
    finally:
        blocker.wait(timeout=30)