"""Broker config.yaml must use the registry's litellm_prefix/key_env/base_url, not the provider id
(waypoint broker-start-logs-error: nvidia/… and extensa/… are not LiteLLM providers)."""
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "bin"))
import fa_broker  # noqa: E402
from fa_broker_routes import Route  # noqa: E402


def _cfg(upstream):
    with tempfile.TemporaryDirectory() as d:
        r = Route(name="claude-free-x", label="x", kind="free", upstream=upstream, window=1000)
        return fa_broker._write_config(Path(d), [r]).read_text()


def test_nvidia_uses_nvidia_nim_prefix():
    assert "model: nvidia_nim/stepfun-ai/step-5-preview" in _cfg("nvidia/stepfun-ai/step-5-preview")


def test_extensa_is_openai_with_static_api_base():
    cfg = _cfg("extensa/extensa-qwen4")
    assert "model: openai/extensa-qwen4" in cfg
    assert "api_base: http://127.0.0.1:8087/v1" in cfg
    assert "os.environ/EXTENSA_API_KEY" in cfg


def test_plain_provider_unchanged():
    cfg = _cfg("groq/openai/gpt-oss-120b")
    assert "model: groq/openai/gpt-oss-120b" in cfg and "api_base" not in cfg


def test_registry_key_env_wins_over_pid_fallback(monkeypatch, tmp_path):
    # a provider whose key_env differs from the PID_API_KEY fallback must use the registry's value
    # (a github-like row: GITHUB_TOKEN, not GITHUB_API_KEY) - pinned against a tmp registry, not
    # the real one, so a registry edit cannot flip this test (adversarial review finding 4)
    _write_registry(monkeypatch, tmp_path,
                    '{"providers": {"github": {"litellm_prefix": "openai", "key_env": "GITHUB_TOKEN",'
                    ' "api_base_mode": "static", "base_url": "http://127.0.0.1:9999/v1"}}}')
    cfg = _cfg("github/test-model")
    assert "os.environ/GITHUB_TOKEN" in cfg
    assert "model: openai/test-model" in cfg


def test_non_dict_registry_falls_back(monkeypatch, tmp_path, capsys):
    # a valid-JSON but non-object registry must fall back to provider-id naming,
    # not crash with AttributeError (adversarial review finding 2) - and the fallback
    # must be VISIBLE on stderr (a silent revert to the original bug hides it)
    # BIN mirrors the real layout: BIN.parent/config/remote-registry.json
    (tmp_path / "bin").mkdir()
    (tmp_path / "config").mkdir()
    (tmp_path / "config" / "remote-registry.json").write_text("[]")
    monkeypatch.setattr(fa_broker, "BIN", tmp_path / "bin")
    cfg = _cfg("nvidia/stepfun-ai/step-5-preview")
    assert "model: nvidia/stepfun-ai/step-5-preview" in cfg
    assert "os.environ/NVIDIA_API_KEY" in cfg
    assert "falling back to provider-id naming" in capsys.readouterr().err


def _write_registry(monkeypatch, tmp_path, text):
    (tmp_path / "bin").mkdir()
    (tmp_path / "config").mkdir()
    (tmp_path / "config" / "remote-registry.json").write_text(text)
    monkeypatch.setattr(fa_broker, "BIN", tmp_path / "bin")


def test_non_object_providers_value_falls_back(monkeypatch, tmp_path):
    # the guard must cover the providers VALUE too, not only the top level:
    # {"providers": []} crashed at the call site's .get(pid) (pre-release review I-F1)
    _write_registry(monkeypatch, tmp_path, '{"providers": []}')
    cfg = _cfg("nvidia/stepfun-ai/step-5-preview")
    assert "model: nvidia/stepfun-ai/step-5-preview" in cfg
    assert "os.environ/NVIDIA_API_KEY" in cfg


def test_non_dict_provider_entry_falls_back(monkeypatch, tmp_path):
    # a provider whose value is a string must fall back per-provider, not crash:
    # {"providers": {"nvidia": "nvidia_nim"}} (pre-release review I-F1)
    _write_registry(monkeypatch, tmp_path, '{"providers": {"nvidia": "nvidia_nim"}}')
    cfg = _cfg("nvidia/stepfun-ai/step-5-preview")
    assert "model: nvidia/stepfun-ai/step-5-preview" in cfg
    assert "os.environ/NVIDIA_API_KEY" in cfg
