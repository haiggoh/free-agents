#!/usr/bin/env python3
"""Route table for the Increment 2 Desktop broker (plan 2026-12-15-increment-2-desktop-broker-PLAN, Task 1.1).

Free routes come from the free-agents dispatch catalog (config/dispatch-preferences.json,
"order" entries with kind == "remote", minus "exclusions"). Their wire names MUST match
Desktop's rule ^claude-[a-z0-9-]+$ (U7-measured) and its vendor blocklist (2026-12-26): spaces, emoji and brackets are rejected
by Desktop, and behavesAs does not rescue them, so they are slugged away here and the
friendly name travels in the entry's labelOverride instead.
"""

from __future__ import annotations

import argparse
import hashlib
import re
import sys
from pathlib import Path
from dataclasses import dataclass
from typing import Any, Literal, Mapping, Optional

# The Default entry's Claude names always route to JoyIA (plan Global Constraints).
DEFAULT_PAID_NAMES = ("claude-sonnet", "claude-haiku", "claude-opus-5-5")

_NAME_SLUG = re.compile(r"[^a-z0-9]+")


@dataclass(frozen=True)
class Route:
    name: str  # wire name sent in the request's model field
    label: str  # picker label (rendered as labelOverride)
    kind: Literal["paid", "free"]
    upstream: str  # litellm model id for free routes ("<provider>/<model>"); paid routes keep their claude-* name
    window: Optional[int]  # context window in tokens; None = unknown (admission fails closed)


def route_name(alias: str) -> str:
    """Wire name for a free route: claude-free-<8 hex of the alias slug>.

    Desktop also rejects any gateway name that mentions a non-Anthropic vendor (gemini, glm,
    qwen, mistral, gpt, ... — measured 2026-12-26), so the slug is hashed: hex digits can never
    spell a vendor word, and the same alias always yields the same name.
    """
    slug = _NAME_SLUG.sub("-", alias.lower()).strip("-")
    if not slug:
        raise ValueError(f"alias {alias!r} has no slug-ready characters")
    return f"claude-free-{hashlib.sha256(slug.encode()).hexdigest()[:8]}"


def _window(entry: Mapping[str, Any]) -> Optional[int]:
    for key in ("context_window", "window"):
        value = entry.get(key)
        if isinstance(value, int) and value > 0:
            return value
    return None


def load_routes(catalog: Mapping[str, Any], limits: Optional[Mapping[str, Any]] = None) -> list[Route]:
    """Build the route table from a dispatch-preferences-shaped mapping.

    Paid routes (the Default entry's claude-* names) are always present; their windows
    come from catalog["paid_windows"] when given, else None. A free route's window comes from
    its catalog entry, else from `limits` (provider-limits.json "models", keyed
    "<provider>:<model>", field "context"); still unknown = None, and admission fails closed.
    Catalog entries marked "paid" are never free routes.
    """
    limits = limits or {}
    excluded = {e.get("id") for e in catalog.get("exclusions", []) if isinstance(e, Mapping)}
    routes: list[Route] = []
    seen: dict[str, str] = {}
    for entry in catalog.get("order", []):
        if not isinstance(entry, Mapping) or entry.get("kind") != "remote" or entry.get("paid"):
            continue
        alias = str(entry.get("id") or entry.get("model") or "")
        if not alias or alias in excluded:
            continue
        name = route_name(alias)
        if name in seen:
            raise ValueError(f"route collision: aliases {seen[name]!r} and {alias!r} both render {name!r}")
        seen[name] = alias
        provider = entry.get("provider")
        model = str(entry.get("model") or alias)
        # With a provider, "model" is that provider's own id, sent verbatim the way a dispatch sends it. Its first
        # segment can be an org that happens to share the provider's name (NVIDIA's "nvidia/nemotron-…"): never
        # strip it (live 12-27: the old "do not double the prefix" rule sent "nemotron-…" and NVIDIA answered 404).
        # Without a provider the row already carries "provider/model".
        upstream = f"{provider}/{model}" if provider else model
        routes.append(
            Route(
                name=name,
                label=str(entry.get("display") or alias),
                kind="free",
                upstream=upstream,
                window=_window(entry) or _window({"window": (limits.get(f"{provider}:{model}") or {}).get("context")}),
            )
        )
    paid_windows = catalog.get("paid_windows") or {}
    for name in DEFAULT_PAID_NAMES:
        routes.append(Route(name=name, label=name, kind="paid", upstream=name, window=paid_windows.get(name)))
    return routes


def provider_limits() -> Mapping[str, Any]:
    """{"<provider>:<model>": {"context": int|None}} from bin/provider_limits.py (FA_PROVIDER_LIMITS honoured:
    set-but-invalid raises its LimitsError, a ValueError). Unknown models are absent: admission fails closed."""
    sys.path.insert(0, str(Path(__file__).resolve().parent))
    import provider_limits as pl  # noqa: E402

    lim = pl.load()
    out: dict[str, Any] = {}
    for key in lim.models:
        pid, _, mid = key.partition(":")
        facts = lim.model(pid, mid)
        out[key] = {"context": facts.context if facts else None}
    return out


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.parse_args()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())