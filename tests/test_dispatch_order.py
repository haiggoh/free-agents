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
    monkeypatch.setattr(rate_limiter, "load_detected", lambda p, env=None: False)
    monkeypatch.setattr(provider_limits, "load", lambda: mock.Mock(model=lambda *a: None))
    monkeypatch.setenv("FREE_AGENTS_CONFIG_DIR", str(tmp_path))   # toggles OFF
    return mod


def _ids(fat, seed, prefs=PREFS):
    _ = seed
    return [e["id"] for e in fat.candidates(prefs, {"ANTHROPIC_BASE_URL": "https://x.invalid"},
                                            local_fallback=True)]


def test_locals_never_precede_curated_order(fat):
    for seed in range(200):
        ids = _ids(fat, seed)
        assert set(ids[:3]) == {"r0", "r1", "r2"}, (seed, ids[:6])
        assert ids[3:5] == ["cl0", "cl1"], (seed, ids[:6])
        assert ids[5:] == [e["id"] for e in FALLBACKS], seed


def test_obs0162_role_filters_unpinned_default_lanes(fat):
    prefs = {"order": [dict(r) for r in REMOTES]
             + [{"id": "only-reasoner", "kind": "remote", "provider": "p9", "model": "m",
                 "display": "only-reasoner", "roles": ["reasoner"]}]}
    env = {"ANTHROPIC_BASE_URL": "https://x.invalid"}
    ids = [e["id"] for e in fat.candidates(prefs, env, role="validator")]
    assert "only-reasoner" not in ids and ids == ["r0", "r1", "r2"], ids
    # an explicit --lanes pin still works and is NOT role-filtered
    pinned = [e["id"] for e in fat.candidates(prefs, env, role="validator", lanes=["only-reasoner"])]
    assert pinned == ["only-reasoner"], pinned
    # a role NO entry lists (all entries tagged, none matching) falls back to the
    # unfiltered order — the role_matched warning path, never an empty dispatch
    all_tagged = {"order": [dict(r, roles=["operator"]) for r in REMOTES]
                  + [{"id": "only-reasoner", "kind": "remote", "provider": "p9", "model": "m",
                      "display": "only-reasoner", "roles": ["reasoner"]}]}
    unmatched = [e["id"] for e in fat.candidates(all_tagged, env, role="nosuchrole")]
    assert "only-reasoner" in unmatched and len(unmatched) == 4, unmatched


def test_obs0162_resolved_order_is_announced(fat, capsys):
    fat.announce_order([{"id": "a"}, {"id": "b"}], role="validator")
    err = capsys.readouterr().err
    assert "dispatch order" in err and "role=validator" in err and "a > b" in err, err


def test_no_random_spread_without_throttle(fat):
    # R1 (a): differing headrooms alone never reorder — 40 calls give the curated order always
    curated = tuple([e["id"] for e in REMOTES + CURATED_LOCALS + FALLBACKS])
    assert {tuple(_ids(fat, s)) for s in range(40)} == {curated}


def test_throttled_provider_demoted_behind_unthrottled(fat, monkeypatch):
    # R1 (b): only an actually-throttled provider (headroom <= 0.05 / active cooldown) moves —
    # behind every unthrottled CURATED entry (curated locals included), before the unvetted pool
    import rate_limiter
    monkeypatch.setattr(rate_limiter, "provider_headroom", lambda p: 0.0 if p == "p0" else 1.0)
    prefs = {"order": REMOTES + CURATED_LOCALS}
    ids = [e["id"] for e in fat.candidates(prefs, {"ANTHROPIC_BASE_URL": "https://x.invalid"})]
    assert ids == ["r1", "r2", "cl0", "cl1", "r0"], ids


def test_demotion_is_transient_per_dispatch(fat, monkeypatch):
    # R1 (c): throttle state is read live on every call; once it clears the provider is back
    import rate_limiter
    state = {"throttled": True}
    monkeypatch.setattr(rate_limiter, "load_detected",
                        lambda p, env=None: state["throttled"] and p == "p0")
    monkeypatch.setattr(rate_limiter, "provider_headroom", lambda p: 1.0)
    prefs, env = {"order": REMOTES}, {"ANTHROPIC_BASE_URL": "https://x.invalid"}
    assert [e["id"] for e in fat.candidates(prefs, env)] == ["r1", "r2", "r0"]
    state["throttled"] = False
    assert [e["id"] for e in fat.candidates(prefs, env)] == ["r0", "r1", "r2"]


def test_demoted_remote_sits_at_the_pool_boundary(fat, monkeypatch):
    # R1b (e, corrected by user 2026-12-09T02:13Z): demoted throttled entries go AFTER every
    # unthrottled CURATED entry (remote or local) and BEFORE the first UNVETTED entry
    import rate_limiter
    monkeypatch.setattr(rate_limiter, "load_detected", lambda p, env=None: p == "p0")
    monkeypatch.setattr(rate_limiter, "provider_headroom", lambda p: 1.0)
    ids = _ids(fat, 0)
    assert ids[:5] == ["r1", "r2", "cl0", "cl1", "r0"], ids
    first_unvetted = next(i for i, e in enumerate(ids) if e.startswith("local-f"))
    assert ids.index("r0") < first_unvetted, ids


def test_task_exception_applies_on_top_of_demotion(fat, monkeypatch):
    # R1 (d): the curated task exception refills in place on top of the demotion pass
    import rate_limiter
    monkeypatch.setattr(rate_limiter, "load_detected", lambda p, env=None: p == "p1")
    monkeypatch.setattr(rate_limiter, "provider_headroom", lambda p: 1.0)
    prefs = {"order": REMOTES,
             "task_exceptions": {"validator": {"order": ["r2", "r0"], "evidence": "fixture"}}}
    env = {"ANTHROPIC_BASE_URL": "https://x.invalid"}
    ids = [e["id"] for e in fat.candidates(prefs, env, role="validator")]
    assert ids == ["r2", "r0", "r1"], ids


def test_list_matches_run(fat):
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
