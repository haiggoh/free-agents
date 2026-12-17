#!/usr/bin/env python3
"""Session binding and auxiliary-request policy for the Increment 2 broker
(plan 2026-12-15-increment-2-desktop-broker-PLAN, Task 1.4).

Desktop sends a X-Claude-Code-Session-Id on its main requests (U7) but NOT on
title/aux requests. A session whose model names a free route binds
session_id -> that route; later requests from the same session that name a paid
claude-* model (the 128k startup stream, titles) then follow the bound FREE
route instead of leaking to JoyIA (Review Focus 1/3/4). Session-less requests
with no tools, stream not true and max_tokens <= max_aux are auxiliary: under
strict-free they go to the configured free aux route, otherwise to their own
model's route. Unattributable non-aux requests under strict-free are refused
(4xx) — never paid.
"""

from __future__ import annotations

import argparse
import threading
from dataclasses import dataclass
from typing import Literal, Mapping, Optional

if __package__ in (None, ""):
    import sys
    from pathlib import Path

    sys.path.insert(0, str(Path(__file__).resolve().parent))
from fa_broker_routes import DEFAULT_PAID_NAMES, Route  # noqa: E402

Reason = Literal["model", "bound", "aux-free", "aux-default", "refused"]


@dataclass(frozen=True)
class RouteDecision:
    route: Optional[Route]
    reason: Reason
    status: Optional[int] = None  # set when refused


class Binder:
    def __init__(self, aux_free_route: Optional[Route] = None, max_aux_tokens: int = 4096):
        self._aux = aux_free_route
        self._max_aux = max_aux_tokens
        self._bindings: dict[str, Route] = {}
        self._lock = threading.Lock()  # LiteLLM calls hooks from worker threads

    def _is_aux(self, body: Mapping) -> bool:
        tools = body.get("tools")
        stream = body.get("stream")
        max_tokens = body.get("max_tokens")
        return (
            not tools
            and stream is not True
            and isinstance(max_tokens, int)
            and 0 < max_tokens <= self._max_aux
        )

    def route_for(
        self,
        model: str,
        session_id: Optional[str],
        body: Mapping,
        routes: Mapping[str, Route],
        strict_free: bool,
    ) -> RouteDecision:
        route = routes.get(model)
        if route is not None and route.kind == "free":
            if session_id:
                with self._lock:
                    self._bindings[session_id] = route  # also re-binds after a broker restart
            return RouteDecision(route, "model")
        paid_names = {name for name, r in routes.items() if r.kind == "paid"}
        if session_id:
            with self._lock:
                bound = self._bindings.get(session_id)
            # M-A finding 6: ANY claude-* name from a bound session follows the binding
            if bound is not None and (model in paid_names or model in DEFAULT_PAID_NAMES or model.startswith("claude-")):
                return RouteDecision(bound, "bound")
        if route is None:
            return RouteDecision(None, "refused", status=404)
        if not session_id and self._is_aux(body):
            if strict_free:
                if self._aux is not None:
                    return RouteDecision(self._aux, "aux-free")
                return RouteDecision(None, "refused", status=403)
            return RouteDecision(route, "aux-default")
        # M-A finding 5: under strict-free an UNBOUND non-aux paid request is refused
        # no matter whether it carries a session id — never sent to JoyIA
        if strict_free and route.kind == "paid":
            return RouteDecision(None, "refused", status=403)
        return RouteDecision(route, "model")


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.parse_args(argv)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())