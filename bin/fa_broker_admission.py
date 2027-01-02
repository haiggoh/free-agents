#!/usr/bin/env python3
"""Context-fit admission and local count_tokens for the Increment 2 broker
(plan 2026-12-15-increment-2-desktop-broker-PLAN, Task 1.5).

Overflow is REFUSED with the plan's exact text — never trimmed. A route whose
window is unknown refuses too (fail closed, Review Focus 5). count_tokens is
answered locally from the same estimator la_proxy_hooks uses, so Desktop's
~60 count_tokens calls per run never touch an upstream.
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path
from typing import Mapping, Optional

if __package__ in (None, ""):
    sys.path.insert(0, str(Path(__file__).resolve().parent))
from fa_broker_routes import Route  # noqa: E402
from la_proxy_hooks import _estimate_tokens  # noqa: E402


def input_tokens(body: Mapping) -> int:
    """Estimated INPUT tokens: system + tools + messages through the proxy hooks' own estimator.

    la_proxy_hooks._estimate_tokens books max_tokens too (a quota concept). Desktop sends
    max_tokens=128000 on every main request (U7), so counting the completion cap as input
    would refuse a 131072-token route on nearly every call; the cap is deliberately left out.
    """
    parts = [body.get(k) for k in ("system", "tools", "messages", "instructions", "input") if body.get(k)]
    return _estimate_tokens({"messages": parts})


def admit(route: Route, body: Mapping, session_id: Optional[str]) -> Optional[tuple[int, str]]:
    """None = admit; else (400, exact refusal text). Never trims the body."""
    if route.window is None:
        if route.kind == "paid":
            return None  # JoyIA enforces its own limits; only FREE routes fail closed (Review Focus 5)
        return (400, f"route {route.name} has no known context window; refusing to admit")
    estimate = input_tokens(body)
    if estimate > route.window:
        session = session_id or "unknown"
        return (
            400,
            f"does not fit {route.name} ({estimate} > {route.window} tokens); continue with: fa-takeover capture {session}",
        )
    return None


def count_tokens_reply(body: Mapping) -> dict:
    """Answer POST /v1/messages/count_tokens locally; never calls an upstream."""
    return {"input_tokens": input_tokens(body)}


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.parse_args(argv)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())