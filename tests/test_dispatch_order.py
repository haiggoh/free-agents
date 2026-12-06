"""Dispatch run order = preference order; `--list` shows what run() will do (2026-12-06).

Measured: candidates(local_fallback=True) appended ~25 csl-registered locals, then the 0.62.0 C7
capacity spread ran a weighted draw over the WHOLE list whenever remote headrooms differed — so
locals (headroom 1.0 each, and many of them) opened most runs, starting local servers nobody asked
for. The spread may now only permute remote entries among the slots remote entries already hold.
"""
import contextlib
import importlib.util
import io
import os
import random
import sys
from pathlib import Path
from unittest import mock

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "bin"))
_SPEC = importlib.util.spec_from_file_location("fat_order", ROOT / "bin" / "free-agent-tool.py")
assert _SPEC is not None and _SPEC.loader is not None

REMOTES = [{"id": f"r{i}", "kind": "remote", "provider": f"p{i}", "model": "m", "display": f"r{i}"}
           for i in range(3)]
CURATED_LOCALS = [{"id": f"cl{i}", "kind": "local", "alias": f"cl{i}", "display": f"cl{i}"} for i in range(2)]
PREFS = {"order": REMOTES + CURATED_LOCALS}
FALLBACKS = [{"id": f"local-f{i}", "kind": "local", "alias": f"f{i}", "display": f"local-f{i}",
              "family": "local", "roles": []} for i in range(25)]
HEADROOM = {"p0": 0.2, "p1": 1.0, "p2": 0.6}          # DIFFERENT → the spread is active


@pytest.fixture
def fat(monkeypatch, tmp_path):
    mod = importlib.util.module_from_spec(_SPEC)
    _SPEC.loader.exec_module(mod)
    import rate_limiter
    import provider_limits
    monkeypatch.setattr(mod, "availability", lambda *a, **k: "")
    monkeypatch.setattr(mod, "local_fallback_entries", lambda env, role=None: list(FALLBACKS))
    monkeypatch.setattr(rate_limiter, "provider_headroom", lambda p: HEADROOM.get(p, 1.0))
    monkeypatch.setattr(provider_limits, "load", lambda: mock.Mock(model=lambda *a: None))
    monkeypatch.setenv("FREE_AGENTS_CONFIG_DIR", str(tmp_path))   # toggles OFF
    return mod


def _ids(fat, seed, prefs=PREFS):
    with mock.patch.object(fat, "_spread_rng", lambda: random.Random(seed)):
        return [e["id"] for e in fat.candidates(prefs, {"ANTHROPIC_BASE_URL": "https://x.invalid"},
                                                local_fallback=True)]


def test_locals_never_precede_curated_order(fat):
    for seed in range(200):
        ids = _ids(fat, seed)
        assert set(ids[:3]) == {"r0", "r1", "r2"}, (seed, ids[:6])
        assert ids[3:5] == ["cl0", "cl1"], (seed, ids[:6])
        assert ids[5:] == [e["id"] for e in FALLBACKS], seed


def test_spread_only_permutes_remote_slots(fat):
    seen = {tuple(_ids(fat, s)[:3]) for s in range(200)}
    assert len(seen) > 1, "the spread no longer spreads remote entries at all"


def test_no_spread_when_headrooms_equal(fat, monkeypatch):
    import rate_limiter
    monkeypatch.setattr(rate_limiter, "provider_headroom", lambda p: 1.0)
    assert {tuple(_ids(fat, s)[:3]) for s in range(50)} == {("r0", "r1", "r2")}


def test_list_matches_run(fat):
    with mock.patch.object(fat, "_spread_rng", lambda: random.Random(11)):
        out = io.StringIO()
        with contextlib.redirect_stdout(out), mock.patch.object(fat, "load_preferences", lambda env: PREFS):
            want = [e["id"] for e in fat.candidates(PREFS, dict(os.environ), local_fallback=True)]
            with mock.patch.object(sys, "argv", ["free-agent-tool.py", "--list"]):
                fat.main()
    listed = [ln.split(".", 1)[1].split()[0] for ln in out.getvalue().splitlines()
              if ln.strip()[:1].isdigit()]
    assert listed == want[:len(listed)] and len(listed) >= 5, out.getvalue()
    assert "+25 csl-registered local fallbacks" in out.getvalue()


def test_set_but_missing_prefs_override_fails_loudly(fat, monkeypatch, tmp_path):
    monkeypatch.setenv("FA_DISPATCH_PREFS", str(tmp_path / "nope.json"))
    with pytest.raises(SystemExit) as exc:
        fat.load_preferences(os.environ)
    assert "FA_DISPATCH_PREFS" in str(exc.value)


def test_set_but_unreadable_prefs_override_fails_loudly(fat, monkeypatch, tmp_path):
    bad = tmp_path / "bad.json"
    bad.write_text("{not json", encoding="utf-8")
    monkeypatch.setenv("FA_DISPATCH_PREFS", str(bad))
    with pytest.raises(SystemExit) as exc:
        fat.load_preferences(os.environ)
    assert "FA_DISPATCH_PREFS" in str(exc.value)


def test_unreadable_local_overlay_fails_loudly(fat, monkeypatch, tmp_path):
    bad = tmp_path / "dispatch-preferences.local.json"
    bad.write_text("[broken", encoding="utf-8")
    monkeypatch.delenv("FA_DISPATCH_PREFS", raising=False)
    monkeypatch.setattr(fat, "PREFS_LOCAL", bad)
    with pytest.raises(SystemExit) as exc:
        fat.load_preferences(os.environ)
    assert "local overlay" in str(exc.value)
