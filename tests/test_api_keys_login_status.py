#!/usr/bin/env python3
"""Plan A Task 4: every Antigravity (Google sign-in) status label renders, from config/emoji.sh.

Each branch of APIKeysScreen._login_status is exercised with a stubbed agy_client (no live agy
call, Do-not D1). The labels are the spec's exact copy, except ⚠️ — a narrow base + VS16 that
draws two columns — which takes two spaces per the picker's spacing rule (test_narrow_vs16_*).
"""
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "bin"))
import agy_client  # noqa: E402
import session_picker_model as m  # noqa: E402


def _status(monkeypatch, *, installed=True, usage=None, raises=False):
    monkeypatch.setattr(agy_client, "agy_bin", lambda env: "/stub/agy" if installed else None)

    def fake_usage(env, *a, **k):
        if raises:
            raise RuntimeError("usage blew up")
        return usage
    monkeypatch.setattr(agy_client, "usage_cached", fake_usage)
    return m.APIKeysScreen(m.Settings(), owner=m.HOME_OWNED)._login_status()


@pytest.mark.parametrize("kwargs, want", [
    ({"usage": SimpleNamespace(state="ready", remaining_pct=97)},
     "✅ Ready (97% of the weekly quota left)"),
    ({"usage": SimpleNamespace(state="not_signed_in", remaining_pct=None)}, "🔑 Not signed in"),
    ({"usage": SimpleNamespace(state="not_eligible", remaining_pct=None)},
     "⚠️  Not eligible: verify your Google account in the browser"),
    ({"usage": SimpleNamespace(state="not_installed", remaining_pct=None)}, "📦 Not installed"),
    ({"installed": False}, "📦 Not installed"),
    ({"raises": True}, "❔ Could not check"),
    ({"usage": SimpleNamespace(state="unreachable", remaining_pct=None)}, "❔ Could not check"),
])
def test_every_login_status_label_renders(monkeypatch, kwargs, want):
    assert _status(monkeypatch, **kwargs) == want


def test_agy_provider_has_its_own_emoji():
    assert m.ec.provider_emoji("agy") == "🛸"
