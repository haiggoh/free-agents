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
