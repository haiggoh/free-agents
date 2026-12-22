"""tournament-dispatch.py registry + Rapid launch args (Qwen-family tournament, 2026-12)."""
import importlib.util, os, subprocess, pytest

HERE = os.path.dirname(os.path.abspath(__file__))
SPEC = importlib.util.spec_from_file_location("td", os.path.join(HERE, "..", "bin", "tournament-dispatch.py"))
td = importlib.util.module_from_spec(SPEC); SPEC.loader.exec_module(td)

QWEN_FIELD = {
    "Qwen3.6-27B-UD-MLX-4bit", "Qwen3.6-35B-A3B-4bit", "qwen36-35b-a3b-mlx4-text", "Qwen3.8-27B-4bit",
    "qwen-agentworld-4bit", "Qwen4-35B-A3B-MLX-AD-4bit", "KAT-Coder-V2.5-Dev-OptiQ-4bit",
    "kat-v2.5-6bit-xl", "Ornith-1.5-35B-A3B-MLX-4bit", "agents-a1-kimi-bf16",
    "Ternary-Bonsai-27B-mlx-2bit", "Qwen3-Coder-Next-4bit", "Qwen3-Next-80B-A3B-Thinking-4bit",
}

def test_models_registry_is_consistent():
    aliases = [m["alias"] for m in td.MODELS]
    assert len(aliases) == len(set(aliases))
    for m in td.MODELS:
        assert m["serve"] in {"vllm", "mlx_lm", "rapid", "omlx"}, m["alias"]
        for k in ("dir", "role", "thinking"):
            assert k in m, (m["alias"], k)

def test_qwen_field_covers_every_model_on_rapid():
    field = [m for m in td.MODELS if m.get("field") == "qwen"]
    assert {m["dir"] for m in field} == QWEN_FIELD
    assert all(m["serve"] == "rapid" for m in field)
    # every model runs non-thinking exactly once, except the thinking-only checkpoint
    for d in QWEN_FIELD - {"Qwen3-Next-80B-A3B-Thinking-4bit"}:
        assert sum(1 for m in field if m["dir"] == d and m["thinking"] != "true") == 1, d

@pytest.fixture
def captured(monkeypatch, tmp_path):
    seen = {}
    monkeypatch.setenv("LA_TOURNEY_RAPID_BIN", "/fake/rapid")
    monkeypatch.setattr(td, "CONFIG_DIR", str(tmp_path))
    monkeypatch.setattr(td, "LOG_BASE", str(tmp_path / "log"))
    monkeypatch.setattr(td.subprocess, "run", lambda *a, **k: subprocess.CompletedProcess(a, 0, "", ""))
    class P:
        def __init__(self, args, **k): seen["args"] = args
    monkeypatch.setattr(td.subprocess, "Popen", P)
    return seen

def _arg(args, flag):
    return args[args.index(flag) + 1]

def test_rapid_defaults_unchanged(captured):
    td.launch_rapid(dict(alias="x", dir="Qwen4-35B-A3B-MLX-AD-4bit", thinking="false"), 8021)
    a = captured["args"]
    assert _arg(a, "--resident-memory-limit-gb") == "48"
    assert "--no-spec-decode" in a and "--speculative-config" not in a
    assert "--no-thinking" in a

def test_rapid_entry_overrides_memory_and_spec(captured):
    spec = {"method": "mtp", "model": "/m/Qwen3.8-27B-MTP-4bit", "num_speculative_tokens": 3}
    td.launch_rapid(dict(alias="x", dir="Qwen3.8-27B-4bit", thinking="true",
                         rapid_mem_gb=72, rapid_spec=spec), 8021)
    a = captured["args"]
    assert _arg(a, "--resident-memory-limit-gb") == "72"
    assert "--no-spec-decode" not in a
    assert td.json.loads(_arg(a, "--speculative-config")) == spec
    assert "--no-thinking" not in a


def test_rapid_server_timeout_is_raised_only_when_asked_and_never_lowered(captured):
    # Rapid's OWN request timeout defaults to 1800 s and answers HTTP 504 at that mark whatever the client
    # allows: the 2026-12-20 rerun of three long-thinking tasks (client timeout 3600) died at exactly 1800 s, 0 tokens.
    m = dict(alias="x", dir="Qwen3.6-27B-4bit", thinking="true")
    td.launch_rapid(m, 8021)
    assert "--timeout" not in captured["args"]                   # normal runs stay byte-identical
    td.launch_rapid(m, 8021, request_timeout_s=3600)
    assert _arg(captured["args"], "--timeout") == "3600"
    td.launch_rapid(m, 8021, request_timeout_s=1200)
    assert "--timeout" not in captured["args"]                   # a shorter ask never lowers Rapid's default


def test_rerun_launches_rapid_with_the_rerun_timeout(monkeypatch, tmp_path):
    seen = {}
    (tmp_path / "m").mkdir()
    monkeypatch.setattr(td, "MODELS_DIR", str(tmp_path))
    for name, fn in [("models_up", lambda port: []), ("dir_size_gb", lambda p: 1.0), ("free_ram_gb", lambda: 100.0),
                     ("kill_port", lambda port: None), ("write_server_meta", lambda *a: None),
                     ("wait_ready", lambda *a: ["al"]), ("probe_model", lambda *a, **k: {})]:
        monkeypatch.setattr(td, name, fn)
    monkeypatch.setattr(td.time, "sleep", lambda s: None)
    class P: pid = 1
    def fake_launch(m, port, request_timeout_s=None):
        seen["timeout"] = request_timeout_s
        return P(), "x"
    monkeypatch.setattr(td, "launch_rapid", fake_launch)
    monkeypatch.setattr(td.tournament_suite, "run_suite",
                        lambda *a, **k: {"suite_sha": "s", "tasks": [], "by_category": {}})
    m = dict(alias="al", dir="m", serve="rapid", tool_parser=None, role="r", thinking="true")
    td.run_one(m, 8000, 8021, suite=True, rerun=dict(tasks={"code-03"}, max_tokens=49152, timeout_s=3600))
    assert seen["timeout"] == 3600


@pytest.mark.parametrize("thinking,max_tokens,timeout_s", [("false", 4096, 300), ("true", 16384, 1200)])
def test_run_one_with_suite_runs_suite_and_perf_then_kills(monkeypatch, tmp_path, thinking, max_tokens, timeout_s):
    calls, killed = {}, []
    (tmp_path / "m").mkdir()
    monkeypatch.setattr(td, "MODELS_DIR", str(tmp_path))
    monkeypatch.setattr(td, "models_up", lambda port: [])
    monkeypatch.setattr(td, "dir_size_gb", lambda p: 1.0)
    monkeypatch.setattr(td, "free_ram_gb", lambda: 100.0)
    monkeypatch.setattr(td, "kill_port", lambda port: killed.append(port))
    monkeypatch.setattr(td.time, "sleep", lambda s: None)
    monkeypatch.setattr(td, "write_server_meta", lambda *a: None)
    class P: pid = 4242
    monkeypatch.setattr(td, "launch_rapid", lambda m, port: (P(), str(tmp_path / "log")))
    monkeypatch.setattr(td, "wait_ready", lambda *a: ["al"])
    monkeypatch.setattr(td, "probe_model", lambda *a, **k: {"hello": {}})
    def fake_suite(port, model_id, tasks_path, max_tokens, timeout_s, only=None):
        calls["suite"] = (port, model_id, os.path.basename(tasks_path), max_tokens, timeout_s)
        assert not killed[1:], "suite must run while the server is still up"
        return {"suite_sha": "s", "tasks": [], "by_category": {"code": 1.0}}
    # unchanged: fake_suite already takes tasks_path positionally
    monkeypatch.setattr(td.tournament_suite, "run_suite", fake_suite)
    monkeypatch.setattr(td.tournament_suite, "perf_probe_repeated",
                        lambda port, mid, pid, runs: calls.setdefault("perf", (port, mid, pid, runs)) and [])
    m = dict(alias="al", dir="m", serve="rapid", tool_parser=None, role="r", thinking=thinking)
    res = td.run_one(m, 8000, 8021, suite=True)
    assert calls["suite"] == (8021, "al", "tasks.json", max_tokens, timeout_s)
    assert calls["perf"] == (8021, "al", 4242, 3)  # >= 3 runs: one speed sample is not a property
    assert res["suite"]["suite_sha"] == "s" and "perf" in res
    assert killed[-1] == 8021


def test_run_one_without_suite_skips_it(monkeypatch, tmp_path):
    (tmp_path / "m").mkdir()
    monkeypatch.setattr(td, "MODELS_DIR", str(tmp_path))
    for name, fn in [("models_up", lambda port: []), ("dir_size_gb", lambda p: 1.0), ("free_ram_gb", lambda: 100.0),
                     ("kill_port", lambda port: None), ("write_server_meta", lambda *a: None),
                     ("wait_ready", lambda *a: ["al"]), ("probe_model", lambda *a, **k: {})]:
        monkeypatch.setattr(td, name, fn)
    monkeypatch.setattr(td.time, "sleep", lambda s: None)
    class P: pid = 1
    monkeypatch.setattr(td, "launch_rapid", lambda m, port: (P(), "x"))
    monkeypatch.setattr(td.tournament_suite, "run_suite", lambda *a, **k: pytest.fail("suite ran without --suite"))
    res = td.run_one(dict(alias="al", dir="m", serve="rapid", tool_parser=None, role="r", thinking="false"), 8000, 8021)
    assert "suite" not in res


# Chat templates that carry an enable_thinking switch (grep of ~/.models/<dir>/chat_template.jinja, 2026-12-15):
# every field model but the two below. Thinking is part of the test: reasoning-reliant models are hamstrung
# with it off, others may do best without it — which, per model, is an OPEN question the run must answer.
NO_TOGGLE = {"Qwen3-Coder-Next-4bit": "no think support in its template",
             "Qwen3-Next-80B-A3B-Thinking-4bit": "always thinks (thinking-only checkpoint)"}


def test_every_toggleable_model_is_tested_with_and_without_thinking():
    field = [m for m in td.MODELS if m.get("field") == "qwen"]
    for d in QWEN_FIELD - set(NO_TOGGLE):
        modes = {m["thinking"] for m in field if m["dir"] == d}
        assert modes == {"true", "false"}, (d, modes)
    assert {m["thinking"] for m in field if m["dir"] == "Qwen3-Next-80B-A3B-Thinking-4bit"} == {"true"}
    assert {m["thinking"] for m in field if m["dir"] == "Qwen3-Coder-Next-4bit"} == {"false"}


def test_field_thinking_and_parser_assignments_are_pinned():
    field = [m for m in td.MODELS if m.get("field") == "qwen"]
    assert "qwen3-next-80b-think" in {m["alias"] for m in field if m["thinking"] == "true"}
    # qwen3_coder_xml for the whole field (a TEST CANDIDATE) EXCEPT the Qwen3-Next Thinking checkpoint: it writes
    # <tool_call>{json}</tool_call>, which Rapid's own help assigns to `qwen3` (measured 2026-12-17: under
    # qwen3_coder_xml all four of its tool tasks recorded ZERO calls — a parser failure, not a model score)
    got = {m["alias"]: m.get("rapid_parser") for m in field}
    assert got.pop("qwen3-next-80b-think") == "qwen3"
    assert set(got.values()) == {"qwen3_coder_xml"}     # empty = tool calls untested


def test_frozen_task_file_path_resolves():
    assert os.path.isfile(td.SUITE_TASKS)


def _stub_run_one(monkeypatch, tmp_path, free_gb):
    (tmp_path / "m").mkdir(exist_ok=True)
    monkeypatch.setattr(td, "MODELS_DIR", str(tmp_path))
    monkeypatch.setattr(td, "models_up", lambda port: [])
    monkeypatch.setattr(td, "dir_size_gb", lambda p: 30.0)
    monkeypatch.setattr(td, "free_ram_gb", lambda: free_gb)
    monkeypatch.setattr(td, "kill_port", lambda port: None)
    monkeypatch.setattr(td.time, "sleep", lambda s: None)


def test_low_memory_skips_with_recorded_reason_and_never_launches(monkeypatch, tmp_path):
    _stub_run_one(monkeypatch, tmp_path, free_gb=20.0)  # needs 30 + HEADROOM_GB
    monkeypatch.setattr(td, "launch_rapid", lambda *a: pytest.fail("launched despite low memory"))
    res = td.run_one(dict(alias="al", dir="m", serve="rapid", tool_parser=None, role="r", thinking="false"), 8000, 8021)
    assert res["status"].startswith("SKIPPED_low_memory") and "20G" in res["status"]


def test_dead_server_fails_fast_not_after_the_ready_timeout(monkeypatch, tmp_path):
    _stub_run_one(monkeypatch, tmp_path, free_gb=100.0)
    class Dead:
        pid = 1
        def poll(self): return 1  # the server exited at once (e.g. Rapid has no loader for the model)
    monkeypatch.setattr(td, "launch_rapid", lambda m, port: (Dead(), str(tmp_path / "log")))
    monkeypatch.setattr(td, "write_server_meta", lambda *a: None)
    monkeypatch.setattr(td, "models_up", lambda port: None)
    monkeypatch.setattr(td, "READY_TIMEOUT", 8)  # a stalled wait fails the < 5 s bound below
    t0 = td.time.monotonic()
    res = td.run_one(dict(alias="al", dir="m", serve="rapid", tool_parser=None, role="r", thinking="false"), 8000, 8021)
    assert res["status"] == "FAILED_to_start" and td.time.monotonic() - t0 < 5


def test_main_suite_flag_reaches_run_one_and_results_are_written(monkeypatch, tmp_path):
    import json, sys, types
    seen = {}
    monkeypatch.setitem(sys.modules, "server_holders", types.SimpleNamespace(
        add=lambda *a: "h", release=lambda *a: None))
    monkeypatch.setattr(td, "HOME", str(tmp_path))
    monkeypatch.setattr(td, "free_ram_gb", lambda: 99.0)
    def fake_run_one(m, op, sc, suite=False, perf_runs=3, rerun=None, tasks_path=None):
        seen.setdefault("calls", []).append((m["alias"], sc, suite, perf_runs))
        return {"alias": m["alias"], "role": m["role"], "status": "tested",
                "suite": {"suite_sha": "s", "tasks": [], "by_category": {"code": 1.0}}}
    monkeypatch.setattr(td, "run_one", fake_run_one)
    monkeypatch.setattr(sys, "argv", ["tournament-dispatch.py", "--only", "qwen4-35b-a3b-ad4", "--suite",
                                      "--scratch-port", "8021", "--perf-runs", "4"])
    td.main()
    assert seen["calls"] == [("qwen4-35b-a3b-ad4", 8021, True, 4)]
    outdirs = [d for d in (tmp_path / ".claude" / "logs").iterdir() if d.name.endswith("-suite")]
    assert len(outdirs) == 1
    assert json.loads((outdirs[0] / "results.json").read_text())[0]["suite"]["suite_sha"] == "s"
    assert (outdirs[0] / "results.md").exists()


def test_targeted_rerun_runs_only_the_named_tasks_with_the_bigger_budget_and_skips_perf(monkeypatch, tmp_path):
    seen = {}
    (tmp_path / "m").mkdir()
    monkeypatch.setattr(td, "MODELS_DIR", str(tmp_path))
    for name, fn in [("models_up", lambda port: []), ("dir_size_gb", lambda p: 1.0), ("free_ram_gb", lambda: 100.0),
                     ("kill_port", lambda port: None), ("write_server_meta", lambda *a: None),
                     ("wait_ready", lambda *a: ["al"]), ("probe_model", lambda *a, **k: {})]:
        monkeypatch.setattr(td, name, fn)
    monkeypatch.setattr(td.time, "sleep", lambda s: None)
    class P: pid = 1
    monkeypatch.setattr(td, "launch_rapid", lambda m, port, request_timeout_s=None: (P(), "x"))
    def fake_suite(port, model_id, tasks_path, max_tokens, timeout_s, only=None):
        seen["suite"] = (max_tokens, timeout_s, only)
        return {"suite_sha": "s", "tasks": [], "by_category": {}}
    monkeypatch.setattr(td.tournament_suite, "run_suite", fake_suite)
    monkeypatch.setattr(td.tournament_suite, "perf_probe_repeated", lambda *a, **k: pytest.fail("perf re-run on a targeted rerun"))
    m = dict(alias="al", dir="m", serve="rapid", tool_parser=None, role="r", thinking="true")
    res = td.run_one(m, 8000, 8021, suite=True, rerun=dict(tasks={"code-02"}, max_tokens=49152, timeout_s=3600))
    assert seen["suite"] == (49152, 3600, {"code-02"}) and res["rerun_budget"] == {"max_tokens": 49152, "timeout_s": 3600}
    assert "perf" not in res


def test_main_passes_the_rerun_flags_through(monkeypatch, tmp_path):
    import sys, types
    seen = {}
    monkeypatch.setitem(sys.modules, "server_holders", types.SimpleNamespace(add=lambda *a: "h", release=lambda *a: None))
    monkeypatch.setattr(td, "HOME", str(tmp_path)); monkeypatch.setattr(td, "free_ram_gb", lambda: 99.0)
    def fake_run_one(m, op, sc, suite=False, perf_runs=3, rerun=None, tasks_path=None):
        seen["rerun"] = rerun; return {"alias": m["alias"], "role": m["role"], "status": "tested"}
    monkeypatch.setattr(td, "run_one", fake_run_one)
    monkeypatch.setattr(sys, "argv", ["tournament-dispatch.py", "--only", "qwen4-35b-a3b-ad4", "--suite", "--tasks", "code-02,reason-03",
                                      "--rerun-max-tokens", "49152", "--rerun-timeout", "3600"])
    td.main()
    assert seen["rerun"] == {"tasks": {"code-02", "reason-03"}, "max_tokens": 49152, "timeout_s": 3600}
    monkeypatch.setattr(sys, "argv", ["tournament-dispatch.py", "--only", "qwen4-35b-a3b-ad4", "--suite", "--tasks", "code-02"])
    with pytest.raises(SystemExit):   # --tasks without an explicit bigger budget would silently repeat the same cut-off
        td.main()


def test_main_tasks_without_suite_exits_naming_it(monkeypatch, tmp_path):
    import sys
    monkeypatch.setitem(sys.modules, "server_holders", __import__("types").SimpleNamespace(add=lambda *a: "h", release=lambda *a: None))
    monkeypatch.setattr(td, "HOME", str(tmp_path)); monkeypatch.setattr(td, "free_ram_gb", lambda: 99.0)
    monkeypatch.setattr(td, "run_one", lambda *a, **k: pytest.fail("run_one must not be reached without --suite"))
    monkeypatch.setattr(sys, "argv", ["tournament-dispatch.py", "--only", "qwen4-35b-a3b-ad4", "--tasks", "code-02,reason-03",
                                      "--rerun-max-tokens", "49152", "--rerun-timeout", "3600"])
    with pytest.raises(SystemExit, match="suite"):   # a targeted rerun without --suite silently runs no suite at all
        td.main()


def test_main_tasks_empty_string_exits_naming_it(monkeypatch, tmp_path):
    import sys
    monkeypatch.setitem(sys.modules, "server_holders", __import__("types").SimpleNamespace(add=lambda *a: "h", release=lambda *a: None))
    monkeypatch.setattr(td, "HOME", str(tmp_path)); monkeypatch.setattr(td, "free_ram_gb", lambda: 99.0)
    monkeypatch.setattr(td, "run_one", lambda *a, **k: pytest.fail("run_one must not be reached for an empty --tasks"))
    monkeypatch.setattr(sys, "argv", ["tournament-dispatch.py", "--only", "qwen4-35b-a3b-ad4", "--suite", "--tasks", "",
                                      "--rerun-max-tokens", "49152", "--rerun-timeout", "3600"])
    with pytest.raises(SystemExit, match="tasks"):   # --tasks "" is falsy: without this it runs the FULL suite at the default budget
        td.main()


def test_main_tasks_file_reaches_run_one_and_missing_file_aborts(monkeypatch, tmp_path):
    """Suite v2 runs from its own frozen file without replacing v1's tasks.json."""
    import sys, types
    seen = {}
    (tmp_path / "v2.json").write_text("[]")
    monkeypatch.setitem(sys.modules, "server_holders", types.SimpleNamespace(add=lambda *a: "h", release=lambda *a: None))
    monkeypatch.setattr(td, "HOME", str(tmp_path)); monkeypatch.setattr(td, "free_ram_gb", lambda: 99.0)
    def fake_run_one(m, op, sc, suite=False, perf_runs=3, rerun=None, tasks_path=None):
        seen["path"] = tasks_path
        return {"alias": m["alias"], "role": m["role"], "status": "tested"}
    monkeypatch.setattr(td, "run_one", fake_run_one)
    monkeypatch.setattr(sys, "argv", ["tournament-dispatch.py", "--only", "qwen4-35b-a3b-ad4", "--suite",
                                      "--tasks-file", str(tmp_path / "v2.json")])
    td.main()
    assert seen["path"] == str(tmp_path / "v2.json")
    monkeypatch.setattr(sys, "argv", ["tournament-dispatch.py", "--only", "x", "--suite",
                                      "--tasks-file", str(tmp_path / "absent.json")])
    with pytest.raises(SystemExit, match="absent.json"):   # a set-but-missing suite file must abort loudly
        td.main()


def test_run_one_default_tasks_path_is_the_frozen_suite():
    import inspect
    sig = inspect.signature(td.run_one)
    assert sig.parameters["tasks_path"].default == td.SUITE_TASKS


def test_results_dirname_is_unique_per_run():
    # the 0.99.0 pre-ship review finding: the outdir was date-only, so a second same-day run
    # overwrote the first run's results.json. The name carries the UTC time to the second.
    import re
    assert re.fullmatch(r"tournament-\d{8}-\d{6}", os.path.basename(td.results_dirname(False))), td.results_dirname(False)
    assert re.fullmatch(r"tournament-\d{8}-\d{6}-suite", os.path.basename(td.results_dirname(True))), td.results_dirname(True)


def test_every_field_dir_has_a_picker_note():
    """Task 10 (2026-12-20): the picker's local info box carries a verdict note for every
    tournament field model, keyed by the weights subdir (config/model-notes.json). A 14th
    field entry without a note fails here instead of shipping note-less."""
    import sys as _sys
    _sys.path.insert(0, os.path.join(HERE, "..", "bin"))
    from session_picker_model import local_model_note
    missing = sorted(d for d in QWEN_FIELD if not local_model_note(d))
    assert missing == [], f"field dirs without a picker note: {missing}"
