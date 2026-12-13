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


@pytest.mark.parametrize("thinking,max_tokens", [("false", 4096), ("true", 16384)])
def test_run_one_with_suite_runs_suite_and_perf_then_kills(monkeypatch, tmp_path, thinking, max_tokens):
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
    def fake_suite(port, model_id, tasks_path, max_tokens):
        calls["suite"] = (port, model_id, os.path.basename(tasks_path), max_tokens)
        assert not killed[1:], "suite must run while the server is still up"
        return {"suite_sha": "s", "tasks": [], "by_category": {"code": 1.0}}
    monkeypatch.setattr(td.tournament_suite, "run_suite", fake_suite)
    monkeypatch.setattr(td.tournament_suite, "perf_probe", lambda port, mid, pid: calls.setdefault("perf", (port, mid, pid)) and [])
    m = dict(alias="al", dir="m", serve="rapid", tool_parser=None, role="r", thinking=thinking)
    res = td.run_one(m, 8000, 8021, suite=True)
    assert calls["suite"] == (8021, "al", "tasks.json", max_tokens)
    assert calls["perf"] == (8021, "al", 4242)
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
