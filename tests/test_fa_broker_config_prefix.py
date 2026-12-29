"""Broker config.yaml must use the registry's litellm_prefix/key_env/base_url, not the provider id
(waypoint broker-start-logs-error: nvidia/… and extensa/… are not LiteLLM providers)."""
import sys
import tempfile
from pathlib import Path

import pytest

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


def test_registry_read_once_per_config(monkeypatch, tmp_path):
    # the registry is read ONCE per config, not once per route: a torn re-read
    # mid-config could mix naming styles across routes (GLM review F2)
    _write_registry(monkeypatch, tmp_path,
                    '{"providers": {"nvidia": {"litellm_prefix": "nvidia_nim", "key_env": "NVIDIA_API_KEY"}}}')
    calls = []
    real = fa_broker._registry_providers
    monkeypatch.setattr(fa_broker, "_registry_providers", lambda: (calls.append(1), real())[1])
    with tempfile.TemporaryDirectory() as d:
        routes = [Route(name=f"claude-free-{i}", label=str(i), kind="free",
                        upstream=f"nvidia/model-{i}", window=1000) for i in range(3)]
        fa_broker._write_config(Path(d), routes)
    assert len(calls) == 1, f"registry read {len(calls)}x for 3 routes"


def test_slashless_upstream_keeps_old_naming(monkeypatch, tmp_path):
    # an upstream without "/" cannot be split: the old code wrote it verbatim with
    # PID-based key naming - the registry branch must not emit "model: nvidia_nim/"
    # (GLM review F3)
    _write_registry(monkeypatch, tmp_path,
                    '{"providers": {"nvidia": {"litellm_prefix": "nvidia_nim", "key_env": "NVIDIA_API_KEY"}}}')
    cfg = _cfg("nvidia")
    assert "model: nvidia\n" in cfg
    assert "os.environ/NVIDIA_API_KEY" in cfg
    assert "model: nvidia_nim/" not in cfg
    assert "os.environ/_API_KEY" not in cfg


def test_openai_prefix_without_base_url_refuses(monkeypatch, tmp_path):
    # a non-pid prefix without an api_base silently routes to LiteLLM's default
    # endpoint with a foreign key (GLM review F1). It used to warn on stderr and write the config
    # anyway; since 2026-12-27 it refuses (a warning nobody reads still sent the key away)
    _write_registry(monkeypatch, tmp_path,
                    '{"providers": {"github": {"litellm_prefix": "openai", "key_env": "GITHUB_TOKEN",'
                    ' "api_base_mode": "static"}}}')
    with pytest.raises(fa_broker.ConfigError, match="without an api_base"):
        _cfg("github/test-model")


def test_free_deployments_carry_the_free_lane_timeouts(monkeypatch):
    # live 12-27: with no LiteLLM timeout, 63 abandoned NVIDIA calls stayed open for 8 h and saturated the
    # account; the broker now uses the same bounds as a free session (remote-session.sh)
    monkeypatch.delenv("LA_STREAM_TIMEOUT", raising=False)
    monkeypatch.delenv("LA_REMOTE_API_TIMEOUT_MS", raising=False)
    for up in ("nvidia/z-ai/glm-5.3-flash", "http://127.0.0.1:9/v1"):
        cfg = _cfg(up)
        assert "      stream_timeout: 1200" in cfg and "      timeout: 1800" in cfg, cfg


def test_free_lane_timeout_overrides_follow_the_session_variables(monkeypatch):
    monkeypatch.setenv("LA_STREAM_TIMEOUT", "0")  # 0 disables, as in remote-session.sh
    monkeypatch.setenv("LA_REMOTE_API_TIMEOUT_MS", "3600000")
    cfg = _cfg("groq/openai/gpt-oss-120b")
    assert "stream_timeout" not in cfg and "      timeout: 3600" in cfg, cfg


def test_an_invalid_free_lane_timeout_override_aborts(monkeypatch):
    import pytest

    for var, bad in (("LA_STREAM_TIMEOUT", "soon"), ("LA_REMOTE_API_TIMEOUT_MS", "-5")):
        monkeypatch.delenv("LA_STREAM_TIMEOUT", raising=False)
        monkeypatch.delenv("LA_REMOTE_API_TIMEOUT_MS", raising=False)
        monkeypatch.setenv(var, bad)
        with pytest.raises(fa_broker.ConfigError, match=var):
            _cfg("groq/openai/gpt-oss-120b")


def test_every_real_catalog_route_sends_the_providers_own_model_id(monkeypatch, tmp_path):
    # live 12-27: Nemotron's catalog model is "nvidia/nemotron-3.5-super-vl-120b-a12b" (NVIDIA's org is part of
    # the id), but the broker sent "nemotron-3.5-…" and NVIDIA answered 404. A dispatch sends the id verbatim.
    import json
    from fa_broker_routes import load_routes

    monkeypatch.setattr(fa_broker, "_registry_providers", lambda: {"nvidia": {"litellm_prefix": "nvidia_nim"}})
    root = Path(__file__).resolve().parent.parent
    catalog = json.loads((root / "config" / "dispatch-preferences.json").read_text())
    routes = [r for r in load_routes(catalog) if r.kind == "free"]
    cfg = fa_broker._write_config(tmp_path, routes).read_text()
    nvidia = [e for e in catalog["order"] if e.get("kind") == "remote" and e.get("provider") == "nvidia" and not e.get("paid")]
    assert any(str(e["model"]).startswith("nvidia/") for e in nvidia), "no org==provider row left to prove this"
    for e in nvidia:
        assert f"      model: nvidia_nim/{e['model']}\n" in cfg, (e["id"], e["model"])


def test_cloudflare_writes_per_account_api_base(monkeypatch):
    # cloudflare's endpoint embeds {CLOUDFLARE_ACCOUNT_ID}, filled from the env (real registry row)
    monkeypatch.setenv("CLOUDFLARE_ACCOUNT_ID", "cf-acct-123")
    cfg = _cfg("cloudflare/llama-3.1-8b")
    assert "api_base: https://api.cloudflare.com/client/v4/accounts/cf-acct-123/ai/v1" in cfg
    assert "model: openai/llama-3.1-8b" in cfg
    assert "os.environ/CLOUDFLARE_API_TOKEN" in cfg


def test_cloudflare_refuses_without_account_id(monkeypatch):
    # no CLOUDFLARE_ACCOUNT_ID -> abort loudly instead of sending the token to api.openai.com
    monkeypatch.delenv("CLOUDFLARE_ACCOUNT_ID", raising=False)
    with pytest.raises(fa_broker.ConfigError):
        _cfg("cloudflare/llama-3.1-8b")


def test_cloudflare_account_id_cannot_inject_yaml(monkeypatch):
    # review 2026-12-27 (nvidia-qwen4-35b): .strip() left an inner newline, so the id could add a
    # second api_base line (last key wins) and send the Cloudflare token to another host
    import yaml

    for bad in ("x\n      api_base: http://evil.example/v1 #", "   ", "acct/../x", "acct id"):
        monkeypatch.setenv("CLOUDFLARE_ACCOUNT_ID", bad)
        with pytest.raises(fa_broker.ConfigError, match="CLOUDFLARE_ACCOUNT_ID"):
            _cfg("cloudflare/llama-3.1-8b")
    monkeypatch.setenv("CLOUDFLARE_ACCOUNT_ID", "0123456789abcdef0123456789abcdef")
    dep = yaml.safe_load(_cfg("cloudflare/llama-3.1-8b"))["model_list"][0]["litellm_params"]
    assert dep["api_base"] == ("https://api.cloudflare.com/client/v4/accounts/"
                               "0123456789abcdef0123456789abcdef/ai/v1"), dep


def test_openai_prefix_without_api_base_aborts(monkeypatch, tmp_path):
    # a registry typo (unknown api_base_mode) on an openai-prefix row used to print a warning and
    # still write a config that sends the provider key to api.openai.com — now it refuses
    _write_registry(monkeypatch, tmp_path,
                    '{"providers": {"cloudflare": {"litellm_prefix": "openai", "key_env": "CLOUDFLARE_API_TOKEN",'
                    ' "api_base_mode": "cloudflared"}}}')
    with pytest.raises(fa_broker.ConfigError, match="api_base"):
        _cfg("cloudflare/llama-3.1-8b")


def test_nvidia_does_not_warn_about_registry_prefix(monkeypatch, capsys):
    # nvidia's nvidia_nim prefix is a real LiteLLM provider: no false warning on every route
    _cfg("nvidia/stepfun-ai/step-5-preview")
    err = capsys.readouterr().err
    assert "without an api_base" not in err
