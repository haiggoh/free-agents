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
