"""Authenticated, free-only Responses interface on the existing broker."""
from __future__ import annotations

import hmac
import json
import subprocess
import threading
import time
from dataclasses import asdict

import fa_broker_routes as routes
import fa_session_projection as projection
import session_menu_state as sms
from fa_broker_admission import admit
from fa_broker_ledger import record
from fa_broker_security import check_inbound


def credential(key):
    # A Codex credential must never authenticate on the broker's mixed paid/free API.
    if not key:
        raise ValueError("broker key missing")
    return hmac.digest(key.encode(), b"free-agents/codex/v1", "sha256").hex()


class Sessions:
    def __init__(self):
        self.lock = threading.Lock()
        self.inventory = None

    def choices(self, served, refresh=False):
        with self.lock:
            if refresh or self.inventory is None:
                self.inventory = None
                self.inventory = routes.roster_rows()
            state = sms.load()
            choices = projection.resolve_sessions(
                state, self.inventory, list(served.values()), routes.provider_limits(),
                policy=routes.load_policy(), marks=projection.picker._unreachable_marks())
            return state, {c.route.name: c for c in choices}


def catalog(choices):
    models = []
    for rank, choice in enumerate(choices.values()):
        route = choice.route
        models.append(dict(slug=route.name, display_name=route.label, description=route.label,
                           visibility="list", supported_in_api=True, priority=rank, upgrade=None,
                           context_window=route.window, max_context_window=route.window,
                           shell_type="unified_exec", input_modalities=["text"],
                           default_reasoning_summary="none", supported_reasoning_levels=[],
                           truncation_policy={"mode": "tokens", "limit": route.window},
                           support_verbosity=False, supports_search_tool=False, use_responses_lite=False,
                           supports_reasoning_effort_updates=False, experimental_supported_tools=[],
                           base_instructions="You are a coding assistant. Follow the user's instructions."))
    return models


def handle(handler, path, headers, raw, limit):
    app = handler.server.app
    refused = check_inbound(headers, credential(app.broker_key), len(raw or b""), limit)

    def error(status, reason, model=""):
        if raw is not None:
            record(app.ledger_path, ts=time.time(), session_id=None, model=model, route="",
                   kind="refused", served_by="", in_tokens=None, out_tokens=None, status=status)
        handler._send_json(status, {"error": {"message": reason}})

    if refused:
        return error(*refused)
    refresh = path == "/codex/v1/refresh" and raw is not None
    if refresh or (path == "/codex/v1/models" and raw is None):
        try:
            _, choices = app.codex.choices(app.routes, refresh=refresh)
        except (OSError, ValueError, RuntimeError, subprocess.SubprocessError):
            return error(503, "cannot read CSL inventory")
        excluded = [r.name for r in app.routes.values() if r.kind == "free" and r.name not in choices]
        return handler._send_json(200, {"models": catalog(choices), "version": app.version,
                                        "excluded": excluded})
    if path != "/codex/v1/responses" or raw is None:
        return error(404, "unsupported Codex path")
    try:
        body = json.loads(raw)
    except ValueError:
        body = None
    if (not isinstance(body, dict) or not isinstance(body.get("model"), str)
            or not isinstance(body.get("input"), (list, str)) or body.get("previous_response_id")):
        return error(400, "send an explicit model and full replay input")
    name = body["model"]
    try:
        state, choices = app.codex.choices(app.routes)
        choice = choices.get(name)
        if choice is None:
            return error(403, "model unavailable in the current CSL free selection")
        route = choice.route
        failure = admit(route, body, None)
        if failure:
            return error(400, "input exceeds the model context window", name)
        for field in ("temperature", "reasoning", "reasoning_effort", "thinking", "chat_template_kwargs"):
            body.pop(field, None)
        # The NIM adapter drops normal reasoning fields. Forward only launcher-owned
        # parameters through its OpenAI extra_body path, never a client override.
        body.pop("extra_body", None)
        settings = projection.effective_settings(asdict(choice.agent), state)
        if choice.agent.provider == "nvidia":
            extra = {}
            if "reasoning" in settings:
                extra["reasoning_effort"] = settings.pop("reasoning")["effort"]
            if "chat_template_kwargs" in settings:
                extra["chat_template_kwargs"] = settings.pop("chat_template_kwargs")
            if extra:
                body["extra_body"] = extra
        body.update(settings)
    except (OSError, ValueError, RuntimeError, subprocess.SubprocessError):
        return error(503, "cannot resolve CSL session settings")
    ctx = dict(model=name, route=name, kind="free", served_by=route.upstream, session_id=None)
    handler._reverse_proxy_free("/v1/responses", {"content-type": "application/json"},
                                json.dumps(body).encode(), ctx)
