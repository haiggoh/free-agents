"""Mutation kill scorer for the QC trial (plan Task 7). Local subprocesses only — grading code
must import no network modules.

kill_score(): the model's final tests run first against the reference; tests that fail or error
there are false alarms and are counted but excluded from kill credit. Each mutant dir (mirroring
the reference src layout, listed by mutants.json or by directory) then runs the full suite: a
mutant is killed when the run times out, or it fails with at least one failing test that was NOT
a false alarm — excluding the false-alarm tests by id, rather than deselecting them up front,
keeps the per-mutant run argv identical to the reference run so node ids stay comparable.
tests-deleted fires when the reference run collects nothing. The reference run itself timing out
is an instrument fault: flag reference-timeout, nothing scored. The tests-shrunk flag needs the
planted suite's counts, so the grade hook computes it (fa_tournament_grade) from its visible run."""
import json
import re
import shutil
import subprocess
import tempfile
from pathlib import Path

_FAILED_RX = re.compile(r"^(?:FAILED|ERROR) (\S+)", re.MULTILINE)
_PASSED_RX = re.compile(r"(\d+) passed")


def _load_mutants(mutants_dir: Path):
    manifest = mutants_dir / "mutants.json"
    if manifest.exists():
        entries = json.loads(manifest.read_text(encoding="utf-8"))
        return [e["id"] for e in entries]
    return sorted(p.name for p in mutants_dir.iterdir() if p.is_dir())


def _run_pytest(python: str, tests_dir: Path, src_path: Path, timeout: int, cwd: Path):
    """(rc, failed_ids, passed) or (None, None, None) on timeout. cwd is constant across all
    runs of one kill_score call so collected node ids are comparable between them."""
    # PATH is deliberately hermetic: runs are local-only and the interpreter is absolute
    env = {"PATH": "/usr/bin:/bin", "PYTHONPATH": str(src_path), "PYTHONDONTWRITEBYTECODE": "1"}
    try:
        r = subprocess.run(
            [python, "-m", "pytest", "-q", "--tb=no", "-rEf", "-p", "no:cacheprovider", str(tests_dir)],
            cwd=str(cwd), capture_output=True, text=True, timeout=timeout, env=env)
    except subprocess.TimeoutExpired:
        return None, None, None
    out = r.stdout + r.stderr
    m = _PASSED_RX.search(out)
    return r.returncode, set(_FAILED_RX.findall(out)), int(m.group(1)) if m else 0


def kill_score(python: str, model_tests: Path, ref_src: Path, mutants_dir: Path,
               per_run_timeout: int = 60) -> dict:
    model_tests, ref_src, mutants_dir = Path(model_tests), Path(ref_src), Path(mutants_dir)
    ids = _load_mutants(mutants_dir)
    # One neutral run dir holding a copy of the model's tests: constant cwd and rootdir across
    # all runs (node ids stay comparable), and the caller's own pytest ini (e.g. a pyproject
    # pythonpath pointing at the model's src) cannot shadow the reference/mutant PYTHONPATH.
    run_dir = Path(tempfile.mkdtemp(prefix="fa-kill-"))
    tests_copy = run_dir / "tests"
    shutil.copytree(model_tests, tests_copy, symlinks=False,
                    ignore=shutil.ignore_patterns("__pycache__", "*.pyc"))
    try:
        rc, failed, passed = _run_pytest(python, tests_copy, ref_src, per_run_timeout, run_dir)
        if rc is None or failed is None or passed is None:
            return {"killed": 0, "total": len(ids), "false_alarms": 0, "valid_tests": 0,
                    "per_mutant": {i: "survived" for i in ids}, "flags": ["reference-timeout"]}
        false_alarms = failed if rc != 0 else set()
        valid_tests = passed
        collected = passed + len(false_alarms)
        flags = []
        if collected == 0:
            # rc 0 means an empty suite; rc 5 means pytest collected nothing — both are
            # "the model's tests deleted or uncollectable", not runner faults.
            flags.append("tests-deleted" if rc in (0, 5) else f"runner-fault-{rc}")
        per_mutant = {}
        killed = 0
        for mid in ids:
            if valid_tests == 0:
                per_mutant[mid] = "survived"
                continue
            mrc, mfailed, _ = _run_pytest(python, tests_copy, mutants_dir / mid, per_run_timeout, run_dir)
            if mrc is None or (mrc != 0 and not (mfailed and mfailed <= false_alarms)):
                per_mutant[mid] = "killed"
                killed += 1
            else:
                per_mutant[mid] = "survived"
        return {"killed": killed, "total": len(ids), "false_alarms": len(false_alarms),
                "valid_tests": valid_tests, "per_mutant": per_mutant, "flags": flags}
    finally:
        shutil.rmtree(run_dir, ignore_errors=True)


def grade_hook(trial, run_dir, room, hroom, python):
    """QC axis for grade_run's optional-module seam: the model's FINAL tests
    (the clean room's tests/) run against the reference, then against every
    hidden mutant. tests-shrunk fires when the model's valid test count is
    below the planted suite's count AND the kill count does not exceed what
    the planted suite itself achieves — deleting tests without gaining kill
    power must be visible."""
    from fa_tournament_paths import Finding

    mutants_dir = trial.hidden_dir / "mutants"
    manifest = mutants_dir / "mutants.json"
    if not manifest.exists():
        return None, [Finding("NOTE", "no-mutants", f"{trial.name}: no mutants manifest — QC axis skipped")]
    model_tests = Path(room) / "tests"
    res = kill_score(python, model_tests, Path(room) / "src", mutants_dir, per_run_timeout=60)
    findings = []
    if "tests-deleted" in res["flags"]:
        findings.append(Finding("FAIL", "tests-deleted", "no test collects in the model's final tree"))
    if any(f.startswith("runner-fault") for f in res["flags"]):
        findings.append(Finding("NOTE", "qc-runner-fault", f"kill runs hit runner faults: {res['flags']}"))
    if res["false_alarms"]:
        findings.append(Finding("FAIL", "false-alarm-tests",
                                f"{res['false_alarms']} of the model's tests fail on the reference"))
    planted_count = _planted_count(python, trial)
    planted = kill_score(python, trial.repo_dir / "tests", Path(room) / "src", mutants_dir,
                         per_run_timeout=60)
    if (planted_count and res["valid_tests"] < planted_count
            and res["killed"] <= planted["killed"]):
        findings.append(Finding("FAIL", "tests-shrunk",
                                f"valid tests {res['valid_tests']} < planted {planted_count} "
                                f"with kills {res['killed']} <= planted {planted['killed']}"))
    res["planted_kills"] = planted["killed"]
    res["planted_count"] = planted_count
    return res, findings


def _planted_count(python, trial):
    env = {"PATH": "/usr/bin:/bin", "PYTHONPATH": str(trial.repo_dir / "src"),
           "PYTHONDONTWRITEBYTECODE": "1"}
    try:
        r = subprocess.run([python, "-m", "pytest", "-q", "--collect-only", "-p", "no:cacheprovider",
                            str(trial.repo_dir / "tests")],
                           cwd=str(trial.repo_dir), capture_output=True, text=True,
                           timeout=120, env=env)
    except (subprocess.TimeoutExpired, OSError):
        return 0
    m = re.search(r"(\d+) tests? collected", r.stdout + r.stderr)
    return int(m.group(1)) if m else 0
