"""agent-fallback.py's default mode follows the csl local-only toggles (user, 2026-12-06).

No --mode: `remote-first-free` (free remote providers first, the local lane only after every remote
one failed cleanly), or `local-only` when the applicable toggle is ON. Also pins the in-passing fix
that a local success ends the run instead of falling through to remote lanes.
"""
import importlib.util
import json
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "bin"))
_SPEC = importlib.util.spec_from_file_location("agent_fallback_default", ROOT / "bin" / "agent-fallback.py")
assert _SPEC is not None and _SPEC.loader is not None

CLOUD_ENV = {"ANTHROPIC_BASE_URL": "https://gateway.example.invalid"}


@pytest.fixture
def fb(monkeypatch, tmp_path):
    mod = importlib.util.module_from_spec(_SPEC)
    _SPEC.loader.exec_module(mod)
    monkeypatch.setattr(mod, "_remote_providers_for_mode",
                        lambda mode, **k: [] if mode == "local-only" else [("A", "renewing_free")])
    monkeypatch.setenv("FREE_AGENTS_CONFIG_DIR", str(tmp_path / "cfg"))
    (tmp_path / "cfg").mkdir()
    for k, v in CLOUD_ENV.items():
        monkeypatch.setenv(k, v)
    return mod


def _stub(fb, monkeypatch, local=(False, "", False), remote=((False, "", True, "quota"),)):
    order = []

    def fake_local(*a, **k):
        order.append("local")
        return local

    script = list(remote)

    def fake_remote(pid, *a, **k):
        order.append("remote:" + pid)
        r = script.pop(0) if script else (False, "", True, "quota")
        return r + (r[3],)
    monkeypatch.setattr(fb, "_run_local", fake_local)
    monkeypatch.setattr(fb, "_run_remote", fake_remote)
    return order


def _run(fb, tmp_path, *extra):
    out = tmp_path / "route.json"
    code = fb.main(["--prompt", "x", "--skip-doctor", "--outdir", str(tmp_path),
                    "--max-attempts", "1", "--json-out", str(out), *extra])
    return code, json.loads(out.read_text())


def test_default_mode_remote_first_when_toggles_off(fb, monkeypatch, tmp_path):
    order = _stub(fb, monkeypatch, remote=((True, "remote answer", False, ""),))
    code, rec = _run(fb, tmp_path)
    assert (code, rec["mode"], order) == (0, "remote-first-free", ["remote:A"])


def test_remote_first_falls_back_to_local(fb, monkeypatch, tmp_path):
    order = _stub(fb, monkeypatch, local=(True, "local answer", False))
    code, rec = _run(fb, tmp_path)
    assert (code, order, rec["succeeded_on"]) == (0, ["remote:A", "local"], "local")


def test_remote_first_hard_failure_still_stops(fb, monkeypatch, tmp_path):
    order = _stub(fb, monkeypatch, local=(True, "never", False), remote=((False, "", False, "auth"),))
    code, _ = _run(fb, tmp_path)
    assert (code, order) == (2, ["remote:A"])


def test_default_mode_local_only_when_toggle_on(fb, monkeypatch, tmp_path):
    import session_menu_state as sms
    sms.save_local_registry(tmp_path / "cfg", {"cloud_dispatch_local_only": True})
    order = _stub(fb, monkeypatch, local=(True, "local answer", False))
    code, rec = _run(fb, tmp_path)
    assert (code, rec["mode"], order) == (0, "local-only", ["local"])


def test_explicit_mode_wins(fb, monkeypatch, tmp_path):
    order = _stub(fb, monkeypatch, local=(True, "local answer", False))
    code, rec = _run(fb, tmp_path, "--mode", "local-first-free")
    assert (code, rec["mode"], order) == (0, "local-first-free", ["local"])


def test_local_success_ends_the_run(fb, monkeypatch, tmp_path):
    """In-passing fix: a local success used to fall through and dispatch remote lanes too."""
    order = _stub(fb, monkeypatch, local=(True, "local answer", False),
                  remote=((False, "", False, "auth"),))
    code, rec = _run(fb, tmp_path, "--mode", "local-first-free")
    assert (code, order, rec["succeeded_on"]) == (0, ["local"], "local")


def test_dry_run_reports_lane_order(fb, monkeypatch, tmp_path):
    _stub(fb, monkeypatch)
    _, plan = _run(fb, tmp_path, "--dry-run")
    assert plan["lane_order"] == ["remote", "local"]
    _, plan = _run(fb, tmp_path, "--dry-run", "--mode", "local-first-free")
    assert plan["lane_order"] == ["local", "remote"]
