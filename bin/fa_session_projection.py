"""Resolve Codex choices from live CSL preferences and the broker's served routes."""
from __future__ import annotations

import json
import os
from dataclasses import dataclass, replace
from functools import lru_cache
from pathlib import Path
import subprocess

import fa_broker_routes as br
import session_menu_state as sms
import session_picker_model as picker
import session_model_size as size


@dataclass(frozen=True)
class Choice:
    route: br.Route
    agent: picker.RemoteAgent


def resolve_sessions(state, inventory, served_routes, facts, *, policy, marks):
    if state.warnings:
        raise ValueError("CSL preferences unreadable, check the session menu")
    flags = picker.Settings(hidden_providers=state.hidden_providers, remote_filters=state.remote_filters,
                            local_capable_shown=os.environ.get("CSL_LOCAL_CAPABLE", "1") != "0",
                            model_param_count=size.model_param_count)
    served = {r.name: r for r in served_routes}
    if len(served) != len(served_routes):
        raise ValueError("broker route collision")
    candidates = br.load_roster_routes(inventory, policy, facts)
    allowed = {r.name: r for r in br.offered_routes(candidates) if r.kind == "free"}
    agents = [picker.RemoteAgent(
        r["alias"], r["provider"], r["display"], r["tier"], r["local_capable"] == "1",
        r["has_key"] == "1", r["broken"] == "1", r["model_id"],
        context=(facts.get(r["provider"] + ":" + r["model_id"]) or {}).get("context"))
        for r in inventory]
    result = []
    for group in picker.pinned_groups(flags, agents).values():
        for agent in group:
            # _tier_label in remote-session.sh distinguishes the NIM evaluation lane
            # from an unverified provider. Never infer cost from an alias or label.
            if agent.tier != "renewing_free" and (agent.provider, agent.tier) != ("nvidia", "unknown"):
                continue
            if marks.get(agent.alias, {}).get("state") == "unreachable":
                continue
            name = br.route_name(agent.alias)
            route, live = allowed.get(name), served.get(name)
            if not route or not live or live.kind != "free" or not live.window:
                continue
            if route.upstream != live.upstream or route.upstream != agent.provider + "/" + agent.model_id:
                continue
            window = min(route.window or 0, live.window)
            if window > 0 and (not state.remote_filters.get("large_context_only")
                               or window > picker.LARGE_CONTEXT_THRESHOLD):
                result.append(Choice(replace(route, window=window), agent))
    return result


@lru_cache(maxsize=128)
def _launch_params(provider, model, thinking, effort, required, disabled):
    """Run only the launcher's existing parameter resolver. No inference or model load."""
    launcher = Path(__file__).with_name("remote-session.sh")
    run = subprocess.run([str(launcher), "--session-params", provider, model, effort],
                         env={**os.environ, "LA_THINKING_OVERRIDE": thinking},
                         stdin=subprocess.DEVNULL, capture_output=True, text=True, timeout=10)
    if run.returncode:
        raise ValueError("CSL session parameter resolution failed")
    result = {}
    for line in run.stdout.splitlines():
        k, _, v = line.strip().partition(":")
        if not k or k in ("extra_body", "chat_template_kwargs"):
            continue
        if k == "reasoning_effort":
            result["reasoning"] = {"effort": v.strip()}
        elif k == "enable_thinking":
            result["chat_template_kwargs"] = {"enable_thinking": json.loads(v)}
        elif k == "thinking":
            result[k] = json.loads(v)
        else:
            raise ValueError("unsupported session parameter")
    return result


def effective_settings(row, state):
    lane = "remote_api_session"
    effort = sms.effort_arg(lane, state.effort[lane]) or ""
    result = dict(_launch_params(row["provider"], row["model_id"],
                                 "false" if state.thinking_session is False else "true", effort,
                                 os.getenv("THINKING_REQUIRED_MODELS"), os.getenv("NO_THINKING_MODELS")))
    temperature = state.temperature.get(lane, "")
    if temperature != "":
        result["temperature"] = float(temperature)
    return result
