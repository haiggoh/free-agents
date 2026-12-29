#!/usr/bin/env python3
"""Broker child env carries every free route's provider credentials (via remote-keys.sh, like sessions do), and a
route whose config cannot be written safely is dropped — never the whole broker (live 2026-12-27: 0.105.28 looped
under launchd because the Cloudflare route had no account id)."""

from __future__ import annotations

import importlib.util
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO / "bin"))
_spec = importlib.util.spec_from_file_location("fa_broker_keys_t", REPO / "bin" / "fa_broker.py")
assert _spec and _spec.loader
fb = importlib.util.module_from_spec(_spec)
sys.modules[_spec.name] = fb
_spec.loader.exec_module(fb)
from fa_broker_routes import Route  # noqa: E402

SECRET = "tok-" + "s" * 24


def _keys(tmp: Path) -> Path:
    d = tmp / "keys"
    d.mkdir()
    (d / "zai").write_text(SECRET + "\n")
    (d / "cloudflare").write_text(SECRET + "\n")
    (d / "cloudflare-account-id").write_text("0123456789abcdef0123456789abcdef\n")
    for f in d.iterdir():
        f.chmod(0o600)
    return d


def test_child_env_loads_every_route_providers_credentials(tmp_path, monkeypatch):
    monkeypatch.setenv("LA_API_KEYS_DIR", str(_keys(tmp_path)))
    for name in ("ZAI_API_KEY", "CLOUDFLARE_API_TOKEN", "CLOUDFLARE_ACCOUNT_ID"):
        monkeypatch.delenv(name, raising=False)
    env = fb._provider_env(["zai", "cloudflare"])
    assert env["ZAI_API_KEY"] == SECRET
    assert env["CLOUDFLARE_API_TOKEN"] == SECRET
    assert env["CLOUDFLARE_ACCOUNT_ID"] == "0123456789abcdef0123456789abcdef"


def test_a_provider_without_credentials_is_simply_absent(tmp_path, monkeypatch):
    monkeypatch.setenv("LA_API_KEYS_DIR", str(_keys(tmp_path)))
    monkeypatch.delenv("OPENROUTER_API_KEY", raising=False)
    env = fb._provider_env(["openrouter"])
    assert "OPENROUTER_API_KEY" not in env


def test_a_route_without_its_cloudflare_account_is_dropped_not_fatal(tmp_path):
    routes = [Route("claude-free-00000001", "CF", "free", "cloudflare/@cf/qwen/qwen3.8-27b", 1000),
              Route("claude-free-00000002", "Q", "free", "nvidia/qwen/qwen4-35b-a3b", 490000),
              Route("claude-sonnet", "claude-sonnet", "paid", "claude-sonnet", None)]
    kept, dropped = fb._safe_routes(routes, env={})
    assert [r.name for r in kept] == ["claude-free-00000002", "claude-sonnet"]
    assert [name for name, _ in dropped] == ["claude-free-00000001"]
    assert "CLOUDFLARE_ACCOUNT_ID" in dropped[0][1]
    text = fb._write_config(tmp_path, kept, env={}).read_text()
    assert "claude-free-00000002" in text and "claude-free-00000001" not in text
    # coordinator 12-27: the 0.105.23 guarantee holds — a dropped Cloudflare route never puts its token anywhere
    assert "CLOUDFLARE_API_TOKEN" not in text and "cloudflare" not in text.lower()


def test_the_cloudflare_account_comes_from_the_child_env(tmp_path):
    routes = [Route("claude-free-00000001", "CF", "free", "cloudflare/@cf/qwen/qwen3.8-27b", 1000)]
    env = {"CLOUDFLARE_ACCOUNT_ID": "0123456789abcdef0123456789abcdef"}
    kept, dropped = fb._safe_routes(routes, env=env)
    assert dropped == [] and kept == routes
    assert "accounts/0123456789abcdef0123456789abcdef/ai/v1" in fb._write_config(tmp_path, routes, env=env).read_text()


def test_secrets_never_appear_in_the_config(tmp_path, monkeypatch):
    monkeypatch.setenv("LA_API_KEYS_DIR", str(_keys(tmp_path)))
    env = fb._provider_env(["zai"])
    cfg = fb._write_config(tmp_path, [Route("claude-free-00000003", "Z", "free", "zai/glm-4.7-flash", 200000)], env=env)
    assert SECRET not in cfg.read_text()  # keys are referenced as os.environ/NAME, never inlined
