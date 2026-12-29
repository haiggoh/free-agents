#!/usr/bin/env python3
"""Task 1.2 tests: the Increment 2 broker configLibrary entry renderer (bin/fa_broker_entry.py)."""

from __future__ import annotations

import importlib.util
import json
import subprocess
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent


def _load(name: str, rel: str):
    spec = importlib.util.spec_from_file_location(name, REPO / rel)
    assert spec and spec.loader
    mod = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = mod
    spec.loader.exec_module(mod)
    return mod


fa_broker_entry = _load("fa_broker_entry", "bin/fa_broker_entry.py")
fa_broker_routes = _load("fa_broker_routes", "bin/fa_broker_routes.py")

DEFAULT_ENTRY = json.loads((REPO / "tests" / "fixtures" / "default_entry.sample.json").read_text())
CATALOG = {
    "order": [
        {
            "id": "GLM 5.3 Flash",
            "kind": "remote",
            "provider": "nvidia",
            "model": "nvidia/glm-5.3-flash",
            "display": "GLM 5.3 Flash",
            "context_window": 131072,
        }
    ]
}
ROUTES = fa_broker_routes.load_routes(CATALOG)
FREE_ROUTE = next(r for r in ROUTES if r.kind == "free")


def render():
    return fa_broker_entry.render_entry(
        DEFAULT_ENTRY, ROUTES, "http://127.0.0.1:4170", "BROKER-KEY-XYZ", "static", with_model_list=True
    )


def test_default_claude_models_verbatim():
    models = render()["inferenceModels"]
    paid = [m for m in models if m["name"].startswith("claude-") and not m["name"].startswith("claude-free-")]
    assert paid == [m for m in DEFAULT_ENTRY["inferenceModels"] if m["name"] in fa_broker_routes.DEFAULT_PAID_NAMES]


def test_free_route_has_label_and_no_behavesAs():
    model = next(m for m in render()["inferenceModels"] if m["name"] == FREE_ROUTE.name)
    assert model["labelOverride"] == FREE_ROUTE.label
    assert "behavesAs" not in model


def test_no_helper_fields_no_joyia_host():
    blob = json.dumps(render())
    assert "inferenceCredentialHelper" not in blob
    assert "llmgw.joyia" not in blob


def test_base_url_loopback_only():
    rendered = render()
    assert rendered["inferenceGatewayBaseUrl"] == "http://127.0.0.1:4170"
    assert rendered["inferenceCredentialKind"] == "static"
    assert rendered["inferenceGatewayApiKey"] == "BROKER-KEY-XYZ"
    for bad in ("https://127.0.0.1:4170", "http://localhost:4170", "http://0.0.0.0:4170", "https://example.invalid"):
        try:
            fa_broker_entry.render_entry(DEFAULT_ENTRY, ROUTES, bad, "k", "static")
        except ValueError:
            continue
        raise AssertionError(f"{bad!r} must be refused")


def test_writes_nothing_live(tmp_path):
    # The renderer is pure...
    before = json.dumps(DEFAULT_ENTRY, sort_keys=True)
    render()
    assert json.dumps(DEFAULT_ENTRY, sort_keys=True) == before
    # ...and the CLI refuses an --out path inside Desktop's configLibrary.
    catalog = tmp_path / "catalog.json"
    catalog.write_text(json.dumps(CATALOG))
    keyfile = tmp_path / "key"
    keyfile.write_text("BROKER-KEY-XYZ\n")
    keyfile.chmod(0o600)
    live = tmp_path / "Claude-3p" / "configLibrary" / "entry.json"
    live.parent.mkdir(parents=True)
    proc = subprocess.run(
        [
            sys.executable,
            str(REPO / "bin" / "fa_broker_entry.py"),
            "--catalog",
            str(catalog),
            "--default",
            str(REPO / "tests" / "fixtures" / "default_entry.sample.json"),
            "--base-url",
            "http://127.0.0.1:4170",
            "--key-file",
            str(keyfile),
            "--cred-kind",
            "static",
            "--out",
            str(live),
        ],
        capture_output=True,
        text=True,
        timeout=60,
    )
    assert proc.returncode != 0
    assert "configLibrary" in proc.stderr
    assert not live.exists()


def test_cli_refuses_case_variant_configlibrary_path(tmp_path):
    # M-A finding 7: APFS is case-insensitive — the guard must be too
    catalog = tmp_path / "catalog.json"
    catalog.write_text(json.dumps(CATALOG))
    keyfile = tmp_path / "key"
    keyfile.write_text("BROKER-KEY-XYZ\n")
    keyfile.chmod(0o600)
    live = tmp_path / "Claude-3p" / "configlibrary" / "entry.json"
    proc = subprocess.run(
        [
            sys.executable,
            str(REPO / "bin" / "fa_broker_entry.py"),
            "--catalog", str(catalog),
            "--default", str(REPO / "tests" / "fixtures" / "default_entry.sample.json"),
            "--base-url", "http://127.0.0.1:4170",
            "--key-file", str(keyfile),
            "--cred-kind", "static",
            "--out", str(live),
        ],
        capture_output=True,
        text=True,
        timeout=60,
    )
    assert proc.returncode != 0
    assert not live.exists()


def test_cli_output_file_is_mode_600(tmp_path):
    # M-A finding 2: the rendered entry embeds the broker key — never world-readable
    catalog = tmp_path / "catalog.json"
    catalog.write_text(json.dumps(CATALOG))
    keyfile = tmp_path / "key"
    keyfile.write_text("BROKER-KEY-XYZ\n")
    keyfile.chmod(0o600)
    out = tmp_path / "entry.json"
    proc = subprocess.run(
        [
            sys.executable,
            str(REPO / "bin" / "fa_broker_entry.py"),
            "--catalog", str(catalog),
            "--default", str(REPO / "tests" / "fixtures" / "default_entry.sample.json"),
            "--base-url", "http://127.0.0.1:4170",
            "--key-file", str(keyfile),
            "--cred-kind", "static",
            "--out", str(out),
        ],
        capture_output=True,
        text=True,
        timeout=60,
    )
    assert proc.returncode == 0, proc.stderr
    assert out.exists()
    assert out.stat().st_mode & 0o777 == 0o600

def test_a_free_route_with_no_known_window_is_not_offered():
    # it would refuse every request (admission fails closed), so a picker entry for it is a trap
    routes = [
        fa_broker_routes.Route(name="claude-free-aaaaaaaa", label="Known", kind="free", upstream="x/y", window=4096),
        fa_broker_routes.Route(name="claude-free-bbbbbbbb", label="Unknown", kind="free", upstream="x/z", window=None),
    ]
    entry = fa_broker_entry.render_entry({"inferenceModels": []}, routes, "http://127.0.0.1:4135", "k", "static", with_model_list=True)
    names = [m["name"] for m in entry["inferenceModels"]]
    assert "claude-free-aaaaaaaa" in names and "claude-free-bbbbbbbb" not in names


def test_render_entry_cli_reads_provider_limits_so_real_routes_are_offered(tmp_path):
    import json, os

    key = tmp_path / "k"; key.write_text("x"); os.chmod(key, 0o600)
    default = tmp_path / "d.json"; default.write_text(json.dumps({"inferenceModels": []}))
    out = tmp_path / "e.json"
    root = Path(__file__).resolve().parent.parent
    rc = fa_broker_entry.main(["--catalog", str(root / "config" / "dispatch-preferences.json"), "--default", str(default),
                               "--base-url", "http://127.0.0.1:4135", "--key-file", str(key), "--cred-kind", "static", "--out", str(out), "--with-model-list"])
    assert rc == 0
    free = [m for m in json.loads(out.read_text())["inferenceModels"] if m["name"].startswith("claude-free-")]
    assert len(free) >= 3, free
