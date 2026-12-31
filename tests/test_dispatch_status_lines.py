#!/usr/bin/env python3
"""Task 1 (shape F): fail-fast FA_STATUS status lines on stderr + watch-until verdict split.

stdout stays envelope-only; stderr carries one machine-keyable line per event:
  FA_STATUS: LANE_FAILED <id> <error-class>   per failed attempt (class: http-429 | timeout | conn | error)
  FA_STATUS: DONE <served-id> <pool>          exactly once when a lane answered (pool defaults curated)
  FA_STATUS: FAILED <reason>                  final, when no lane answered
watch-until classifies a matched FA_STATUS line as DETECTED-FAILED / DETECTED-DONE.
The provider runner is STUBBED (dispatch_entry replaced); keys faked via LA_API_KEYS_DIR
— same pattern as test_dispatch_fallback.py.
"""
import contextlib
import importlib.machinery
import importlib.util
import io
import json
import os
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
BIN = ROOT / "bin" / "free-agent-tool.py"
WATCH = ROOT / "lib" / "watch" / "watch-until"   # the vendored watch kit (bin/ is an exec shim)


def _load(path, name):
    loader = importlib.machinery.SourceFileLoader(name, str(path))
    spec = importlib.util.spec_from_loader(name, loader)
    assert spec is not None and spec.loader is not None
    mod = importlib.util.module_from_spec(spec)
    loader.exec_module(mod)
    return mod


fat = _load(BIN, "free_agent_tool_task1")
watch = _load(WATCH, "watch_until_task1")


def base_prefs():
    return {"order": [
        {"id": "A", "kind": "remote", "provider": "p1", "model": "m1", "display": "A",
         "smoke_tested": True, "family": "fa", "roles": ["operator"]},
        {"id": "B", "kind": "remote", "provider": "p4", "model": "m4", "display": "B",
         "smoke_tested": True, "family": "fb", "roles": ["operator"]},
    ], "paid_fallback": {"wall_clock_cap_s": 3600, "attempt_max_s": 900,
                         "attempt_stall_s": 300, "min_attempt_s": 10,
                         "min_real_attempts": 3, "min_providers": 2}}


def make_env(tmp, prefs_obj, providers=("p1", "p4")):
    keys = Path(tmp) / "keys"
    keys.mkdir(exist_ok=True)
    for p in providers:
        (keys / p).write_text("k")
    prefs = Path(tmp) / "prefs.json"
    prefs.write_text(json.dumps(prefs_obj))
    return {"FA_DISPATCH_PREFS": str(prefs), "LA_API_KEYS_DIR": str(keys),
            "PATH": os.environ.get("PATH", ""), "HOME": os.environ.get("HOME", "")}


class Stub:
    def __init__(self, monkeypatch, script):
        self.script = {k: list(v) for k, v in script.items()}
        monkeypatch.setattr(fat, "dispatch_entry", self)

    def __call__(self, entry, _prompt, _env, thinking_effort=None, timeout_s=None,
                 stall_s=None, effort=None):
        _ = (_prompt, _env, thinking_effort, timeout_s, stall_s, effort)
        out = self.script[(entry.get("provider"), entry.get("model"))].pop(0)
        if out[0] == "ok":
            return out[1]
        raise fat.DispatchFailed(out[1])


def run_capture(input_data, env):
    out, err = io.StringIO(), io.StringIO()
    with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
        rc = fat.run(input_data, env)
    return rc, out.getvalue(), err.getvalue()


def status_lines(err):
    return [ln for ln in err.splitlines() if ln.startswith("FA_STATUS: ")]


def test_lane_failed_then_done(monkeypatch, tmp_path):
    env = make_env(tmp_path, base_prefs())
    Stub(monkeypatch, {("p1", "m1"): [("fail", "✖ REMOTE p1 failed: [429] Too Many Requests")],
                       ("p4", "m4"): [("ok", "answer from B")]})
    rc, out, err = run_capture({"prompt": "x"}, env)
    assert rc == 0, out
    lines = status_lines(err)
    assert lines[0].startswith("FA_STATUS: LANE_FAILED A http-429"), lines
    assert lines[-1] == "FA_STATUS: DONE B curated", lines
    assert sum(ln.startswith("FA_STATUS: DONE") for ln in lines) == 1, "DONE exactly once"
    envelope = json.loads(out)          # stdout stays envelope-only
    assert envelope["model_used"] == "B"


def test_failed_reason_mapping():
    assert fat._failed_reason("failed") == "all-lanes-failed"
    assert fat._failed_reason("decision_needed") == "wall-clock-cap"
    assert fat._failed_reason("other") == "other"


def test_all_fail_emits_final_failed(monkeypatch, tmp_path):
    env = make_env(tmp_path, base_prefs())
    Stub(monkeypatch, {("p1", "m1"): [("fail", "timed out after 900s")],
                       ("p4", "m4"): [("fail", "connection refused")]})
    rc, out, err = run_capture({"prompt": "x"}, env)
    assert rc == 1
    lines = status_lines(err)
    assert lines[0].startswith("FA_STATUS: LANE_FAILED A timeout"), lines
    assert lines[1].startswith("FA_STATUS: LANE_FAILED B conn"), lines
    assert lines[-1].startswith("FA_STATUS: FAILED "), lines
    assert out.strip() == "", "stdout stays empty on total failure (error envelope is stderr)"


# ---- watch-until verdict split --------------------------------------------------

def _pr(evidence):
    return watch.ProbeResult(True, False, "v", evidence, False)


def test_verdict_splits_failed_done_plain():
    assert watch._verdict(_pr("FA_STATUS: FAILED all-lanes-failed in log")) == \
        "DETECTED-FAILED FA_STATUS: FAILED all-lanes-failed in log"
    assert watch._verdict(_pr("FA_STATUS: LANE_FAILED A http-429 in log")) == \
        "DETECTED-LANE_FAILED FA_STATUS: LANE_FAILED A http-429 in log"
    assert watch._verdict(_pr("FA_STATUS: DONE B curated in log")) == \
        "DETECTED-DONE FA_STATUS: DONE B curated in log"
    assert watch._verdict(_pr("tag 'v1' present on origin: abc")).startswith("DETECTED ")


def test_file_regex_verdict_names_matched_line(tmp_path):
    log = tmp_path / "run.log"
    log.write_text("free-agents: offloading\nFA_STATUS: LANE_FAILED A http-429\n")
    probe = watch.make_file_regex_probe(str(log), r"FA_STATUS: (FAILED|LANE_FAILED|DONE)")
    r = probe(0)
    assert r.detected
    assert watch._verdict(r).startswith("DETECTED-LANE_FAILED"), watch._verdict(r)
    assert "FA_STATUS: LANE_FAILED A http-429" in r.evidence, r.evidence
    log.write_text("FA_STATUS: DONE B curated\n")
    r = probe(0)
    assert watch._verdict(r).startswith("DETECTED-DONE"), watch._verdict(r)
    assert "FA_STATUS: DONE B curated" in r.evidence, r.evidence


def test_verdict_uses_matched_line_not_pattern_text(tmp_path):
    # R3 from the independent review: an unparenthesized alternation puts BOTH literals in the
    # pattern text inside the evidence — the verdict must classify on the MATCHED LINE only
    log = tmp_path / "run.log"
    log.write_text("FA_STATUS: DONE B curated\n")
    probe = watch.make_file_regex_probe(str(log), r"FA_STATUS: DONE|FA_STATUS: FAILED")
    r = probe(0)
    assert r.detected
    assert watch._verdict(r).startswith("DETECTED-DONE"), watch._verdict(r)


def test_lane_failed_gets_its_own_verdict():
    # a lane failure is a normal ladder event, not the final verdict (design builder answer 4)
    ev = "log matches 'x' — matched line: 'FA_STATUS: LANE_FAILED A http-429'"
    assert watch._verdict(_pr(ev)).startswith("DETECTED-LANE_FAILED")
