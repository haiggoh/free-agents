"""CSL owns ordering and preferences, including after a broker refresh."""
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "bin"))
import fa_session_projection as sp
import session_menu_state as sms
import session_picker_model as picker
from fa_broker_routes import Route, route_name


def row(alias, model, provider="nvidia", **kw):
    return dict(dict(alias=alias, provider=provider, display=alias, tier="renewing_free",
                     model_id=model, local_capable="0", has_key="1", broken="0"), **kw)


def served(rows, window=900000):
    return [Route(route_name(r["alias"]), r["display"], "free",
                  r["provider"] + "/" + r["model_id"], window) for r in rows]


def resolve(rows, routes, state, **kw):
    facts = {r["provider"] + ":" + r["model_id"]: {"context": 400000} for r in rows}
    return sp.resolve_sessions(state, rows, routes, kw.pop("facts", facts),
                               policy=kw.pop("policy", {}), marks=kw.pop("marks", {}), **kw)


def test_projection_matches_picker_and_runtime(tmp_path):
    rows = [row("b-thinking", "b"), row("a", "a"), row("b", "b"),
            row("c", "c", "other"), row("d", "d", "other"), row("e", "e", "other")]
    routes = served(rows) + [Route("paid", "Paid", "paid", "paid", None)]
    facts = {r["provider"] + ":" + r["model_id"]: {"context": 400000} for r in rows}
    facts["other:c"]["context"] = picker.LARGE_CONTEXT_THRESHOLD
    facts["other:d"]["context"] = picker.LARGE_CONTEXT_THRESHOLD + 1
    facts["other:e"]["context"] = None
    def aliases():
        choices = resolve(rows, routes, sms.load(tmp_path), facts=facts)
        return [c.agent.alias for c in choices]
    assert aliases() == ["b", "a", "d"]
    sms.save_remote_filters(tmp_path, "large_context_only", False)
    assert aliases() == ["b", "a", "c", "d"]
    sms.save_hidden_providers(tmp_path, ["nvidia"])
    assert aliases() == ["c", "d"]
    sms.save_hidden_providers(tmp_path, [])
    assert aliases() == ["b", "a", "c", "d"]


def test_no_implicit_selection():
    state = sms.State()
    state.last_launched["remote_api_session"] = "gone@other"
    state.remote_filters["paid_shown"] = True
    rows = [row("x", "SELECT"), row("key", "k", has_key="0"), row("bad", "m", broken="1"),
            row("p", "p", tier="paid"), row("po", "po", tier="paid_only"),
            row("trial", "trial", tier="trial"), row("unknown", "u", "other", tier="unknown"),
            row("missing", "v"), row("excluded", "exc"), row("marked", "offline"), row("ok", "ok")]
    routes = served(rows)
    routes[7] = Route(routes[7].name, "changed", "free", "nvidia/else", 400000)
    choices = resolve(rows, routes, state, policy={"exclude_aliases": ["excluded"]},
                      marks={"marked": {"state": "unreachable"}})
    assert [c.agent.alias for c in choices] == ["ok"]
    assert choices[0].route.window == 400000
    assert state.last_launched == {"remote_api_session": "gone@other"}
    assert resolve(rows, [], state) == []
    assert resolve([row("ok", "ok")], [Route(route_name("ok"), "ok", "paid", "nvidia/ok", 900000)], state) == []
    with pytest.raises(ValueError, match="collision"):
        resolve(rows, routes + routes[-1:], state)


def test_effective_settings(tmp_path):
    state = sms.State()
    state.effort["remote_api_session"] = "max"
    state.temperature["remote_api_session"] = "0.0"
    state.thinking_session = False
    assert sp.effective_settings(row("n", "nemotron"), state) == {
        "chat_template_kwargs": {"enable_thinking": False}, "temperature": 0.0}
    assert sp.effective_settings(row("g", "glm"), state) == {
        "reasoning": {"effort": "high"}, "temperature": 0.0}
    state.effort["remote_api_session"] = sms.PROVIDER_DEFAULT
    state.temperature["remote_api_session"] = ""
    assert sp.effective_settings(row("g", "glm"), state) == {"reasoning": {"effort": "low"}}
    assert sp.effective_settings(row("q", "qwen"), state) == {}
    state.thinking_session = None
    assert sp.effective_settings(row("n", "nemotron"), state) == {"chat_template_kwargs": {"enable_thinking": True}}


def test_live_cap_and_local_visibility(monkeypatch):
    rows = [row("local-capable", "m", local_capable="1")]
    monkeypatch.setenv("CSL_LOCAL_CAPABLE", "1")
    assert resolve(rows, served(rows, picker.LARGE_CONTEXT_THRESHOLD), sms.State()) == []
    assert len(resolve(rows, served(rows), sms.State())) == 1
    monkeypatch.setenv("CSL_LOCAL_CAPABLE", "0")
    assert resolve(rows, served(rows), sms.State()) == []
